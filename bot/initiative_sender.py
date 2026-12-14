"""Sends the bot's own messages (initiative) to groups."""
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ReactionTypeEmoji, ReplyParameters

from config.settings import Config
from utils.i18n import resolve_lang, tr, ui_language_setting
from utils.message_formatter import MessageFormatter


logger = logging.getLogger(__name__)


def create_initiative_sender(bot: Bot, config: Config, settings_service, admin_service):
    """
    Sender for InitiativeService: Markdown, then HTML, then plain text.

    In debug mode the text goes to the admin's private chat instead of the
    group and is not saved in the chat log.
    """
    async def send(chat_id: int, text: str, reply_to: Optional[int]) -> Optional[Dict[str, Any]]:
        plain = MessageFormatter.strip_formatting(text)
        if config.debug_mode:
            lang = resolve_lang(ui_language_setting(settings_service))
            group = await admin_service.get_group(chat_id)
            title = group.title if group else str(chat_id)
            header = tr("💭 Инициатива в «{title}» (debug: в группу не отправлено)", lang, title=title)
            if reply_to:
                header += "\n" + tr("Реплай на сообщение #{id}", lang, id=reply_to)
            await bot.send_message(config.admin_id, f"{header}\n\n{plain}", parse_mode=None)
            return None

        reply = (
            ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
            if reply_to else None
        )
        attempts = (
            (text, ParseMode.MARKDOWN),
            (MessageFormatter.convert_to_html(text), ParseMode.HTML),
            (plain, None),
        )
        sent = None
        for index, (body, mode) in enumerate(attempts):
            try:
                sent = await bot.send_message(
                    chat_id, body, parse_mode=mode, reply_parameters=reply,
                )
                break
            except TelegramBadRequest as e:
                if index == len(attempts) - 1 or "parse" not in str(e).lower():
                    raise
                logger.warning(f"Initiative message formatting failed, trying the next one: {e}")
        me = await bot.me()
        return {
            "message_id": sent.message_id,
            "timestamp": datetime.fromtimestamp(sent.date.timestamp()),
            "reply_to_message_id": (
                sent.reply_to_message.message_id if sent.reply_to_message else None
            ),
            "bot_username": me.username,
            "plain_text": plain,
        }

    return send


def create_initiative_reactor(bot: Bot, config: Config, settings_service, admin_service):
    """
    Reactor for InitiativeService: an emoji reaction on a group message.
    In debug mode the admin gets a note instead.
    """
    async def react(chat_id: int, message_id: int, emoji: str) -> bool:
        if config.debug_mode:
            lang = resolve_lang(ui_language_setting(settings_service))
            group = await admin_service.get_group(chat_id)
            title = group.title if group else str(chat_id)
            await bot.send_message(
                config.admin_id,
                tr("💭 Инициатива в «{title}» (debug: реакция не поставлена)", lang, title=title)
                + "\n" + tr("Реакция {emoji} на сообщение #{id}", lang, emoji=emoji, id=message_id),
                parse_mode=None,
            )
            return False
        await bot.set_message_reaction(
            chat_id=chat_id, message_id=message_id, reaction=[ReactionTypeEmoji(emoji=emoji)],
        )
        return True

    return react
