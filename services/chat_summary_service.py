"""
Chat memory: a summary of the earlier messages of a group chat.

With the memory on, an answer to a question without a quote sees the
summary plus every message after it: from N (``inline_context_messages``)
up to N + B (``chat_summary_batch``) + S messages (S = ``chat_slack``).
When N + B messages piled up after the summary, everything except the last
N is folded into it. So no message falls between the summary and the
context window, and the start of the context stays the same between updates.

The update is lazy: it runs only when someone asks a question that needs
the chat context, so chats where nobody asks the bot cost nothing. It runs
in the background after the answer; the answer waits for it only when more
than N + B + S messages are after the summary (the answer would miss some
of them otherwise), e.g. after a long time without questions. A question
with a quote gets N messages around the quote plus the summary.

Settings are global (Config fields) with per-group overrides.
"""
import asyncio
import logging
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Tuple

from config.settings import Config
from database.models import MessageModel, SummaryModel
from services.summary_defaults import chat_slack, resolve_chat


logger = logging.getLogger(__name__)

# Setting keys read by this service (they can be overridden per group)
CHAT_SUMMARY_KEYS = (
    "chat_summary_enabled",
    "chat_summary_model",
    "chat_summary_reasoning",
    "chat_summary_max_tokens",
    "chat_summary_batch",
    "chat_summary_max_messages",
)

# async (messages, chat_id) -> {"aliases": ..., "genders": ..., "reply_authors": ...}
PeopleLoader = Callable[[List[MessageModel], int], Awaitable[Dict[str, Any]]]


