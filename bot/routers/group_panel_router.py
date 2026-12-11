"""
Admin panel inside a group, shown as an ephemeral message (Bot API 10.2+).

The admin sends /admin in a group; the panel is visible only to him. If the
command was not ephemeral (old client, or the command is not registered as
ephemeral for the admin) the bot tries an ephemeral message by user id, which
works when the bot is a chat administrator, and otherwise sends the panel to
the private chat.

Callback data: gp:<chat_id>:<action>[:<arg>[:<arg>]]
"""
import logging
from typing import List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery, EphemeralMessageParameters, InlineKeyboardButton,
    InlineKeyboardMarkup, Message, ReplyParameters,
)

from bot.analysis_sender import start_analysis_in_background
from bot.filters.admin_filter import IsAdminFilter
from config.settings import Config
from services.admin_service import AdminService
from services.analysis_service import AnalysisService
from services.message_service import MessageService


logger = logging.getLogger(__name__)

PREFIX = "gp"
PERIODS = (1, 3, 6, 12, 24)
TARGET_CHAT = "c"
TARGET_ME = "m"


def _cb(chat_id: int, action: str, *args) -> str:
    return ":".join([PREFIX, str(chat_id), action, *map(str, args)])


def _button(text: str, data: str, style: Optional[str] = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def _esc(text: str) -> str:
    import html
    return html.escape(str(text), quote=False)


async def _bot_link(bot: Bot, payload: str) -> Optional[str]:
    me = await bot.me()
    return f"https://t.me/{me.username}?start={payload}" if me.username else None


async def build_home(
    bot: Bot,
    chat_id: int,
    title: str,
    admin_service: AdminService,
    message_service: MessageService,
    config: Config,
    note: str = "",
) -> Tuple[str, InlineKeyboardMarkup]:
    """Main screen of the group panel."""
    enabled = await admin_service.is_group_enabled(chat_id)
    chats = await message_service.get_available_chats()
    count = next((c["message_count"] for c in chats if c["chat_id"] == chat_id), 0)
    text = (
        f"⚙️ <b>Панель группы «{_esc(title)}»</b>\n"
        "Видна только тебе.\n\n"
        f"Бот в группе: {'✅ работает' if enabled else '⛔ выключен'}\n"
        f"Сбор сообщений: {'✅' if config.collection_enabled else '❌'}\n"
        f"Сообщений в базе: {count}"
    )
    if note:
        text += f"\n\n{note}"
    rows: List[List[InlineKeyboardButton]] = [
        [_button("📊 Анализ", _cb(chat_id, "an"), style="primary")],
        [_button(
            "⏸ Выключить бота здесь" if enabled else "▶️ Включить бота здесь",
            _cb(chat_id, "tg"),
            style="danger" if enabled else "success",
        )],
    ]
    link = await _bot_link(bot, "admin")
    if link:
        rows.append([InlineKeyboardButton(text="⚙️ Полная панель в личке", url=link)])
    me = await bot.me()
    # web_app buttons are not allowed in groups and ephemeral messages; the
    # Main Mini App link (configured in @BotFather) opens the app instead
    if getattr(me, "has_main_web_app", False) and me.username:
        rows.append([InlineKeyboardButton(
            text="🖥 Mini App", url=f"https://t.me/{me.username}?startapp=admin",
        )])
    rows.append([_button("✖️ Закрыть", _cb(chat_id, "x"))])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def build_periods(chat_id: int, default_hours: int) -> Tuple[str, InlineKeyboardMarkup]:
    text = "📊 <b>Анализ</b>\n\nЗа сколько часов?"
    row = [
        _button(f"{h} ч", _cb(chat_id, "p", h), style="primary" if h == default_hours else None)
        for h in PERIODS
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=[row, [_button("⬅️ Назад", _cb(chat_id, "h"))]])


def build_targets(chat_id: int, hours: int) -> Tuple[str, InlineKeyboardMarkup]:
    text = f"📊 <b>Анализ за {hours} ч</b>\n\nКуда отправить результат?"
    rows = [
        [_button("📢 В группу", _cb(chat_id, "r", hours, TARGET_CHAT))],
        [_button("🔒 Мне в личку", _cb(chat_id, "r", hours, TARGET_ME))],
        [_button("⬅️ Назад", _cb(chat_id, "an"))],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit(callback: CallbackQuery, text: str, markup: Optional[InlineKeyboardMarkup]) -> None:
    """Edit the panel message: ephemeral messages have their own edit method."""
    message = callback.message
    if message is None:
        return
    if getattr(message, "ephemeral_message_id", None):
        await callback.bot.edit_ephemeral_message_text(
            chat_id=message.chat.id,
            receiver_user_id=callback.from_user.id,
            ephemeral_message_id=message.ephemeral_message_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
    else:
        await message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def _delete(callback: CallbackQuery) -> None:
    message = callback.message
    if message is None:
        return
    try:
        if getattr(message, "ephemeral_message_id", None):
            await callback.bot.delete_ephemeral_message(
                chat_id=message.chat.id,
                receiver_user_id=callback.from_user.id,
                ephemeral_message_id=message.ephemeral_message_id,
            )
        else:
            await message.delete()
    except TelegramAPIError as e:
        logger.debug(f"Could not delete group panel: {e}")


async def _group_title(bot: Bot, admin_service: AdminService, chat_id: int) -> str:
    group = await admin_service.get_group(chat_id)
    if group:
        return group.title
    try:
        chat = await bot.get_chat(chat_id)
        return chat.title or str(chat_id)
    except TelegramAPIError:
        return str(chat_id)


def create_group_panel_router(config: Config) -> Router:
    """Router with /admin in groups and the buttons of the group panel."""
    router = Router(name="group_panel_router")
    admin_filter = IsAdminFilter(config)

    @router.message(
        Command("admin"),
        F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
        admin_filter,
    )
    async def cmd_group_admin(
        message: Message,
        bot: Bot,
        admin_service: AdminService,
        message_service: MessageService,
        config: Config,
    ):
        """Show the group panel to the admin only."""
        chat_id = message.chat.id
        text, markup = await build_home(
            bot, chat_id, message.chat.title or str(chat_id),
            admin_service, message_service, config,
        )
        admin_id = message.from_user.id

        if message.ephemeral_message_id:
            # Ephemeral command: the reply must be ephemeral too (within 15 seconds)
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
                ephemeral_message_parameters=EphemeralMessageParameters(receiver_user_id=admin_id),
                reply_parameters=ReplyParameters(ephemeral_message_id=message.ephemeral_message_id),
            )
            return

        # Regular command: everyone saw it, try to clean it up
        try:
            await message.delete()
        except TelegramAPIError:
            pass
        try:
            # Works when the bot is an administrator of the chat
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
                ephemeral_message_parameters=EphemeralMessageParameters(receiver_user_id=admin_id),
            )
        except TelegramAPIError as e:
            logger.info(f"Ephemeral panel unavailable in {chat_id}, sending to private chat: {e}")
            await bot.send_message(
                chat_id=admin_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )

    @router.callback_query(F.data.startswith(f"{PREFIX}:"))
    async def on_group_panel(
        callback: CallbackQuery,
        bot: Bot,
        admin_service: AdminService,
        message_service: MessageService,
        analysis_service: AnalysisService,
        config: Config,
    ):
        """Buttons of the group panel."""
        if callback.from_user.id != config.admin_id:
            await callback.answer("Эта панель только для администратора бота", show_alert=True)
            return
        try:
            _, chat_id_str, action, *args = callback.data.split(":")
            chat_id = int(chat_id_str)
        except ValueError:
            await callback.answer()
            return

        try:
            if action == "x":
                await callback.answer()
                await _delete(callback)
                return

            if action == "an":
                await callback.answer()
                await _edit(callback, *build_periods(chat_id, config.analysis_period_hours))
                return

            if action == "p":
                await callback.answer()
                await _edit(callback, *build_targets(chat_id, int(args[0])))
                return

            note = ""
            if action == "tg":
                enabled = await admin_service.is_group_enabled(chat_id)
                await admin_service.toggle_group(chat_id, enabled=not enabled)
                await callback.answer("Бот выключен в группе" if enabled else "Бот включён в группе")
            elif action == "r":
                hours, target = int(args[0]), args[1]
                to_group = target == TARGET_CHAT
                start_analysis_in_background(
                    bot=bot,
                    target_chat_id=(
                        chat_id if to_group and not config.debug_mode else callback.from_user.id
                    ),
                    analysis_service=analysis_service,
                    config=config,
                    hours=hours,
                    chat_id_to_analyze=chat_id,
                    admin_id=callback.from_user.id,
                )
                await callback.answer("⏳ Анализ запущен")
                where = "в группу" if to_group else "тебе в личку"
                note = f"⏳ Анализ за {hours} ч запущен, результат придёт {where}."
            else:
                await callback.answer()

            title = await _group_title(bot, admin_service, chat_id)
            await _edit(callback, *await build_home(
                bot, chat_id, title, admin_service, message_service, config, note=note,
            ))
        except Exception as e:
            logger.error(f"Group panel action '{action}' failed: {e}", exc_info=True)
            try:
                await callback.answer("❌ Ошибка, подробности в логах", show_alert=True)
            except TelegramAPIError:
                pass

    return router
