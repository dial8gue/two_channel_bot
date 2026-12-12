"""
Chat memory: a summary of the earlier messages of a group chat.

With the memory on, an answer to a question without a quote sees the
summary plus every message after it: from N (``inline_context_messages``)
up to N + B (``chat_summary_batch``) messages. When N + B messages piled up
after the summary, everything except the last N is folded into it. So no
message falls between the summary and the context window, and the start
of the context stays the same between updates.

The update is lazy: it runs only when someone asks a question that needs
the chat context, so chats where nobody asks the bot cost nothing. A
question with a quote gets N messages around the quote plus the summary.

Settings are global (Config fields) with per-group overrides.
"""
import asyncio
import logging
from types import SimpleNamespace
from typing import Any, Dict, Mapping, Optional, Tuple

from config.settings import Config
from database.models import SummaryModel
from services.summary_defaults import resolve_chat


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


class ChatSummaryService:
    """Keeps and lazily updates summaries of group chats."""

    def __init__(self, summary_repository, openai_client, config: Config):
        self.repository = summary_repository
        self.openai_client = openai_client
        self.config = config
        self._locks: Dict[int, asyncio.Lock] = {}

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
        """Most messages an answer may see without a quote: N + batch."""
        return int(window) + self.sizes(window, overrides)[0]

    def _lock(self, chat_id: int) -> asyncio.Lock:
        lock = self._locks.get(chat_id)
        if lock is None:
            lock = self._locks[chat_id] = asyncio.Lock()
        return lock

    async def get_summary(self, chat_id: int, window: int,
                          overrides: Optional[Mapping[str, Any]] = None) -> Optional[SummaryModel]:
        """
        Summary of the chat (text and the last folded message id), updated
        first when ``window`` + batch messages piled up after it. None when
        off or not made yet: the answer then sees the last N + batch messages.

        Never raises: without a summary the answer just has less background.
        """
        s = self.settings(overrides)
        if not s.enabled:
            return None
        try:
            async with self._lock(chat_id):
                return await self._update(chat_id, int(window), s, overrides)
        except Exception as e:
            logger.error(f"Chat summary failed for {chat_id}: {e}", exc_info=True)
            return None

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
        text, tokens = await self.openai_client.summarize_chat(
            state.summary if state else None, fold, skipped,
            model=s.model or None,
            reasoning_effort=s.reasoning,
            max_tokens=int(s.max_tokens),
            overrides=overrides or None,
        )
        if not text:
            logger.warning("Chat summary was not updated", extra={"chat_id": chat_id})
            return state
        await self.repository.save(chat_id, text, fold[-1].id)
        logger.info(
            "Chat summary updated",
            extra={"chat_id": chat_id, "folded": len(fold), "skipped": skipped, "tokens": tokens},
        )
        return SummaryModel(summary=text, until_id=fold[-1].id)
