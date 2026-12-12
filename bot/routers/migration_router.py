"""Router for group -> supergroup migration service messages."""

import logging
from typing import Optional

from aiogram import F, Router
from aiogram.types import Message

from services.admin_service import AdminService
from services.settings_service import SettingsService


logger = logging.getLogger(__name__)

# Separate router so the collection middleware does not block migrations.
# Must be included before message_router.
router = Router(name="migration_router")


@router.message(F.migrate_to_chat_id | F.migrate_from_chat_id)
async def on_group_migrated(
    message: Message,
    admin_service: AdminService,
    settings_service: Optional[SettingsService] = None,
):
    """
    Handle Telegram's group -> supergroup migration.

    The chat id changes on migration. Telegram sends a service message with
    migrate_to_chat_id in the old group and one with migrate_from_chat_id in
    the new supergroup; either is enough, handling both is idempotent.

    Args:
        message: Service message about the migration
        admin_service: Service for admin operations
        settings_service: Runtime settings (the group's own settings move too)
    """
    if message.migrate_to_chat_id:
        old_chat_id = message.chat.id
        new_chat_id = message.migrate_to_chat_id
    else:
        old_chat_id = message.migrate_from_chat_id
        new_chat_id = message.chat.id

    title = message.chat.title or f"Group {new_chat_id}"

    logger.info(f"Group migration detected: {old_chat_id} -> {new_chat_id} ({title})")

    try:
        await admin_service.migrate_group(old_chat_id, new_chat_id, title)
    except Exception as e:
        logger.error(f"Error handling group migration: {e}", exc_info=True)

    if settings_service is not None:
        try:
            await settings_service.move_group(old_chat_id, new_chat_id)
        except Exception as e:
            logger.error(f"Error moving group settings on migration: {e}", exc_info=True)
