"""
Initiative: the bot writes into group chats on its own, at random moments.

Every group with the initiative on has a next attempt time, picked at random
between ``initiative_interval_min`` and ``initiative_interval_max`` minutes
(moved to the start of the active hours when it falls outside them). The
scheduler (``run_forever``) wakes up every few seconds, and for a due group:

1. checks the active hours, the daily limit, the pause after the bot's last
   message, the number of new messages from people and recent activity;
2. gives the model the last messages of the chat (plus the chat summary when
   the chat memory is on) and asks for a reply to one message, a separate
   message, or silence (JSON, see OpenAIClient.write_initiative);
3. sends the text through ``sender`` and saves it in the chat log like the
   bot's answers;
4. picks the next attempt time.

With the activity trigger the interval is only a pause: after it the
scheduler waits until the chat livens up (burst of messages from people).
Emoji reactions (``reactions_per_day``) have their own schedule on top of the
messages (``run_reaction``): spread over the active hours, only when people
wrote recently (a due reaction in a quiet chat waits for new messages), without the messages' limit, pause and score threshold.
The bot never answers the same person twice in a row nor touches people from
``initiative_excluded``; the model also sees its last own messages against
repeats. Changing a schedule setting plans the next attempt anew
(``on_setting_changed``, a SettingsService scope listener).

The schedule (``initiative_state`` table) survives restarts. The admin can
also start an attempt by hand ("write now"), which skips the checks and does
not let the model stay silent, or ask for a preview that sends nothing.

Settings are global (Config fields) with per-group overrides; the persona is
read by OpenAIClient (``initiative_persona``).
"""
import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Mapping, Optional

import pytz

from config.settings import Config
from database.models import InitiativeLogModel, InitiativeStateModel
from openai_client.prompts import (
    INITIATIVE_POST, INITIATIVE_REACT, INITIATIVE_REPLY, INITIATIVE_SKIP,
)
from utils.active_hours import in_active_hours, parse_active_hours, window_minutes


logger = logging.getLogger(__name__)

# Setting keys read by this service (they can be overridden per group).
# initiative_persona is read by OpenAIClient.
INITIATIVE_KEYS = (
    "initiative_enabled",
    "initiative_mode",
    "initiative_reply_share",
    "initiative_interval_min",
    "initiative_interval_max",
    "initiative_active_hours",
    "initiative_timezone",
    "initiative_daily_limit",
    "initiative_min_new_messages",
    "initiative_recent_window",
    "initiative_cooldown_after_bot",
    "initiative_context_messages",
    "initiative_use_chat_summary",
    "initiative_model",
    "initiative_max_tokens",
    "initiative_temperature",
    "initiative_allow_skip",
    "initiative_min_score",
    "initiative_trigger",
    "initiative_burst_messages",
    "initiative_burst_minutes",
    "initiative_reactions_per_day",
    "initiative_excluded",
    "initiative_revive_hours",
)

# History mark ("requested") of an attempt that livens up a silent chat
REVIVE = "revive"

# Settings of the schedule: changing one plans the next attempt anew
SCHEDULE_KEYS = frozenset((
    "initiative_enabled",
    "initiative_interval_min",
    "initiative_interval_max",
    "initiative_active_hours",
    "initiative_timezone",
    "initiative_trigger",
    "initiative_reactions_per_day",
))

TRIGGER_ACTIVITY = "activity"

# A reaction is set only when people wrote within this many minutes
REACTION_FRESH_MINUTES = 15

# The bot's last own messages given to the model against repeats
RECENT_OWN = 5

# Result codes of an attempt (shown in the panel, see bot/initiative_text.py)
SENT = "sent"
REACTED = "reacted"
SKIP_SAME_PERSON = "same_person"
SKIP_EXCLUDED = "excluded"
SKIP_HOURS = "hours"
SKIP_LIMIT = "limit"
SKIP_COOLDOWN = "cooldown"
SKIP_FEW_MESSAGES = "few_messages"
SKIP_QUIET = "quiet"
SKIP_NO_MESSAGES = "no_messages"
SKIP_MODEL = "model_skip"
SKIP_LOW_SCORE = "low_score"
FAILED_EMPTY = "empty"
# Reaction slot: the model wrote a text (never sent) or gave no usable reaction
FAILED_TEXT_NOT_REACTION = "text_not_reaction"
FAILED_NO_REACTION = "no_reaction"
FAILED_ERROR = "error"
SKIP_DISABLED = "disabled"
BUSY = "busy"

# In the "posts only" mode a reply is kept when more messages than this came
# after the phrase it answers: without the reply nobody would know what it is about
STALE_REPLY_AFTER = 3

