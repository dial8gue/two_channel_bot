"""Router for handling group chat messages."""

import logging
from datetime import datetime

from aiogram import Router
from aiogram.types import Message, ChatMemberUpdated
from aiogram.filters import ChatMemberUpdatedFilter, JOIN_TRANSITION, LEAVE_TRANSITION
from aiogram.enums import ChatType
from aiogram.dispatcher.event.bases import SkipHandler

from services.message_service import MessageService
from services.admin_service import AdminService
from utils.user_display import get_user_display_name


logger = logging.getLogger(__name__)

# Create router for message handling
router = Router(name="message_router")


async def notify_admin_about_membership(event: ChatMemberUpdated, data: dict, added: bool) -> None:
    """
    Tell the admin in private chat that someone else added or removed the bot.
    
    Nothing is sent when the change was made by the admin or by the bot itself
    (leaving from the panel / Mini App). Sending errors are only logged.
    """
    config = data.get("config")
    user = event.from_user
    if config is None or user is None:
        return
    if user.id == config.admin_id or user.id == event.bot.id:
        return
    
    from html import escape
    from aiogram.enums import ParseMode
    from utils.i18n import resolve_lang, tr, ui_language_setting
    
    lang = resolve_lang(ui_language_setting(data.get("settings_service")))
    chat = event.chat
    name = " ".join(part for part in (user.first_name, user.last_name) if part) or str(user.id)
    user_text = f'<a href="tg://user?id={user.id}">{escape(name)}</a>'
    if user.username:
        user_text += f" (@{escape(user.username)})"
    params = {
        "user": user_text,
        "title": escape(chat.title or str(chat.id)),
        "chat_id": chat.id,
    }
    if added:
        text = tr("➕ {user} добавил(а) бота в группу «{title}» (ID: <code>{chat_id}</code>).", lang, **params)
    else:
        text = tr(
            "➖ {user} удалил(а) бота из группы «{title}» (ID: <code>{chat_id}</code>). "
            "Группа и её сообщения удалены из базы.",
            lang, **params,
        )
    try:
        await event.bot.send_message(config.admin_id, text, parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.warning(f"Failed to notify admin about bot membership change in {chat.id}: {e}")


@router.my_chat_member(ChatMemberUpdatedFilter(member_status_changed=JOIN_TRANSITION))
async def on_bot_added_to_group(event: ChatMemberUpdated, admin_service: AdminService, **kwargs):
    """
    Handle bot being added to a group.
    
    Registers the group in the database.
    
    Args:
        event: Chat member update event
        admin_service: Service for admin operations
    """
    try:
        chat = event.chat
        
        # Only handle group chats
        if chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            return
        
        logger.info(
            f"Bot added to group: {chat.title} (ID: {chat.id})",
            extra={"chat_id": chat.id, "chat_title": chat.title}
        )
        
        # Register group in database
        await admin_service.add_or_update_group(
            chat_id=chat.id,
            title=chat.title or f"Group {chat.id}"
        )
        
        logger.info(f"Group {chat.id} registered in database")
        
        # Ephemeral /admin in the admin's command menu of this group
        config = kwargs.get("config")
        if config is not None:
            from bot.commands import set_admin_group_commands
            from utils.i18n import ui_language_setting
            await set_admin_group_commands(
                event.bot, chat.id, config.admin_id,
                ui_language_setting(kwargs.get("settings_service")),
            )
        
    except Exception as e:
        logger.error(f"Error handling bot added to group: {e}", exc_info=True)
    
    if event.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]:
        await notify_admin_about_membership(event, kwargs, added=True)


@router.my_chat_member(ChatMemberUpdatedFilter(member_status_changed=LEAVE_TRANSITION))
async def on_bot_removed_from_group(event: ChatMemberUpdated, admin_service: AdminService, **kwargs):
    """
    Handle bot being removed from a group.
    
    Removes the group and its messages from the database.
    
    Args:
        event: Chat member update event
        admin_service: Service for admin operations
    """
    try:
        chat = event.chat
        
        if chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            return
        
        logger.info(
            f"Bot removed from group: {chat.title} (ID: {chat.id})",
            extra={"chat_id": chat.id, "chat_title": chat.title}
        )
        
        await admin_service.remove_group(chat.id)
        logger.info(f"Group {chat.id} and its messages removed from database")
        
    except Exception as e:
        logger.error(f"Error handling bot removed from group: {e}", exc_info=True)
    
    if event.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]:
        await notify_admin_about_membership(event, kwargs, added=False)


