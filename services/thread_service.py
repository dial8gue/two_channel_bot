"""
Threads: dialogs with the LLM in topics of private chats with the bot.

The service knows nothing about Telegram: it decides who may talk to the bot,
checks the limits, keeps the history of every topic and cleans it up. The
router (bot/routers/thread_router.py) does the Telegram part.

Settings are read live from the config object (the settings registry writes
there), so changes from the admin panel apply at once.
"""
import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

from config.settings import Config
from database.models import ThreadMessageModel, ThreadModel, ThreadUserModel
from services.summary_defaults import resolve_threads


logger = logging.getLogger(__name__)

# Access statuses of a user
ALLOWED = "allowed"
BLOCKED = "blocked"
PENDING = "pending"
USER_STATUSES = (ALLOWED, BLOCKED, PENDING)

# Results of check_access
ACCESS_OK = "ok"
ACCESS_DISABLED = "disabled"   # threads are switched off
ACCESS_BLOCKED = "blocked"     # the admin blocked the user
ACCESS_PENDING = "pending"     # waiting for the admin's decision
ACCESS_DENIED = "denied"       # not in the list (no request yet)

# Status choice "no own status": access follows the access mode
STATUS_DEFAULT = "default"
# Filters of the thread users list
USER_FILTERS = ("all", PENDING, ALLOWED, BLOCKED)

# Longest quote put into the prompt
QUOTE_LIMIT = 1500
# Longest message text sent to the summary model
SUMMARY_TURN_LIMIT = 4000
# How often old threads are cleaned up
CLEANUP_INTERVAL_SECONDS = 3600


@dataclass
class LimitExceeded:
    """Why a request is rejected; ``retry_after`` is in seconds for the pause."""
    reason: str  # debounce | requests | tokens | busy
    retry_after: float = 0.0
    limit: int = 0


def build_user_content(
    text: str,
    quote: Optional[str] = None,
    quote_is_bot: bool = False,
    image_description: Optional[str] = None,
) -> str:
    """
    Text of a user turn as it is stored in the history and sent to the model.

    Args:
        text: What the user wrote
        quote: Quoted fragment or the text of the replied message
        quote_is_bot: The quote comes from the bot's own answer
        image_description: Description of an attached image
    """
    parts: List[str] = []
    quote = (quote or "").strip()
    if quote:
        if len(quote) > QUOTE_LIMIT:
            quote = quote[:QUOTE_LIMIT].rstrip() + "…"
        label = "Цитата из твоего ответа" if quote_is_bot else "Цитата"
        parts.append(f"[{label}]\n«{quote}»")
    if image_description:
        parts.append(f"[Изображение: {image_description}]")
    if text.strip():
        parts.append(text.strip())
    return "\n\n".join(parts)


def format_turns(turns: List[ThreadMessageModel], limit: Optional[int] = None,
                 marks: Optional[Dict[int, str]] = None) -> str:
    """Dialog turns as plain text ("Собеседник: ..." / "Ты: ..."), each trimmed to ``limit``."""
    lines = []
    for item in turns:
        author = "Ты" if item.role == "assistant" else "Собеседник"
        text = item.content.strip()
        if limit and len(text) > limit:
            text = text[:limit].rstrip() + "…"
        mark = (marks or {}).get(item.id, "")
        lines.append(f"{author}{mark}: {text}")
    return "\n\n".join(lines)


# summarize(previous summary, dialog text, older messages skipped) -> (summary, tokens)
Summarizer = Callable[[Optional[str], str, bool], Awaitable[Tuple[Optional[str], int]]]


