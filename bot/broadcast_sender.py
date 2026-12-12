"""
Telegram side of broadcasts: sending, pinning and deleting announcements and
the report to the admin. The panel and the Mini App start broadcasts through
``start_broadcast`` / ``delete_broadcast``; pacing and history live in
services/broadcast_service.py.
"""
import asyncio
import logging
from typing import Iterable, List, Optional

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter,
)

from services.broadcast_service import (
    BLOCKED, FAILED, KIND_TEXT, SENT, TARGET_GROUP, BroadcastService, DeliveryResult, Draft, Target,
)
from utils.i18n import tr


logger = logging.getLogger(__name__)

RETRY_ATTEMPTS = 3
# Telegram deletes up to 100 messages per request
DELETE_BATCH = 100


def _error(e: Exception) -> str:
    return getattr(e, "message", None) or str(e) or type(e).__name__


async def _with_retry(call):
    """Run a Bot API call, waiting out flood limits."""
    for attempt in range(RETRY_ATTEMPTS):
        try:
            return await call()
        except TelegramRetryAfter as e:
            if attempt == RETRY_ATTEMPTS - 1:
                raise
            logger.info(f"Broadcast: flood limit, waiting {e.retry_after} s")
            await asyncio.sleep(e.retry_after + 1)


async def _send(bot: Bot, chat_id: int, draft: Draft) -> List[int]:
    if draft.kind == KIND_TEXT:
        message = await _with_retry(lambda: bot.send_message(chat_id, draft.text, parse_mode=None))
        return [message.message_id]
    ids = list(draft.source_message_ids)
    if len(ids) == 1:
        result = await _with_retry(lambda: bot.copy_message(
            chat_id=chat_id, from_chat_id=draft.source_chat_id, message_id=ids[0], parse_mode=None,
        ))
        return [result.message_id]
    # An album keeps its grouping only when copied in one request
    result = await _with_retry(lambda: bot.copy_messages(
        chat_id=chat_id, from_chat_id=draft.source_chat_id, message_ids=ids,
    ))
    return [item.message_id for item in result]


def make_deliver(bot: Bot):
    """Deliver function for BroadcastService.start."""

    async def deliver(target: Target, draft: Draft, pin: bool) -> DeliveryResult:
        try:
            message_ids = await _send(bot, target.chat_id, draft)
        except TelegramForbiddenError as e:
            return DeliveryResult(BLOCKED, error=_error(e))
        except TelegramAPIError as e:
            return DeliveryResult(FAILED, error=_error(e))
        result = DeliveryResult(SENT, message_ids=message_ids)
        if pin and target.target == TARGET_GROUP and message_ids:
            try:
                # The message itself already notified everyone
                await _with_retry(lambda: bot.pin_chat_message(
                    target.chat_id, message_ids[0], disable_notification=True,
                ))
                result.pinned = True
            except TelegramAPIError as e:
                result.error = "pin: " + _error(e)
        return result

    return deliver


def make_remove(bot: Bot):
    """Remove function for BroadcastService.delete."""

    async def remove(chat_id: int, message_ids: List[int]) -> Optional[str]:
        try:
            for start in range(0, len(message_ids), DELETE_BATCH):
                batch = message_ids[start:start + DELETE_BATCH]
                await _with_retry(lambda: bot.delete_messages(chat_id, batch))
        except TelegramAPIError as e:
            return _error(e)
        return None

    return remove


def report_text(card: dict, lang: str) -> str:
    """Summary sent to the admin when a broadcast is over."""
    text = tr(
        "📢 <b>Рассылка #{id} завершена</b>\n"
        "Доставлено: {sent} из {total}\n"
        "Ошибок: {failed} · недоступны: {blocked}",
        lang, id=card["id"], sent=card["sent"], total=card["total"],
        failed=card["failed"], blocked=card["blocked"],
    )
    if card["queued"]:
        text += "\n" + tr("Не отправлено (прервана): {count}", lang, count=card["queued"])
    if card["pin"]:
        text += "\n" + tr("Закреплено: {count}", lang, count=card["pinned"])
    return text + "\n\n" + tr("Подробности: /admin → 📢 Рассылка → История", lang)


async def start_broadcast(
    bot: Bot,
    service: BroadcastService,
    audience: str,
    ids: Iterable[int],
    draft: Draft,
    pin: bool,
    admin_id: int,
    lang: str,
) -> int:
    """Start a broadcast; the admin gets a report in the private chat when it is over."""

    async def on_done(broadcast_id: int) -> None:
        card = await service.card(broadcast_id)
        if card is None:
            return
        await bot.send_message(admin_id, report_text(card, lang), parse_mode=ParseMode.HTML)

    return await service.start(audience, ids, draft, pin, make_deliver(bot), on_done=on_done)


async def delete_broadcast(bot: Bot, service: BroadcastService, broadcast_id: int) -> None:
    await service.delete(broadcast_id, make_remove(bot))