# How often the scheduler looks for due groups
TICK_SECONDS = 30

# Sender: (chat_id, text, reply_to message id or None) -> sent message info
# {"message_id", "timestamp" (naive local), "reply_to_message_id", "bot_username"},
# or None when the text did not go to the group (debug mode).
Sender = Callable[[int, str, Optional[int]], Awaitable[Optional[Dict[str, Any]]]]
# Reactor: (chat_id, message_id, emoji) -> True when set in the group, False in debug mode
Reactor = Callable[[int, int, str], Awaitable[bool]]


@dataclass
class InitiativeResult:
    """Outcome of one attempt (or of a preview: what would have happened)."""
    code: str
    text: str = ""
    reply_to: Optional[int] = None
    emoji: str = ""
    score: Optional[float] = None
    reason: str = ""
    # "author: text" of the message the bot answers or reacts to
    target: str = ""
    preview: bool = False

    @property
    def sent(self) -> bool:
        return self.code == SENT


def _norm_person(value: str) -> str:
    return str(value or "").strip().lstrip("@").lower()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InitiativeService:
    """Schedules and writes the bot's own messages in groups."""

    def __init__(
        self,
        repository,
        message_repository,
        openai_client,
        analysis_service,
        config: Config,
        overrides_provider: Callable[[int], Dict[str, Any]],
        active_chats: Callable[[], Awaitable[Iterable[int]]],
        sender: Optional[Sender] = None,
        rng: Optional[random.Random] = None,
        reactor: Optional[Reactor] = None,
    ):
        """
        Args:
            repository: InitiativeRepository (schedule and chat activity)
            message_repository: MessageRepository (context messages)
            openai_client: OpenAIClient (write_initiative)
            analysis_service: AnalysisService (chat memory, people in prompts, saving)
            config: Global values of the settings
            overrides_provider: chat_id -> the group's own settings
            active_chats: Groups where the bot works (enabled and approved)
            sender: Sends a text to the group, set in bot/main.py
            rng: Random generator (tests pass a seeded one)
        """
        self.repository = repository
        self.message_repository = message_repository
        self.openai_client = openai_client
        self.analysis_service = analysis_service
        self.config = config
        self.overrides_provider = overrides_provider
        self.active_chats = active_chats
        self.sender = sender
        self.reactor = reactor
        self.rng = rng or random.Random()
        self._states: Dict[int, InitiativeStateModel] = {}
        self._loaded = False
        self._locks: Dict[int, asyncio.Lock] = {}
        self._tasks: Dict[int, asyncio.Task] = {}

    # ------------------------------------------------------------------ #
    # Settings                                                           #
    # ------------------------------------------------------------------ #

    def overrides(self, chat_id: int) -> Dict[str, Any]:
        try:
            values = self.overrides_provider(chat_id)
        except Exception as e:
            logger.warning(f"Failed to read group settings for {chat_id}: {e}")
            return {}
        return dict(values) if isinstance(values, dict) else {}

    def settings(self, chat_id: int, overrides: Optional[Mapping[str, Any]] = None) -> SimpleNamespace:
        """Effective settings of a group: its overrides on top of the global values."""
        if overrides is None:
            overrides = self.overrides(chat_id)
        values = {}
        for key in INITIATIVE_KEYS:
            # List fields have no class attribute (default_factory)
            default = getattr(self.config, key, getattr(Config, key, None))
            values[key[len("initiative_"):]] = overrides.get(key, default)
        values["excluded"] = list(values.get("excluded") or [])
        return SimpleNamespace(**values)

    def _tz(self, s: SimpleNamespace):
        name = s.timezone or getattr(self.config, "timezone", None) or "UTC"
        try:
            return pytz.timezone(name)
        except pytz.exceptions.UnknownTimeZoneError:
            return pytz.UTC

    def zone(self, chat_id: int) -> str:
        """Time zone name of a group (for showing times)."""
        return self._tz(self.settings(chat_id)).zone

    @staticmethod
    def _hours(s: SimpleNamespace):
        return parse_active_hours(s.active_hours) or (0, 24)

    def in_active_hours(self, now: datetime, s: SimpleNamespace) -> bool:
        start, end = self._hours(s)
        return in_active_hours(now.astimezone(self._tz(s)).hour, start, end)

    def _today(self, now: datetime, s: SimpleNamespace) -> str:
        return now.astimezone(self._tz(s)).strftime("%Y-%m-%d")

    @staticmethod
    def _interval(s: SimpleNamespace):
        low, high = int(s.interval_min), int(s.interval_max)
        return (low, high) if low <= high else (high, low)

    def _opening_after(self, moment: datetime, s: SimpleNamespace) -> datetime:
        """Next start of the active hours after ``moment`` (UTC)."""
        start, _ = self._hours(s)
        tz = self._tz(s)
        local = moment.astimezone(tz)
        opening = local.replace(hour=start, minute=0, second=0, microsecond=0, tzinfo=None)
        if opening <= local.replace(tzinfo=None):
            opening += timedelta(days=1)
        return tz.localize(opening).astimezone(timezone.utc)

    def _spread(self, s: SimpleNamespace) -> int:
        """Minutes after the start of the active hours the first attempt may take."""
        low, _ = self._interval(s)
        return min(low, window_minutes(*self._hours(s)))

    def next_time(self, now: datetime, s: SimpleNamespace) -> datetime:
        """Random moment of the next attempt, inside the active hours."""
        low, high = self._interval(s)
        candidate = now + timedelta(minutes=self.rng.uniform(low, high))
        if self.in_active_hours(candidate, s):
            return candidate
        # Outside the window: shortly after the next start of the active hours
        return self._opening_after(candidate, s) + timedelta(
            minutes=self.rng.uniform(0, self._spread(s))
        )

    def _reaction_gap(self, s: SimpleNamespace) -> float:
        """Average minutes between reactions: the active hours split evenly."""
        return window_minutes(*self._hours(s)) / max(1, int(s.reactions_per_day))

    def next_reaction_time(self, now: datetime, s: SimpleNamespace) -> datetime:
        """Random moment of the next reaction (0.5 to 1.5 average gaps), in the active hours."""
        gap = self._reaction_gap(s)
        candidate = now + timedelta(minutes=self.rng.uniform(gap * 0.5, gap * 1.5))
        if self.in_active_hours(candidate, s):
            return candidate
        return self._opening_after(candidate, s) + timedelta(
            minutes=self.rng.uniform(0, min(gap, window_minutes(*self._hours(s))))
        )

    def _latest_reaction(self, now: datetime, s: SimpleNamespace) -> datetime:
        """Latest time ``next_reaction_time`` can give now."""
        gap = self._reaction_gap(s)
        latest = now + timedelta(minutes=gap * 1.5)
        if not self.in_active_hours(latest, s):
            latest = self._opening_after(latest, s)
        return latest + timedelta(minutes=gap + 1)

    def _latest_next(self, now: datetime, s: SimpleNamespace) -> datetime:
        """Latest time ``next_time`` can give now: a later one is from older settings."""
        _, high = self._interval(s)
        latest = now + timedelta(minutes=high)
        if not self.in_active_hours(latest, s):
            latest = self._opening_after(latest, s)
        return latest + timedelta(minutes=self._spread(s) + 1)

    # ------------------------------------------------------------------ #
    # State                                                              #
    # ------------------------------------------------------------------ #

    async def _load(self) -> None:
        if self._loaded:
            return
        try:
            for state in await self.repository.get_all():
                self._states[state.chat_id] = state
        except Exception as e:
            logger.error(f"Failed to load the initiative schedule: {e}", exc_info=True)
        self._loaded = True

    async def state(self, chat_id: int) -> InitiativeStateModel:
        await self._load()
        state = self._states.get(chat_id)
        if state is None:
            state = self._states[chat_id] = InitiativeStateModel(chat_id=chat_id)
        return state

    async def _save(self, state: InitiativeStateModel) -> None:
        try:
            await self.repository.save(state)
        except Exception as e:
            logger.error(f"Failed to save the initiative state of {state.chat_id}: {e}")

    def _lock(self, chat_id: int) -> asyncio.Lock:
        lock = self._locks.get(chat_id)
        if lock is None:
            lock = self._locks[chat_id] = asyncio.Lock()
        return lock

    async def status(self, chat_id: int, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Schedule of a group for the admin UI."""
        now = now or _utcnow()
        s = self.settings(chat_id)
        state = await self.state(chat_id)
        today = state.day_count if state.day == self._today(now, s) else 0
        activity = s.trigger == TRIGGER_ACTIVITY
        return {
            "enabled": bool(s.enabled),
            "next_at": state.next_at if s.enabled else None,
            "last_post_at": state.last_post_at,
            "last_run_at": state.last_run_at,
            "last_result": state.last_result,
            "today": today,
            "daily_limit": int(s.daily_limit),
            "timezone": self._tz(s).zone,
            "running": chat_id in self._tasks or self._lock(chat_id).locked(),
            "trigger": s.trigger,
            # Activity trigger after the pause: waiting for the chat to liven up
            "waiting": bool(activity and s.enabled and state.next_at is not None
                            and state.next_at <= now),
            "burst_messages": int(s.burst_messages),
            "burst_minutes": int(s.burst_minutes),
            "reactions_per_day": int(s.reactions_per_day or 0),
            "reactions_today": state.reaction_count if state.day == self._today(now, s) else 0,
            "next_reaction_at": state.next_reaction_at if s.enabled else None,
            # The reaction is due, but the chat is quiet: waits for people to write
            "reaction_waiting": bool(s.enabled and state.next_reaction_at is not None
                                     and state.next_reaction_at <= now),
        }

    async def on_setting_changed(self, key: Optional[str], chat_id: Optional[int]) -> None:
        """
        SettingsService listener: a new schedule setting (interval, hours, time
        zone, trigger, on/off) plans the next attempt anew, globally (all groups)
        or for one group. Other settings are read at the attempt itself.
        """
        if key is not None and key not in SCHEDULE_KEYS:
            return
        await self._load()
        targets = list(self._states) if chat_id is None else [chat_id]
        now = _utcnow()
        for target in targets:
            state = self._states.get(target)
            if state is None or (state.next_at is None and state.next_reaction_at is None):
                continue  # Not scheduled yet: the next tick plans it with the new values
            s = self.settings(target)
            if state.next_at is not None:
                state.next_at = self.next_time(now, s) if s.enabled else None
            # Reactions: planned anew on the next tick
            state.next_reaction_at = None
            await self._save(state)
            logger.info(
                "Initiative rescheduled after a settings change",
                extra={"chat_id": target, "key": key,
                       "next_at": state.next_at.isoformat() if state.next_at else None},
            )

    async def _livened_up(self, chat_id: int, s: SimpleNamespace, now: datetime) -> bool:
        """Activity trigger: enough messages from people in the last minutes."""
        since = now - timedelta(minutes=int(s.burst_minutes))
        count = await self.repository.count_others_after(chat_id, self._bot_id(), since)
        return count >= int(s.burst_messages)

    # ------------------------------------------------------------------ #
    # Scheduler                                                          #
    # ------------------------------------------------------------------ #

    async def run_forever(self, interval: float = TICK_SECONDS) -> None:
        """Background loop started in bot/main.py; cancel the task to stop it."""
        logger.info("Initiative scheduler started")
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"Initiative scheduler tick failed: {e}", exc_info=True)
            await asyncio.sleep(interval)

    async def tick(self, now: Optional[datetime] = None) -> None:
        """Schedule groups that have no attempt yet and start the due ones."""
        now = now or _utcnow()
        await self._load()
        active = set(await self.active_chats())
        for chat_id in sorted(set(self._states) | active):
            s = self.settings(chat_id)
            state = await self.state(chat_id)
            if not s.enabled or chat_id not in active:
                if state.next_at is not None or state.next_reaction_at is not None:
                    # Off: the schedule starts anew when it is switched on again
                    state.next_at = None
                    state.next_reaction_at = None
                    await self._save(state)
                continue
            await self._tick_reactions(chat_id, s, state, now)
            await self._tick_revive(chat_id, s, state, now)
            if state.next_at is None or state.next_at > self._latest_next(now, s):
                # Just switched on, or the intervals became much shorter
                fresh = state.next_at is None
                state.next_at = self.next_time(now, s)
                if fresh:
                    state.since = now
                await self._save(state)
                logger.info("Initiative scheduled",
                            extra={"chat_id": chat_id, "next_at": state.next_at.isoformat()})
                continue
            if state.next_at > now or chat_id in self._tasks:
                continue
            # Activity trigger: the interval was the pause, now wait for a lively chat
            if s.trigger == TRIGGER_ACTIVITY and not await self._livened_up(chat_id, s, now):
                continue
            task = asyncio.create_task(self._scheduled_run(chat_id, now))
            self._tasks[chat_id] = task
            task.add_done_callback(lambda _, cid=chat_id: self._tasks.pop(cid, None))

    async def _scheduled_run(self, chat_id: int, now: datetime, reaction: bool = False,
                             revive: bool = False) -> None:
        try:
            if reaction:
                await self.run_reaction(chat_id, now=now)
            else:
                await self.run(chat_id, now=now, revive=revive)
        except Exception as e:
            logger.error(f"Initiative run failed for {chat_id}: {e}", exc_info=True)

    async def _tick_reactions(self, chat_id: int, s: SimpleNamespace,
                              state: InitiativeStateModel, now: datetime) -> None:
        """Reactions: their own schedule, started like the messages."""
        if int(s.reactions_per_day or 0) <= 0:
            if state.next_reaction_at is not None:
                state.next_reaction_at = None
                await self._save(state)
            return
        if state.next_reaction_at is None or state.next_reaction_at > self._latest_reaction(now, s):
            state.next_reaction_at = self.next_reaction_time(now, s)
            await self._save(state)
            return
        key = ("reaction", chat_id)  # separate task slot of the group's reactions
        if state.next_reaction_at > now or key in self._tasks:
            return
        if self.in_active_hours(now, s) and not await self._reaction_fresh(chat_id, now):
            # A quiet chat keeps the due reaction until people write (not a lost slot)
            return
        task = asyncio.create_task(self._scheduled_run(chat_id, now, reaction=True))
        self._tasks[key] = task
        task.add_done_callback(lambda _, k=key: self._tasks.pop(k, None))

    async def _tick_revive(self, chat_id: int, s: SimpleNamespace,
                           state: InitiativeStateModel, now: datetime) -> None:
        """
        People silent ``revive_hours``: one attempt to liven the chat up. The
        next one only after new messages from people (the history keeps the mark).
        """
        hours = int(s.revive_hours or 0)
        key = ("revive", chat_id)
        if hours <= 0 or key in self._tasks or chat_id in self._tasks:
            return
        if self._lock(chat_id).locked() or not self.in_active_hours(now, s):
            return
        today = state.day_count if state.day == self._today(now, s) else 0
        if int(s.daily_limit) > 0 and today >= int(s.daily_limit):
            return
        last = await self.repository.last_other_message_at(chat_id, self._bot_id())
        if last is None or now - last < timedelta(hours=hours):
            return
        entries = await self.history(chat_id, 20)
        if any(e.requested == REVIVE and e.created_at > last for e in entries):
            return  # Already tried in this silence
        task = asyncio.create_task(self._scheduled_run(chat_id, now, revive=True))
        self._tasks[key] = task
        task.add_done_callback(lambda _, k=key: self._tasks.pop(k, None))

    async def run_reaction(self, chat_id: int, now: Optional[datetime] = None) -> InitiativeResult:
        """One scheduled reaction: checks of its own, then the model picks a message and an emoji."""
        async with self._lock(chat_id):
            now = now or _utcnow()
            overrides = self.overrides(chat_id)
            s = self.settings(chat_id, overrides)
            state = await self.state(chat_id)
            today = self._today(now, s)
            if state.day != today:
                state.day, state.day_count, state.reaction_count = today, 0, 0
            trace: Dict[str, Any] = {}
            try:
                result = await self._attempt(chat_id, s, overrides, state, now, False, trace,
                                             reaction=True)
            except Exception as e:
                logger.error(f"Initiative reaction failed in {chat_id}: {e}", exc_info=True)
                result = InitiativeResult(FAILED_ERROR)
            if trace:
                await self._log(chat_id, now, result, trace, False)
            if result.code == REACTED:
                state.reaction_count += 1
            state.next_reaction_at = (self.next_reaction_time(now, s)
                                      if s.enabled and int(s.reactions_per_day or 0) > 0 else None)
            await self._save(state)
            logger.info("Initiative reaction finished",
                        extra={"chat_id": chat_id, "result": result.code})
            return result

    async def stop(self) -> None:
        """Cancel attempts that are still running (shutdown)."""
        for task in list(self._tasks.values()):
            task.cancel()

    # ------------------------------------------------------------------ #
    # One attempt                                                        #
    # ------------------------------------------------------------------ #

    async def run(self, chat_id: int, force: bool = False,
                  now: Optional[datetime] = None, preview: bool = False,
                  revive: bool = False) -> InitiativeResult:
        """
        One attempt in a group. ``force`` = started by the admin: the checks
        are skipped, the model may not stay silent and the schedule stays.

        ``preview``: the model is asked like a forced attempt, but with the
        usual silence and score rules, and nothing goes to the group: the
        result tells what would have happened. Not saved anywhere.
        """
        lock = self._lock(chat_id)
        if (force or preview) and lock.locked():
            return InitiativeResult(BUSY, preview=preview)
        async with lock:
            now = now or _utcnow()
            overrides = self.overrides(chat_id)
            s = self.settings(chat_id, overrides)
            state = await self.state(chat_id)
            # Filled by _attempt once the model is asked: kept in the history
            trace: Dict[str, Any] = {}
            try:
                result = await self._attempt(chat_id, s, overrides, state, now,
                                             force or preview, trace, preview=preview,
                                             revive=revive)
            except Exception as e:
                logger.error(f"Initiative attempt failed in {chat_id}: {e}", exc_info=True)
                result = InitiativeResult(FAILED_ERROR, preview=preview)
            if preview:
                return result
            if trace:
                await self._log(chat_id, now, result, trace, force)
            today = self._today(now, s)
            if state.day != today:
                state.day, state.day_count, state.reaction_count = today, 0, 0
            if result.sent:
                # Reactions are light: they count neither to the limit nor to the pause
                state.day_count += 1
                state.last_post_at = now
            state.last_result = result.code
            state.last_run_at = now
            # Manual and reviving attempts keep the regular schedule
            if not force and not revive:
                state.next_at = self.next_time(now, s) if s.enabled else None
            await self._save(state)
            logger.info(
                "Initiative attempt finished",
                extra={"chat_id": chat_id, "result": result.code, "force": force,
                       "next_at": state.next_at.isoformat() if state.next_at else None},
            )
            return result

    async def _log(self, chat_id: int, now: datetime, result: InitiativeResult,
                   trace: Dict[str, Any], force: bool) -> None:
        """Save an attempt that reached the model in the history (never raises)."""
        entry = InitiativeLogModel(
            chat_id=chat_id, created_at=now, result=result.code,
            requested=trace.get("requested", ""), score=trace.get("score"),
            reason=trace.get("reason", ""), text=trace.get("text", ""),
            reply_to=trace.get("reply_to"), message_id=trace.get("message_id"),
            forced=force,
        )
        try:
            await self.repository.add_log(entry)
        except Exception as e:
            logger.error(f"Failed to save the initiative history of {chat_id}: {e}")

    async def messages_info(self, chat_id: int, message_ids) -> Dict[int, Dict[str, Any]]:
        """Saved messages by id (author, text, reactions, replies); {} on errors."""
        try:
            return await self.repository.messages_info(chat_id, message_ids)
        except Exception as e:
            logger.warning(f"Failed to read messages of {chat_id} for the history: {e}")
            return {}

    async def history(self, chat_id: Optional[int] = None,
                      limit: int = 10) -> List[InitiativeLogModel]:
        """Latest attempts that reached the model, newest first (all groups when None)."""
        try:
            return await self.repository.recent_log(chat_id, limit)
        except Exception as e:
            logger.error(f"Failed to read the initiative history: {e}", exc_info=True)
            return []

    def _bot_id(self) -> Optional[int]:
        bot_id = getattr(self.openai_client, "bot_user_id", None)
        return bot_id if isinstance(bot_id, int) else None

    async def _check(self, chat_id: int, s: SimpleNamespace, state: InitiativeStateModel,
                     now: datetime) -> Optional[str]:
        """Code of the first failed check, None when the bot may write."""
        if not self.in_active_hours(now, s):
            return SKIP_HOURS
        today = state.day_count if state.day == self._today(now, s) else 0
        if int(s.daily_limit) > 0 and today >= int(s.daily_limit):
            return SKIP_LIMIT
        bot_id = self._bot_id()
        last_bot = state.last_post_at
        if bot_id is not None:
            saved = await self.repository.last_message_at(chat_id, bot_id)
            if saved is not None and (last_bot is None or saved > last_bot):
                last_bot = saved
        cooldown = int(s.cooldown_after_bot)
        if cooldown > 0 and last_bot is not None and now - last_bot < timedelta(minutes=cooldown):
            return SKIP_COOLDOWN
        if int(s.min_new_messages) > 0:
            starts = [t for t in (last_bot, state.since) if t is not None]
            after = max(starts) if starts else None
            count = await self.repository.count_others_after(chat_id, bot_id, after)
            if count < int(s.min_new_messages):
                return SKIP_FEW_MESSAGES
        window = int(s.recent_window)
        if window > 0:
            last = await self.repository.last_other_message_at(chat_id, bot_id)
            if last is None or now - last > timedelta(minutes=window):
                return SKIP_QUIET
        return None

    async def _check_reaction(self, chat_id: int, s: SimpleNamespace,
                              state: InitiativeStateModel, now: datetime) -> Optional[str]:
        """Checks of a scheduled reaction: on, active hours, daily count, a fresh message."""
        if not s.enabled or int(s.reactions_per_day or 0) <= 0:
            return SKIP_DISABLED
        if not self.in_active_hours(now, s):
            return SKIP_HOURS
        today = state.reaction_count if state.day == self._today(now, s) else 0
        if today >= int(s.reactions_per_day):
            return SKIP_LIMIT
        if not await self._reaction_fresh(chat_id, now):
            return SKIP_QUIET
        return None

    async def _reaction_fresh(self, chat_id: int, now: datetime) -> bool:
        """People wrote within REACTION_FRESH_MINUTES: there is something to react to."""
        last = await self.repository.last_other_message_at(chat_id, self._bot_id())
        return last is not None and now - last <= timedelta(minutes=REACTION_FRESH_MINUTES)

    @staticmethod
    def _reply_target(decision: Dict[str, Any], s: SimpleNamespace, messages, people) -> Optional[int]:
        """
        Message the bot replies to, None = a separate message.

        The model knows best whether its text answers one phrase, so its
        reply is kept even when a separate message was asked for. In the
        "posts only" mode the reply is dropped, unless more than
        STALE_REPLY_AFTER messages came after the phrase: then the text would
        make no sense without the reply.
        """
        reply_to = decision.get("reply_to")
        # Reply only to a message of a person that the model has seen
        if decision["action"] != INITIATIVE_REPLY or reply_to not in {m.message_id for m in people}:
            return None
        if s.mode != INITIATIVE_POST:
            return reply_to
        ids = [m.message_id for m in messages]
        after = len(ids) - 1 - ids.index(reply_to)
        return reply_to if after > STALE_REPLY_AFTER else None

    def _action(self, s: SimpleNamespace) -> str:
        if s.mode == INITIATIVE_REPLY:
            return INITIATIVE_REPLY
        if s.mode == INITIATIVE_POST:
            return INITIATIVE_POST
        share = max(0, min(100, int(s.reply_share)))
        return INITIATIVE_REPLY if self.rng.uniform(0, 100) < share else INITIATIVE_POST

    @staticmethod
    def _is_excluded(msg, excluded: set) -> bool:
        return str(msg.user_id) in excluded or _norm_person(msg.username) in excluded

    async def _recent_own(self, chat_id: int) -> List[InitiativeLogModel]:
        """The bot's last messages and reactions written on its own, newest first."""
        try:
            entries = await self.repository.recent_log(chat_id, RECENT_OWN * 4)
        except Exception as e:
            logger.warning(f"Failed to read the initiative history of {chat_id}: {e}")
            return []
        return [e for e in entries if e.result in (SENT, REACTED)]

    async def _last_target(self, chat_id: int, own: List[InitiativeLogModel]) -> Optional[int]:
        """User the bot answered or reacted to in its last own message (None for a post)."""
        if not own or own[0].reply_to is None:
            return None
        try:
            info = await self.repository.messages_info(chat_id, [own[0].reply_to])
        except Exception as e:
            logger.warning(f"Failed to read the last initiative target in {chat_id}: {e}")
            return None
        found = info.get(own[0].reply_to)
        return found["user_id"] if found else None

    async def _attempt(self, chat_id: int, s: SimpleNamespace, overrides: Dict[str, Any],
                       state: InitiativeStateModel, now: datetime,
                       force: bool, trace: Optional[Dict[str, Any]] = None,
                       preview: bool = False, reaction: bool = False,
                       revive: bool = False) -> InitiativeResult:
        trace = {} if trace is None else trace
        silence_hours = None
        if revive:
            # The silence was checked by the scheduler
            if not s.enabled:
                return InitiativeResult(SKIP_DISABLED)
            last = await self.repository.last_other_message_at(chat_id, self._bot_id())
            silence_hours = (now - last).total_seconds() / 3600 if last else None
        elif reaction:
            failed = await self._check_reaction(chat_id, s, state, now)
            if failed:
                return InitiativeResult(failed)
        elif not force:
            if not s.enabled:
                return InitiativeResult(SKIP_DISABLED)
            failed = await self._check(chat_id, s, state, now)
            if failed:
                return InitiativeResult(failed)
        messages = await self.message_repository.get_context_messages(
            chat_id=chat_id, around=None, count=int(s.context_messages),
        )
        bot_id = self._bot_id()
        people = [m for m in messages if bot_id is None or m.user_id != bot_id]
        if not people:
            return InitiativeResult(SKIP_NO_MESSAGES, preview=preview)

        # People the bot must leave alone: "Не трогать" and the one it answered last time
        excluded = {_norm_person(v) for v in s.excluded if _norm_person(v)}
        own = await self._recent_own(chat_id)
        last_target = await self._last_target(chat_id, own)
        blocked_lines = []
        names = {}
        for m in people:
            if self._is_excluded(m, excluded) or (last_target and m.user_id == last_target):
                names.setdefault(m.user_id, m.username)
        for user_id, name in names.items():
            note = "" if user_id != last_target or str(user_id) in excluded else \
                " (ты отвечал ему в прошлый раз)"
            blocked_lines.append(f"{name}{note}")
        targets = [m for m in people if m.user_id not in names]

        if reaction and not targets:
            return InitiativeResult(SKIP_NO_MESSAGES)
        action = INITIATIVE_REACT if reaction else INITIATIVE_POST if revive else self._action(s)
        allow_skip = bool(s.allow_skip) and (not force or preview)
        recent_own = [e.text for e in own if e.result == SENT and e.text][:RECENT_OWN]
        extra = await self.analysis_service.prompt_people(messages, chat_id)
        summary = None
        summaries = getattr(self.analysis_service, "chat_summary_service", None)
        if s.use_chat_summary and summaries is not None and summaries.enabled(overrides):
            window = (overrides.get("inline_context_messages")
                      or self.openai_client.get_inline_context_messages())
            memory = await summaries.get_summary(chat_id, window, overrides)
            summary = memory.summary if memory is not None else None
        trace["requested"] = REVIVE if revive else action
        extra_prompt = {"silence_hours": silence_hours} if revive else {}
        decision = await self.openai_client.write_initiative(
            messages,
            action=action,
            allow_skip=allow_skip,
            model=s.model or None,
            max_tokens=s.max_tokens,
            temperature=s.temperature,
            timezone=self._tz(s).zone,
            chat_summary=summary,
            overrides=overrides or None,
            allow_reply=s.mode != INITIATIVE_POST,
            recent_own=recent_own or None,
            blocked=blocked_lines or None,
            **extra_prompt,
            **extra,
        )
        if decision is None:
            return InitiativeResult(FAILED_NO_REACTION if reaction else FAILED_EMPTY,
                                    preview=preview)
        score = decision.get("score")
        emoji = decision.get("emoji") or ""
        text = emoji if decision["action"] == INITIATIVE_REACT else decision["text"]
        trace.update(score=score, reason=decision.get("reason", ""), text=text)
        logger.info(
            "Initiative decision",
            extra={"chat_id": chat_id, "action": decision["action"], "score": score,
                   "reason": decision.get("reason", "")},
        )
        by_id = {m.message_id: m for m in people}

        def result(code: str, reply_to: Optional[int] = None) -> InitiativeResult:
            target = by_id.get(reply_to)
            return InitiativeResult(
                code, text=decision["text"], reply_to=reply_to, emoji=emoji, score=score,
                reason=decision.get("reason", ""), preview=preview,
                target=f"{target.username}: {target.text}" if target else "",
            )

        def blocked_code(user_id: int) -> str:
            return SKIP_SAME_PERSON if user_id == last_target and str(user_id) not in excluded \
                else SKIP_EXCLUDED

        if decision["action"] == INITIATIVE_SKIP:
            return result(SKIP_MODEL)
        if reaction and decision["action"] != INITIATIVE_REACT:
            # A reaction slot never turns into a message
            return result(FAILED_TEXT_NOT_REACTION)
        threshold = int(s.min_score or 0)
        # A missing score (the model ignored the field) does not block the message.
        # Reactions are light and get lower scores: the threshold is for messages only
        if allow_skip and threshold > 0 and score is not None and score < threshold \
                and decision["action"] != INITIATIVE_REACT:
            return result(SKIP_LOW_SCORE, decision.get("reply_to") if decision.get("reply_to") in by_id else None)

        if decision["action"] == INITIATIVE_REACT:
            target = by_id.get(decision.get("reply_to"))
            if target is None:
                return result(FAILED_NO_REACTION)
            trace["reply_to"] = target.message_id
            if target.user_id in names:
                return result(blocked_code(target.user_id), target.message_id)
            if preview:
                return result(REACTED, target.message_id)
            if self.reactor is None:
                logger.warning("Initiative has no reactor", extra={"chat_id": chat_id})
                return result(FAILED_ERROR, target.message_id)
            await self.reactor(chat_id, target.message_id, emoji)
            return result(REACTED, target.message_id)

        reply_to = self._reply_target(decision, s, messages, people)
        trace["reply_to"] = reply_to
        if reply_to is not None and by_id[reply_to].user_id in names:
            return result(blocked_code(by_id[reply_to].user_id), reply_to)
        lowered = text.lower().replace("\\_", "_")
        for user_id, name in names.items():
            handle = _norm_person(name)
            if handle and not handle.isdigit() and f"@{handle}" in lowered:
                return result(blocked_code(user_id), reply_to)
        if preview:
            return result(SENT, reply_to)
        if self.sender is None:
            logger.warning("Initiative has no sender", extra={"chat_id": chat_id})
            return result(FAILED_ERROR, reply_to)
        sent = await self.sender(chat_id, text, reply_to)
        if sent is not None:
            trace["message_id"] = sent.get("message_id")
        if sent is not None and getattr(self.config, "collection_enabled", True):
            await self.analysis_service.save_bot_answer(
                chat_id=chat_id,
                message_id=sent["message_id"],
                text=sent.get("plain_text") or text,
                timestamp=sent["timestamp"],
                reply_to_message_id=sent.get("reply_to_message_id"),
                bot_username=sent.get("bot_username"),
            )
        return result(SENT, reply_to)
