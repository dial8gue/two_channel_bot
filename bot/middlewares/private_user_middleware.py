"""Remembers everyone who writes to the bot in a private chat (broadcast recipients)."""

import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import Message, TelegramObject


logger = logging.getLogger(__name__)


class PrivateUserMiddleware(BaseMiddleware):
    """Outer message middleware: records the sender of every private message."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        user = event.from_user
        service = data.get("broadcast_service")
        if (service is not None and user is not None and not user.is_bot
                and event.chat.type == ChatType.PRIVATE):
            try:
                name = " ".join(p for p in (user.first_name, user.last_name) if p) or None
                await service.record_user(user.id, name, user.username)
            except Exception as e:
                logger.warning(f"Failed to record private user {user.id}: {e}")
        return await handler(event, data)
