"""Middleware for checking if bot is enabled in a group."""

import logging
from typing import Callable, Dict, Any, Awaitable

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject
from aiogram.enums import ChatType

from services.admin_service import AdminService


logger = logging.getLogger(__name__)


class GroupCheckMiddleware(BaseMiddleware):
    """Middleware to check if bot is enabled in the current group."""
    
    @staticmethod
    def _is_admin_panel_command(event: Message, data: Dict[str, Any]) -> bool:
        """Whether the message is /admin (or /admin@bot) sent by the bot admin."""
        config = data.get('config')
        if config is None or event.from_user is None or not event.text:
            return False
        if event.from_user.id != config.admin_id:
            return False
        command = event.text.split(maxsplit=1)[0].split('@', 1)[0]
        return command == '/admin'
    
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any]
    ) -> Any:
        """
        Check if bot is enabled in the group before processing message.
        
        Args:
            handler: Next handler in the chain
            event: Incoming message
            data: Handler data dictionary
            
        Returns:
            Handler result or None if bot is disabled
        """
        # Only check for group messages
        if event.chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            return await handler(event, data)

        # Migration service messages must be handled even in disabled groups,
        # otherwise the stale chat_id stays in the database
        if event.migrate_to_chat_id or event.migrate_from_chat_id:
            return await handler(event, data)
        
        # Get admin service from data
        admin_service: AdminService = data.get('admin_service')
        
        if not admin_service:
            logger.warning("AdminService not found in middleware data")
            return await handler(event, data)
        
        # The admin can always open the group panel, e.g. to enable the bot again
        if self._is_admin_panel_command(event, data):
            return await handler(event, data)
        
        # Check if group is enabled
        is_enabled = await admin_service.is_group_enabled(event.chat.id)
        
        if not is_enabled:
            # Bot is disabled for this group
            # Only respond to commands and mentions
            is_command = event.text and event.text.startswith('/')
            is_mention = False
            
            # Check for bot mention in entities
            if event.text and event.entities:
                for entity in event.entities:
                    if entity.type == "mention":
                        # Extract mentioned username
                        mentioned = event.text[entity.offset:entity.offset + entity.length]
                        # Check if it's a mention (will be validated by handler if it's for this bot)
                        is_mention = True
                        break
            
            if is_command or is_mention:
                logger.info(
                    f"Bot is disabled for group {event.chat.id}, responding to command/mention"
                )
                
                try:
                    # "is True": test doubles return truthy mocks
                    if await admin_service.is_group_pending(event.chat.id) is True:
                        await event.answer("⏳ Жду разрешения администратора бота.")
                    else:
                        await event.answer("Я отключен моим разработчиком в этой конфе.")
                except Exception as e:
                    logger.error(f"Failed to send disabled notification: {e}")
            else:
                logger.debug(
                    f"Bot is disabled for group {event.chat.id}, ignoring regular message"
                )
            
            # Don't process the message further
            return None
        
        # Group is enabled, continue processing
        return await handler(event, data)