class ChatSummaryService:
    """Keeps and lazily updates summaries of group chats."""

    def __init__(self, summary_repository, openai_client, config: Config,
                 people_loader: Optional[PeopleLoader] = None):
        self.repository = summary_repository
        self.openai_client = openai_client
        self.config = config
        # Names and genders of the participants for the summary prompt
        self.people_loader = people_loader
        self._locks: Dict[int, asyncio.Lock] = {}
        self._tasks: Dict[int, asyncio.Task] = {}

    def settings(self, overrides: Optional[Mapping[str, Any]] = None) -> SimpleNamespace:
        """Effective settings of a group: its overrides on top of the global values."""
        overrides = overrides or {}
        values = {}
        for key in CHAT_SUMMARY_KEYS:
            default = getattr(self.config, key, getattr(Config, key))
            values[key[len("chat_summary_"):]] = overrides.get(key, default)
        return SimpleNamespace(**values)

    def enabled(self, overrides: Optional[Mapping[str, Any]] = None) -> bool:
        return bool(self.settings(overrides).enabled)

    def sizes(self, window: int, overrides: Optional[Mapping[str, Any]] = None) -> Tuple[int, int]:
        """(update step, messages per update) for the context ``window``; 0 = auto."""
        s = self.settings(overrides)
        return resolve_chat(int(window), int(s.batch or 0), int(s.max_messages or 0))

    def max_window(self, window: int, overrides: Optional[Mapping[str, Any]] = None) -> int:
        """Most messages an answer may see without a quote: N + batch + slack."""
        batch = self.sizes(window, overrides)[0]
        return int(window) + batch + chat_slack(batch)

    def _lock(self, chat_id: int) -> asyncio.Lock:
        lock = self._locks.get(chat_id)
        if lock is None:
            lock = self._locks[chat_id] = asyncio.Lock()
        return lock

    async def get_summary(self, chat_id: int, window: int,
                          overrides: Optional[Mapping[str, Any]] = None) -> Optional[SummaryModel]:
        """
        Summary of the chat (text and the last folded message id). None when
        off or not made yet: the answer then sees the last messages.

        When ``window`` + batch messages piled up after the summary, an
        update starts in the background and the current summary is returned
        at once. Only when the answer would miss messages (more than
        ``max_window`` after the summary) the update runs before returning.

        Never raises: without a summary the answer just has less background.
        """
        s = self.settings(overrides)
        if not s.enabled:
            return None
        try:
            window = int(window)
            state = await self.repository.get(chat_id)
            until = state.until_id if state else 0
            pending = await self.repository.count_after(chat_id, until)
            if pending > self.max_window(window, overrides):
                async with self._lock(chat_id):
                    return await self._update(chat_id, window, s, overrides)
            if pending >= window + self.sizes(window, overrides)[0]:
                self._schedule(chat_id, window, s, overrides)
            return state
        except Exception as e:
            logger.error(f"Chat summary failed for {chat_id}: {e}", exc_info=True)
            return None

    def _schedule(self, chat_id: int, window: int, s: SimpleNamespace,
                  overrides: Optional[Mapping[str, Any]]) -> None:
        """Start a background update unless one is already running for the chat."""
        task = self._tasks.get(chat_id)
        if task is not None and not task.done():
            return

        async def run():
            try:
                async with self._lock(chat_id):
                    await self._update(chat_id, window, s, overrides)
            except Exception as e:
                logger.error(f"Background chat summary failed for {chat_id}: {e}", exc_info=True)

        self._tasks[chat_id] = asyncio.create_task(run())

    async def wait_background(self) -> None:
        """Wait for the running background updates (tests, shutdown)."""
        tasks = [t for t in self._tasks.values() if not t.done()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _people(self, messages: List[MessageModel], chat_id: int) -> Dict[str, Any]:
        if self.people_loader is None:
            return {}
        try:
            return dict(await self.people_loader(messages, chat_id) or {})
        except Exception as e:
            logger.warning(f"Failed to load participants for the chat summary: {e}")
            return {}

    async def _summarize(self, chat_id: int, previous: Optional[str], fold: List[MessageModel],
                         skipped: bool, s: SimpleNamespace,
                         overrides: Optional[Mapping[str, Any]]) -> Tuple[Optional[str], int]:
        return await self.openai_client.summarize_chat(
            previous, fold, skipped,
            model=s.model or None,
            reasoning_effort=s.reasoning,
            max_tokens=int(s.max_tokens),
            overrides=overrides or None,
            **await self._people(fold, chat_id),
        )

    async def _update(self, chat_id: int, window: int, s: SimpleNamespace,
                      overrides: Optional[Mapping[str, Any]]) -> Optional[SummaryModel]:
        state = await self.repository.get(chat_id)
        until = state.until_id if state else 0
        batch, max_messages = self.sizes(window, overrides)
        pending = await self.repository.count_after(chat_id, until)
        if pending < window + batch:
            return state
        rows = await self.repository.messages_after(chat_id, until, window + max_messages)
        fold = rows[:len(rows) - window]
        if not fold:
            return state
        skipped = pending > len(rows)
        text, tokens = await self._summarize(
            chat_id, state.summary if state else None, fold, skipped, s, overrides
        )
        if not text:
            logger.warning(f"Chat summary was not updated: chat_id={chat_id}")
            return state
        await self.repository.save(chat_id, text, fold[-1].id)
        logger.info(
            f"Chat summary updated: chat_id={chat_id} folded={len(fold)} skipped={skipped} "
            f"tokens={tokens} chars={len(text)} words={len(text.split())}"
        )
        return SummaryModel(summary=text, until_id=fold[-1].id)

    async def rebuild(self, chat_id: int, window: int,
                      overrides: Optional[Mapping[str, Any]] = None,
                      save: bool = True,
                      progress: Optional[Callable[[str], None]] = None) -> Optional[SummaryModel]:
        """
        Build the summary again from all stored messages of the chat, oldest
        first, in parts of "messages per update". The last ``window``
        messages stay out, as after a normal update.

        Works regardless of the "enabled" setting. Returns the new summary,
        or None when there is nothing to fold or a part failed (then the old
        summary is kept). ``save=False`` only returns the result.
        """
        s = self.settings(overrides)
        window = int(window)
        _, max_messages = self.sizes(window, overrides)
        async with self._lock(chat_id):
            total = await self.repository.count_after(chat_id, 0)
            rows = await self.repository.messages_after(chat_id, 0, total)
            fold = rows[:len(rows) - window] if len(rows) > window else []
            if not fold:
                return None
            summary: Optional[str] = None
            spent = 0
            for start in range(0, len(fold), max_messages):
                part = fold[start:start + max_messages]
                text, tokens = await self._summarize(chat_id, summary, part, False, s, overrides)
                spent += tokens
                if not text:
                    logger.error(f"Chat summary rebuild failed: chat_id={chat_id} at part {start}")
                    return None
                summary = text
                if progress is not None:
                    progress(f"chat {chat_id}: {start + len(part)}/{len(fold)} messages, "
                             f"{len(text.split())} words, {spent} tokens")
            if save:
                await self.repository.save(chat_id, summary, fold[-1].id)
            logger.info(
                f"Chat summary rebuilt: chat_id={chat_id} folded={len(fold)} tokens={spent} "
                f"chars={len(summary)} words={len(summary.split())} saved={save}"
            )
            return SummaryModel(summary=summary, until_id=fold[-1].id)