@router.message(
    lambda message: message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP],
    lambda message: not message.text or not message.text.startswith('/'),
    lambda message: message.from_user and not message.from_user.is_bot
)
async def handle_group_message(message: Message, message_service: MessageService, admin_service: AdminService):
    """
    Handle incoming messages from group chats.
    
    This handler:
    1. Filters messages from group and supergroup chats
    2. Registers group if not already registered
    3. Extracts message data (text or sticker info)
    4. Saves message to database via MessageService
    5. Triggers cleanup of old messages
    
    Args:
        message: Incoming message from Telegram
        message_service: Service for message operations
        admin_service: Service for admin operations
    """
    try:
        # Register/update group (skip if group was recently removed)
        try:
            group = await admin_service.group_repository.get(message.chat.id)
            if group is None:
                # New group — verify bot is still a member before registering
                try:
                    member = await message.bot.get_chat_member(
                        message.chat.id, message.bot.id
                    )
                    if member.status in ("left", "kicked"):
                        logger.debug(f"Bot is no longer in group {message.chat.id}, skipping registration")
                    else:
                        await admin_service.add_or_update_group(
                            chat_id=message.chat.id,
                            title=message.chat.title or f"Group {message.chat.id}"
                        )
                except Exception:
                    pass
            elif group.title != (message.chat.title or f"Group {message.chat.id}"):
                await admin_service.add_or_update_group(
                    chat_id=message.chat.id,
                    title=message.chat.title or f"Group {message.chat.id}"
                )
        except Exception as e:
            logger.error(f"Failed to register group: {e}", exc_info=True)
        
        # Extract text content.
        # For photos/videos, the user-typed text lives in `caption`, not `text`.
        # Missing this made @bot mentions inside captions (e.g., attaching a
        # photo and writing "@bot what's this?") never reach ask_router.
        text = message.text or message.caption
        
        if not text and message.sticker:
            # Build sticker description for analysis
            emoji = message.sticker.emoji or "стикер"
            text = f"[стикер: {emoji}]"
        
        if not text and message.animation:
            text = "[GIF]"
        
        # Nothing useful to persist (e.g., photo without caption, voice, etc.).
        # Still let downstream routers run so ask_router can react to
        # replies-to-bot or pure-media mentions.
        if not text:
            logger.debug(
                "No storable text content, deferring to downstream routers",
                extra={
                    "message_id": message.message_id,
                    "chat_id": message.chat.id
                }
            )
            raise SkipHandler()
        
        # Extract user information
        user_id = message.from_user.id if message.from_user else 0
        username = get_user_display_name(message.from_user)
        
        # Extract reply information
        reply_to_message_id = None
        if message.reply_to_message:
            reply_to_message_id = message.reply_to_message.message_id
        
        # Convert timestamp
        timestamp = datetime.fromtimestamp(message.date.timestamp())
        
        logger.debug(
            "Processing group message",
            extra={
                "message_id": message.message_id,
                "chat_id": message.chat.id,
                "user_id": user_id,
                "username": username,
                "text_length": len(text)
            }
        )
        
        # Save message to database
        await message_service.save_message(
            message_id=message.message_id,
            chat_id=message.chat.id,
            user_id=user_id,
            username=username,
            text=text,
            timestamp=timestamp,
            reactions={},  # Reactions will be updated separately
            reply_to_message_id=reply_to_message_id
        )
        
        # Trigger cleanup of old messages (with debounce protection)
        await message_service.cleanup_old_messages()
        
        # Skip message for processing by other handlers (e.g., @mention)
        raise SkipHandler()
        
    except SkipHandler:
        # Re-raise SkipHandler to continue processing
        raise
    except Exception as e:
        logger.error(
            f"Error handling group message: {e}",
            extra={
                "message_id": message.message_id if message else None,
                "chat_id": message.chat.id if message and message.chat else None
            },
            exc_info=True
        )
        # Don't re-raise - we don't want to stop the bot on message handling errors


@router.edited_message(
    lambda message: message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP],
    lambda message: message.from_user and not message.from_user.is_bot
)
async def handle_edited_message(message: Message, message_service: MessageService):
    """
    Handle edited messages in group chats.
    
    Updates message text in the database.
    
    Args:
        message: Edited message from Telegram
        message_service: Service for message operations
    """
    try:
        if not message.text:
            logger.debug(
                "Skipping edited message without text",
                extra={
                    "message_id": message.message_id,
                    "chat_id": message.chat.id
                }
            )
            return
        
        user_id = message.from_user.id if message.from_user else 0
        username = get_user_display_name(message.from_user)
        
        reply_to_message_id = None
        if message.reply_to_message:
            reply_to_message_id = message.reply_to_message.message_id
        
        # Use edit_date if available, otherwise use date
        edit_date = message.edit_date or message.date
        if isinstance(edit_date, int):
            timestamp = datetime.fromtimestamp(edit_date)
        else:
            timestamp = datetime.fromtimestamp(edit_date.timestamp())
        
        logger.debug(
            "Processing edited message",
            extra={
                "message_id": message.message_id,
                "chat_id": message.chat.id,
                "user_id": user_id,
                "username": username,
                "text_length": len(message.text)
            }
        )
        
        # Save/update message in database (ON CONFLICT will update text)
        await message_service.save_message(
            message_id=message.message_id,
            chat_id=message.chat.id,
            user_id=user_id,
            username=username,
            text=message.text,
            timestamp=timestamp,
            reactions={},
            reply_to_message_id=reply_to_message_id
        )
        
        logger.info(
            f"Message {message.message_id} updated in database",
            extra={"chat_id": message.chat.id}
        )
        
    except Exception as e:
        logger.error(
            f"Error handling edited message: {e}",
            extra={
                "message_id": message.message_id if message else None,
                "chat_id": message.chat.id if message and message.chat else None
            },
            exc_info=True
        )