class ThreadService:
    """Access, limits and history of threads."""

    def __init__(self, thread_repository, user_repository, config: Config):
        self.threads = thread_repository
        self.users = user_repository
        self.config = config
        self._last_request: Dict[int, float] = {}
        self._busy_users: set = set()
        self._locks: Dict[tuple, asyncio.Lock] = {}
        self._last_incoming: Dict[tuple, int] = {}
        self._last_cleanup = 0.0
        # Background compactions (kept referenced until they finish)
        self._tasks: set = set()

    # ------------------------------------------------------------------ #
    # Settings                                                           #
    # ------------------------------------------------------------------ #

    def _cfg(self, attr: str):
        return getattr(self.config, attr, getattr(Config, attr))

    def is_admin(self, user_id: int) -> bool:
        return user_id == self.config.admin_id

    @property
    def enabled(self) -> bool:
        return bool(self._cfg("threads_enabled"))

    def today(self) -> str:
        """Day for the daily limits, in the bot's time zone."""
        tz = getattr(self.config, "timezone", None)
        if tz:
            try:
                import pytz
                return datetime.now(pytz.timezone(tz)).strftime("%Y-%m-%d")
            except Exception:
                pass
        return datetime.now().strftime("%Y-%m-%d")

    # ------------------------------------------------------------------ #
    # Access                                                             #
    # ------------------------------------------------------------------ #

    async def check_access(self, user_id: int) -> str:
        """ACCESS_* constant for the user. The admin always has access."""
        if self.is_admin(user_id):
            return ACCESS_OK
        if not self.enabled:
            return ACCESS_DISABLED
        user = await self.users.get(user_id)
        return self.access_for(user_id, user.status if user else None)

    def access_for(self, user_id: int, status: Optional[str]) -> str:
        """ACCESS_* constant for a known status (no DB lookup)."""
        if self.is_admin(user_id):
            return ACCESS_OK
        if not self.enabled:
            return ACCESS_DISABLED
        if status == BLOCKED:
            return ACCESS_BLOCKED
        mode = self._cfg("threads_access")
        if mode == "all":
            return ACCESS_OK
        if mode == "allowlist" and status == ALLOWED:
            return ACCESS_OK
        if mode == "allowlist" and status == PENDING:
            return ACCESS_PENDING
        return ACCESS_DENIED

    @property
    def access_mode(self) -> str:
        """threads_access: admin | allowlist | all."""
        return self._cfg("threads_access")

    @property
    def accepts_requests(self) -> bool:
        """Users outside the list can ask for access."""
        return (
            self.enabled
            and self._cfg("threads_access") == "allowlist"
            and bool(self._cfg("threads_access_requests"))
        )

    async def request_access(self, user_id: int, name: Optional[str]) -> bool:
        """
        Mark the user as waiting for the admin's decision.

        Returns True if this is a new request (the admin should be notified).
        """
        if not self.accepts_requests:
            return False
        user = await self.users.get(user_id)
        if user is not None:
            return False
        await self.users.set_status(user_id, PENDING, name)
        logger.info("Thread access requested", extra={"user_id": user_id})
        return True

    async def set_user_status(self, user_id: int, status: str, name: Optional[str] = None) -> None:
        if status not in USER_STATUSES:
            raise ValueError(f"Unknown status: {status}")
        await self.users.set_status(user_id, status, name)
        logger.info("Thread user status changed", extra={"user_id": user_id, "status": status})

    async def remove_user(self, user_id: int) -> None:
        """Forget the user's status (allowlist mode: no access, can ask again)."""
        await self.users.delete(user_id)

    async def get_user(self, user_id: int) -> Optional[ThreadUserModel]:
        return await self.users.get(user_id)

    async def set_user_choice(self, user_id: int, choice: str) -> None:
        """Status picked in the admin UI: allowed, blocked or default (no own status)."""
        if choice == STATUS_DEFAULT:
            await self.remove_user(user_id)
        elif choice in (ALLOWED, BLOCKED):
            await self.set_user_status(user_id, choice)
        else:
            raise ValueError(f"Unknown status: {choice}")

    def _user_entry(self, row: Dict) -> Dict:
        username = row["username"]
        name = row["chat_name"] or row["list_name"] or (f"@{username}" if username else str(row["user_id"]))
        last = row["last_activity"]
        return {
            "user_id": row["user_id"],
            "name": name,
            "username": username,
            "status": row["status"],
            "access": self.access_for(row["user_id"], row["status"]),
            "threads": row["threads"],
            "requests_today": row["requests_today"],
            "tokens_today": row["tokens_today"],
            "last_activity": last.isoformat(sep=" ", timespec="minutes") if last else None,
        }

    async def list_users(self, status: str = "all", query: str = "") -> Dict:
        """
        Everyone who wrote to the bot in private or has a thread status (the
        admin excluded): waiting users first, then the most recently active.

        ``status`` is one of USER_FILTERS, ``query`` matches the name, @username
        or id (case-insensitive substring). ``counts`` has the number of users
        per filter before the search.

        One query loads all rows; the search runs here because SQLite LIKE
        folds the case of Latin letters only.
        """
        rows = await self.users.directory(self.today())
        users = [self._user_entry(row) for row in rows if not self.is_admin(row["user_id"])]
        counts = {"all": len(users)}
        for value in (PENDING, ALLOWED, BLOCKED):
            counts[value] = sum(1 for u in users if u["status"] == value)
        if status in (PENDING, ALLOWED, BLOCKED):
            users = [u for u in users if u["status"] == status]
        needle = (query or "").strip().lstrip("@").casefold()
        if needle:
            users = [
                u for u in users
                if needle in u["name"].casefold()
                or needle in (u["username"] or "").casefold()
                or needle in str(u["user_id"])
            ]
        return {"users": users, "counts": counts}

    async def resolve_user(self, ref: str) -> Optional[int]:
        """User id from a typed id or @username; None if not found / invalid."""
        ref = (ref or "").strip()
        if ref.isdigit():
            user_id = int(ref)
            return user_id if user_id > 0 else None
        if ref.startswith("@") and len(ref) > 1:
            return await self.users.find_by_username(ref[1:])
        return None

    async def user_card(self, user_id: int) -> Dict:
        rows = await self.users.directory(self.today(), user_id=user_id)
        if rows:
            card = self._user_entry(rows[0])
        else:
            # Never wrote to the bot (e.g. an id typed by the admin)
            card = self._user_entry({
                "user_id": user_id, "status": None, "list_name": None, "chat_name": None,
                "username": None, "threads": 0, "requests_today": 0, "tokens_today": 0,
                "last_activity": None,
            })
        threads = await self.threads.list_for_user(user_id)
        card["threads"] = len(threads)
        card["messages"] = sum(t.message_count for t in threads)
        return card

    # ------------------------------------------------------------------ #
    # Limits                                                             #
    # ------------------------------------------------------------------ #

    async def check_limits(self, user_id: int) -> Optional[LimitExceeded]:
        """None when the user may send a request now. The admin has no limits."""
        if self.is_admin(user_id):
            return None
        if user_id in self._busy_users:
            return LimitExceeded("busy")
        pause = int(self._cfg("threads_user_debounce_seconds") or 0)
        last = self._last_request.get(user_id)
        if pause and last is not None:
            passed = time.monotonic() - last
            if passed < pause:
                return LimitExceeded("debounce", retry_after=pause - passed, limit=pause)
        usage = await self.users.get_usage(user_id, self.today())
        max_requests = int(self._cfg("threads_user_daily_requests") or 0)
        if max_requests and usage["requests"] >= max_requests:
            return LimitExceeded("requests", limit=max_requests)
        max_tokens = int(self._cfg("threads_user_daily_tokens") or 0)
        if max_tokens and usage["tokens"] >= max_tokens:
            return LimitExceeded("tokens", limit=max_tokens)
        return None

    def begin_request(self, user_id: int) -> None:
        """A request of the user started (for the pause and the one-at-a-time rule)."""
        self._last_request[user_id] = time.monotonic()
        if not self.is_admin(user_id):
            self._busy_users.add(user_id)

    def end_request(self, user_id: int) -> None:
        self._busy_users.discard(user_id)

    async def record_usage(self, user_id: int, tokens: int, requests: int = 1) -> None:
        try:
            await self.users.add_usage(user_id, self.today(), requests, max(int(tokens or 0), 0))
        except Exception as e:
            logger.error(f"Failed to record thread usage: {e}", exc_info=True)

    def lock(self, chat_id: int, thread_id: int) -> asyncio.Lock:
        """Messages of one thread are answered one after another."""
        key = (chat_id, thread_id)
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        return lock

    def note_incoming(self, chat_id: int, thread_id: int, message_id: int) -> None:
        """Remember the newest user message of a thread (in memory only)."""
        key = (chat_id, thread_id)
        if message_id > self._last_incoming.get(key, 0):
            self._last_incoming[key] = message_id

    def is_latest_incoming(self, chat_id: int, thread_id: int, message_id: int) -> bool:
        """No newer user message arrived in the thread after this one."""
        return self._last_incoming.get((chat_id, thread_id), message_id) <= message_id

    # ------------------------------------------------------------------ #
    # Threads and history                                                #
    # ------------------------------------------------------------------ #

    async def register_thread(
        self,
        chat_id: int,
        thread_id: int,
        user_id: int,
        title: Optional[str] = None,
        title_is_implicit: Optional[bool] = None,
    ) -> None:
        await self.threads.upsert(chat_id, thread_id, user_id, title, title_is_implicit)

    async def get_thread(self, chat_id: int, thread_id: int) -> Optional[ThreadModel]:
        return await self.threads.get(chat_id, thread_id)

    @property
    def summary_enabled(self) -> bool:
        return bool(self._cfg("threads_summary_enabled"))

    def _summary_sizes(self) -> Tuple[int, int]:
        """(compression step, messages per compression); 0 in the settings = auto."""
        return resolve_threads(
            int(self._cfg("threads_history_messages")),
            int(self._cfg("threads_summary_batch") or 0),
            int(self._cfg("threads_summary_max_messages") or 0),
        )

    async def history(self, chat_id: int, thread_id: int) -> List[ThreadMessageModel]:
        """
        Messages of the thread sent to the model.

        Without the summary: the last ``threads_history_messages``. With it:
        everything after the summary, at most history + batch messages. The
        window grows until the next compaction instead of sliding by one
        message, so the start of the request stays the same and the provider
        can serve it from its prompt cache.
        """
        limit = int(self._cfg("threads_history_messages"))
        if not self.summary_enabled:
            return await self.threads.last_messages(chat_id, thread_id, limit)
        state = await self.threads.get_summary(chat_id, thread_id)
        batch, _ = self._summary_sizes()
        return await self.threads.last_messages(
            chat_id, thread_id, limit + batch, after_id=state.until_id if state else 0
        )

    async def summary(self, chat_id: int, thread_id: int) -> Optional[str]:
        """Summary of the older part of the thread (None when off or not made yet)."""
        if not self.summary_enabled:
            return None
        state = await self.threads.get_summary(chat_id, thread_id)
        return state.summary if state else None

    async def compact(self, chat_id: int, thread_id: int, summarize: Summarizer) -> int:
        """
        Fold old messages into the summary when enough of them piled up above
        the history window. Returns the tokens spent (0 when nothing was done).

        ``summarize(previous_summary, dialog_text, skipped)`` returns
        (new summary or None, tokens). ``skipped`` tells that older messages
        between the previous summary and this part were left out
        (``threads_summary_max_messages``). Folded messages stay in the DB
        for quotes.
        """
        if not self.summary_enabled:
            return 0
        keep = int(self._cfg("threads_history_messages"))
        batch, max_fold = self._summary_sizes()
        state = await self.threads.get_summary(chat_id, thread_id)
        until = state.until_id if state else 0
        pending = await self.threads.count_after(chat_id, thread_id, until)
        if pending < keep + batch:
            return 0
        rows = await self.threads.last_messages(chat_id, thread_id, keep + max_fold, after_id=until)
        fold = rows[:len(rows) - keep]
        # The window must start with a question: an answer goes into the summary too
        rest = rows[len(fold):]
        while rest and rest[0].role != "user":
            fold.append(rest.pop(0))
        if not fold:
            return 0
        skipped = pending > len(rows)
        text, tokens = await summarize(
            state.summary if state else None, format_turns(fold, limit=SUMMARY_TURN_LIMIT), skipped
        )
        if not text:
            logger.warning("Thread summary was not updated",
                           extra={"chat_id": chat_id, "thread_id": thread_id})
            return tokens
        await self.threads.save_summary(chat_id, thread_id, text, fold[-1].id)
        logger.info(
            "Thread summary updated",
            extra={"chat_id": chat_id, "thread_id": thread_id, "folded": len(fold),
                   "skipped": skipped, "tokens": tokens},
        )
        return tokens

    def schedule_compaction(self, chat_id: int, thread_id: int, user_id: int,
                            summarize: Summarizer) -> Optional[asyncio.Task]:
        """
        Run ``compact`` in the background after an answer, under the thread
        lock (the next message of the thread waits for it). The tokens count
        towards the user's daily limit but not as a request.
        """
        if not self.summary_enabled:
            return None

        async def run() -> None:
            try:
                async with self.lock(chat_id, thread_id):
                    tokens = await self.compact(chat_id, thread_id, summarize)
                if tokens:
                    await self.record_usage(user_id, tokens, requests=0)
            except Exception as e:
                logger.error(f"Thread compaction failed: {e}", exc_info=True)

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def build_dialog(self, chat_id: int, thread_id: int, user_content: str,
                           quote_context: Optional[str] = None) -> List[Dict[str, str]]:
        """
        History of the thread plus the new user turn, in the chat completions format.

        ``quote_context`` (see ``quote_context``) is put before the new message
        for this request only; it is not stored in the history.
        """
        turns = [
            {"role": item.role, "content": item.content}
            for item in await self.history(chat_id, thread_id)
        ]
        # The window may start with an answer: the model expects a user turn first
        while turns and turns[0]["role"] != "user":
            turns.pop(0)
        if quote_context:
            user_content = f"{quote_context}\n\n{user_content}"
        turns.append({"role": "user", "content": user_content})
        return turns

    async def quote_context(self, chat_id: int, thread_id: int, message_id: int) -> Optional[str]:
        """
        Earlier part of the dialog around a quoted message that is older than the
        history window: ``threads_quote_context`` messages before and after it.

        None when the setting is 0, the message is not stored any more, or it is
        already inside the window.
        """
        count = int(self._cfg("threads_quote_context") or 0)
        if count <= 0:
            return None
        entry = await self.threads.find_by_message_id(chat_id, thread_id, message_id)
        if entry is None:
            return None
        window = await self.history(chat_id, thread_id)
        window_start = window[0].id if window else None
        if window_start is not None and entry.id >= window_start:
            return None
        around = await self.threads.messages_around(chat_id, thread_id, entry.id, count, count)
        if window_start is not None:
            around = [item for item in around if item.id < window_start]
        if not around:
            return None
        marks = {entry.id: " (← на это сообщение отвечает собеседник)"}
        return (
            "[Более ранняя часть вашего диалога вокруг цитаты, только для понимания контекста]\n"
            + format_turns(around, limit=QUOTE_LIMIT, marks=marks)
            + "\n[Конец более ранней части]"
        )

    async def find_message(self, chat_id: int, thread_id: int, message_id: int) -> Optional[ThreadMessageModel]:
        """History entry of a Telegram message (e.g. a part of a long answer)."""
        return await self.threads.find_by_message_id(chat_id, thread_id, message_id)

    async def save_exchange(
        self,
        chat_id: int,
        thread_id: int,
        user_content: str,
        user_message_ids: List[int],
        answer: str,
        answer_message_ids: List[int],
    ) -> None:
        await self.threads.add_message(chat_id, thread_id, "user", user_content, user_message_ids)
        await self.threads.add_message(chat_id, thread_id, "assistant", answer, answer_message_ids)
        await self.threads.touch(chat_id, thread_id)

    async def needs_title(self, chat_id: int, thread_id: int) -> bool:
        """The topic still has the name Telegram made up and auto titles are on."""
        if not self._cfg("threads_auto_title"):
            return False
        thread = await self.threads.get(chat_id, thread_id)
        return bool(thread and thread.title_is_implicit and not thread.auto_titled)

    async def set_title(self, chat_id: int, thread_id: int, title: str, auto: bool = False) -> None:
        await self.threads.set_title(chat_id, thread_id, title, auto=auto)

    async def clear_thread(self, chat_id: int, thread_id: int) -> int:
        """Forget the history, keep the thread. Returns the number of removed messages."""
        # Under the lock: a running compaction must not bring back a summary of the old history
        async with self.lock(chat_id, thread_id):
            removed = await self.threads.clear_messages(chat_id, thread_id)
        logger.info("Thread history cleared", extra={"chat_id": chat_id, "thread_id": thread_id})
        return removed

    async def forget_thread(self, chat_id: int, thread_id: int) -> None:
        """Forget the thread and its history (the topic was deleted)."""
        await self.threads.delete(chat_id, thread_id)
        self._locks.pop((chat_id, thread_id), None)
        logger.info("Thread forgotten", extra={"chat_id": chat_id, "thread_id": thread_id})

    async def forget_user_threads(self, user_id: int) -> int:
        removed = await self.threads.delete_for_user(user_id)
        logger.info("Threads of user forgotten", extra={"user_id": user_id, "threads": removed})
        return removed

    async def cleanup(self, force: bool = False) -> int:
        """Forget threads idle longer than the retention period (at most once an hour)."""
        now = time.monotonic()
        if not force and now - self._last_cleanup < CLEANUP_INTERVAL_SECONDS:
            return 0
        self._last_cleanup = now
        days = int(self._cfg("threads_retention_days"))
        try:
            removed = await self.threads.delete_inactive(datetime.now() - timedelta(days=days))
            await self.users.delete_usage_before(
                (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
            )
        except Exception as e:
            logger.error(f"Thread cleanup failed: {e}", exc_info=True)
            return 0
        if removed:
            logger.info("Inactive threads removed", extra={"threads": removed, "days": days})
        return removed

    async def stats(self) -> Dict:
        data = await self.threads.stats()
        data.update({f"{k}_today": v for k, v in (await self.users.usage_for_day(self.today())).items()})
        users = await self.users.get_all()
        data["pending"] = sum(1 for u in users if u.status == PENDING)
        data["allowed"] = sum(1 for u in users if u.status == ALLOWED)
        data["blocked"] = sum(1 for u in users if u.status == BLOCKED)
        return data
