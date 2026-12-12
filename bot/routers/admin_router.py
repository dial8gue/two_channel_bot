"""
Router for admin text commands that are not covered by the admin panel.

Settings, groups, statistics and database maintenance live in the panel
(/admin, see bot/panel). What stays here:
- /analyze: quick analysis from a group or the private chat;
- alias and gender commands: in a group they work as a reply to a user's
  message, which the panel cannot replace.
"""

import logging
from typing import Optional

from aiogram import Router
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command, CommandObject
from aiogram.enums import ChatType

from bot.analysis_sender import perform_analysis_and_send
from bot.filters.admin_filter import IsAdminFilter
from services.analysis_service import AnalysisService
from services.message_service import MessageService
from services.gender_service import GenderService
from services.alias_service import (
    AliasService, ACTION_SHOW, ACTION_ADD, ACTION_REMOVE, ACTION_CLEAR
)
from config.settings import Config
from utils.user_display import get_user_display_name
from utils.chat_members import make_member_check
from utils.i18n import LANG_RU, lang_for, tr


logger = logging.getLogger(__name__)


def create_admin_router(config: Config) -> Router:
    """
    Create and configure the admin router with all command handlers.
    
    Args:
        config: Bot configuration
        
    Returns:
        Configured router instance
    """
    router = Router(name="admin_router")
    admin_filter = IsAdminFilter(config)
    
    @router.message(Command("analyze"), admin_filter)
    async def cmd_analyze(
        message: Message,
        analysis_service: AnalysisService,
        message_service: MessageService,
        config: Config,
        settings_service=None,
    ):
        """
        Handle /analyze command to analyze messages.
        
        Usage:
            /analyze - Analyze messages from default period
            /analyze 12 - Analyze messages from last 12 hours
        """
        # Replies in a group are seen by everyone: only the private chat follows
        # the interface language
        if message.chat.type == ChatType.PRIVATE:
            lang = lang_for(settings_service, message.from_user)
        else:
            lang = LANG_RU
        try:
            hours: Optional[int] = None
            if message.text and len(message.text.split()) > 1:
                try:
                    hours = int(message.text.split()[1])
                    if hours <= 0 or hours > 24:
                        await message.answer(tr("❌ Период должен быть положительным числом от 1 до 24.", lang))
                        return
                except ValueError:
                    await message.answer(tr("❌ Неверный формат. Используй: /analyze [часы]", lang))
                    return
            
            logger.info(
                "Analysis command received",
                extra={
                    "admin_id": message.from_user.id,
                    "hours": hours,
                    "chat_id": message.chat.id,
                    "chat_type": message.chat.type
                }
            )
            
            if message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]:
                # Command from group - analyze this group directly
                processing_msg = await message.answer("⏳ Анализирую сообщения...")
                try:
                    await perform_analysis_and_send(
                        bot=message.bot,
                        target_chat_id=message.from_user.id if config.debug_mode else message.chat.id,
                        analysis_service=analysis_service,
                        config=config,
                        hours=hours,
                        chat_id_to_analyze=message.chat.id,
                        admin_id=message.from_user.id,
                        typing_chat_id=message.chat.id
                    )
                    await processing_msg.delete()
                except ValueError as e:
                    await processing_msg.delete()
                    await message.answer(f"⚠️ {str(e)}")
                except Exception as e:
                    logger.error(f"Analysis failed: {e}", exc_info=True)
                    await processing_msg.delete()
                    await message.answer("❌ Ошибка при анализе сообщений. Проверь логи для деталей.")
                return
            
            # Private chat - show chat selection
            available_chats = await message_service.get_available_chats()
            if not available_chats:
                await message.answer(tr("❌ Нет доступных чатов с сообщениями.", lang))
                return
            
            period = hours or config.analysis_period_hours
            keyboard_buttons = []
            for chat in available_chats:
                chat_id = chat["chat_id"]
                try:
                    chat_info = await message.bot.get_chat(chat_id)
                    chat_title = chat_info.title or f"Chat {chat_id}"
                except Exception:
                    chat_title = f"Chat {chat_id}"
                keyboard_buttons.append([
                    InlineKeyboardButton(
                        text=tr("{title} ({count} сообщ.)", lang,
                                title=chat_title, count=chat["message_count"]),
                        callback_data=f"analyze:{chat_id}:{period}"
                    )
                ])
            
            total_messages = sum(chat["message_count"] for chat in available_chats)
            keyboard_buttons.append([
                InlineKeyboardButton(
                    text=tr("📊 Все чаты ({count} сообщ.)", lang, count=total_messages),
                    callback_data=f"analyze:all:{period}"
                )
            ])
            
            await message.answer(
                tr("Выбери чат для анализа:", lang),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
            )
                
        except Exception as e:
            logger.error(
                f"Error in analyze command: {e}",
                extra={"admin_id": message.from_user.id if message.from_user else None},
                exc_info=True
            )
            await message.answer(tr("❌ Произошла ошибка при выполнении команды.", lang))
    
    @router.callback_query(lambda c: c.data and c.data.startswith("analyze:"))
    async def callback_analyze_chat(
        callback: CallbackQuery,
        analysis_service: AnalysisService,
        config: Config,
        settings_service=None,
    ):
        """
        Handle callback from chat selection for analysis.
        
        Callback data format: analyze:<chat_id|all>:<hours>
        """
        if callback.from_user is None or callback.from_user.id != config.admin_id:
            await callback.answer()
            return
        lang = lang_for(settings_service, callback.from_user)
        try:
            _, chat_id_str, hours_str = callback.data.split(":")
            hours = int(hours_str)
            chat_id_to_analyze = None if chat_id_str == "all" else int(chat_id_str)
            
            await callback.answer()
            # Delete the selection message - typing indicator is enough
            await callback.message.delete()
            
            logger.info(
                "Analysis callback received",
                extra={
                    "admin_id": callback.from_user.id,
                    "chat_id_to_analyze": chat_id_to_analyze,
                    "hours": hours
                }
            )
            
            try:
                await perform_analysis_and_send(
                    bot=callback.bot,
                    target_chat_id=callback.from_user.id,
                    analysis_service=analysis_service,
                    config=config,
                    hours=hours,
                    chat_id_to_analyze=chat_id_to_analyze,
                    admin_id=callback.from_user.id,
                    typing_chat_id=callback.message.chat.id,
                    bypass_cache=True  # Private chat - no cache
                )
            except ValueError as e:
                await callback.bot.send_message(callback.from_user.id, f"⚠️ {str(e)}")
            except Exception as e:
                logger.error(f"Analysis failed: {e}", exc_info=True)
                await callback.bot.send_message(
                    callback.from_user.id,
                    tr("❌ Ошибка при анализе сообщений. Проверь логи для деталей.", lang)
                )
                
        except Exception as e:
            logger.error(
                f"Error in analyze callback: {e}",
                extra={"admin_id": callback.from_user.id if callback.from_user else None},
                exc_info=True
            )
            try:
                await callback.answer(tr("❌ Произошла ошибка", lang), show_alert=True)
            except Exception:
                pass

    @router.message(Command("set_gender"), admin_filter)
    async def cmd_set_gender(
        message: Message,
        command: CommandObject,
        gender_service: GenderService,
        config: Config
    ):
        """
        Set gender of a specific user (global, stored in the DB).
        
        Usage: /set_gender @username f|m (or numeric user id); /set_gender @username clear
        In a group it also works as a reply to the user's message: /set_gender f
        """
        try:
            args = command.args or ""
            reply_target = None
            reply_msg = message.reply_to_message
            if reply_msg and reply_msg.from_user and not reply_msg.from_user.is_bot:
                reply_target = (
                    reply_msg.from_user.id,
                    get_user_display_name(reply_msg.from_user)
                )
            
            if not args.strip() and reply_target is None:
                await message.answer(
                    "Использование: /set_gender @username f|m\n"
                    "f - женский, m - мужской, clear - сбросить.\n"
                    "Вместо @username можно указать числовой id. "
                    "Пользователь должен быть среди сохранённых сообщений "
                    "или ему уже должен быть задан пол.",
                    parse_mode=None
                )
                return
            
            text = await gender_service.handle_command(
                actor_id=message.from_user.id,
                actor_name=get_user_display_name(message.from_user),
                is_admin=True,
                args=args,
                reply_target=reply_target
            )
            await message.answer(text, parse_mode=None)
        except Exception as e:
            logger.error(f"Error in /set_gender command: {e}", exc_info=True)
            await message.answer("❌ Не удалось сохранить пол.")
    
    def _group_member_check(message: Message):
        """Membership predicate for lists shown in a group; None in a private chat."""
        if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
            return make_member_check(message.bot, message.chat.id)
        return None

    async def _answer_long(message: Message, text: str) -> None:
        """Send plain text split into chunks that fit Telegram limits."""
        chunk = ""
        for line in text.split("\n"):
            if len(chunk) + len(line) + 1 > 3500:
                await message.answer(chunk, parse_mode=None)
                chunk = ""
            chunk += line + "\n"
        if chunk:
            await message.answer(chunk, parse_mode=None)

    @router.message(Command("genders"), admin_filter)
    async def cmd_genders(message: Message, gender_service: GenderService):
        """
        Show users with a saved gender (plain text, split to fit limits).

        In a private chat: everyone. In a group: only current members of the group.
        """
        try:
            text = await gender_service.format_list(_group_member_check(message))
            await _answer_long(message, text)
        except Exception as e:
            logger.error(f"Error in /genders command: {e}", exc_info=True)
            await message.answer("❌ Не удалось получить список.")
    
    async def _run_alias_command(
        message: Message,
        command: CommandObject,
        alias_service: AliasService,
        action: str
    ) -> None:
        """
        Common handler of the alias commands (private chat or group).

        In a group the target user may be given by replying to his message.
        """
        name = command.command
        try:
            reply_target = None
            reply_msg = message.reply_to_message
            if reply_msg and reply_msg.from_user and not reply_msg.from_user.is_bot:
                reply_target = (
                    reply_msg.from_user.id,
                    get_user_display_name(reply_msg.from_user)
                )
            text = await alias_service.handle_command(
                action=action,
                args=command.args or "",
                reply_target=reply_target,
                member_check=_group_member_check(message)
            )
            await _answer_long(message, text)
            logger.info(
                f"/{name} command completed",
                extra={"admin_id": message.from_user.id, "chat_id": message.chat.id}
            )
        except Exception as e:
            logger.error(f"Error in /{name} command: {e}", exc_info=True)
            await message.answer("❌ Не удалось выполнить команду с алиасами.")

    @router.message(Command("aliases"), admin_filter)
    async def cmd_aliases(message: Message, command: CommandObject, alias_service: AliasService):
        """Show all aliases, or aliases of one user (@username, id or reply)."""
        await _run_alias_command(message, command, alias_service, ACTION_SHOW)

    @router.message(Command("set_alias"), admin_filter)
    async def cmd_set_alias(message: Message, command: CommandObject, alias_service: AliasService):
        """Add aliases: /set_alias @username Алиса, Элис (or as a reply in a group)."""
        await _run_alias_command(message, command, alias_service, ACTION_ADD)

    @router.message(Command("del_alias"), admin_filter)
    async def cmd_del_alias(message: Message, command: CommandObject, alias_service: AliasService):
        """Remove given aliases: /del_alias @username Элис (or as a reply in a group)."""
        await _run_alias_command(message, command, alias_service, ACTION_REMOVE)

    @router.message(Command("clear_alias"), admin_filter)
    async def cmd_clear_alias(message: Message, command: CommandObject, alias_service: AliasService):
        """Remove all aliases of a user: /clear_alias @username (or as a reply in a group)."""
        await _run_alias_command(message, command, alias_service, ACTION_CLEAR)

    return router
