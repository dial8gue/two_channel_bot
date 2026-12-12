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
    CallbackQuery, DisabledButton, EphemeralMessageParameters, InlineKeyboardButton,
    InlineKeyboardMarkup, Message, ReplyParameters,
)

from bot.analysis_sender import start_analysis_in_background
from bot.filters.admin_filter import IsAdminFilter
from bot.panel.router import group_setting_payload
from config.settings import Config
from services.admin_service import AdminService
from services.analysis_service import AnalysisService
from services.message_service import MessageService
from services.settings_service import (
    KIND_BOOL, KIND_TEXT, SECTIONS_BY_ID, SETTINGS_BY_KEY, SettingsService,
    get_spec, group_sections, group_specs,
)


logger = logging.getLogger(__name__)

PREFIX = "gp"
PERIODS = (1, 3, 6, 12, 24)
TARGET_CHAT = "c"
TARGET_ME = "m"
SETTINGS_ACTIONS = frozenset({"st", "ss", "sk", "so", "sb", "sr", "sa", "sy"})
# Persona preview in the panel (the message limit is 4096 characters)
TEXT_PREVIEW_LIMIT = 1500


def _cb(chat_id: int, action: str, *args) -> str:
    return ":".join([PREFIX, str(chat_id), action, *map(str, args)])


def _button(text: str, data: str, style: Optional[str] = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def _esc(text: str) -> str:
    import html
    return html.escape(str(text), quote=False)


def _short(text: str, limit: int = 40) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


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
    settings_service: Optional[SettingsService] = None,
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
    if settings_service is not None:
        own = len(settings_service.overridden_keys(chat_id))
        rows.append([_button(
            "🎛 Настройки группы" + (f" · {own}" if own else ""), _cb(chat_id, "st"),
        )])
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


# ---------------------------------------------------------------------- #
# Group settings                                                         #
# ---------------------------------------------------------------------- #

def _note(text: str, note: str) -> str:
    return f"{text}\n\n{note}" if note else text


def _section_back(chat_id: int, section_id: str) -> str:
    """Card "back" target: sections with one setting (persona) have no list."""
    return _cb(chat_id, "st") if len(group_specs(section_id)) == 1 else _cb(chat_id, "ss", section_id)


async def build_settings_home(
    bot: Bot,
    chat_id: int,
    title: str,
    settings_service: SettingsService,
    note: str = "",
) -> Tuple[str, InlineKeyboardMarkup]:
    """Overview of the group's own settings and the list of sections."""
    keys = settings_service.overridden_keys(chat_id)
    lines = [
        f"🎛 <b>Настройки группы «{_esc(title)}»</b>",
        "Действуют только здесь. Что не задано, берётся из глобальных настроек.",
    ]
    if keys:
        lines.append("\n<b>Своё в группе</b>")
        for key in keys:
            spec = get_spec(key)
            lines.append(
                f"• {_esc(SECTIONS_BY_ID[spec.section].title)} · {_esc(spec.label)}: "
                f"<code>{_esc(settings_service.display(key, chat_id))}</code>"
            )
    else:
        lines.append("\nСвоих настроек нет, всё как в глобальных.")

    buttons = []
    for section in group_sections():
        own = sum(1 for key in keys if get_spec(key).section == section.id)
        buttons.append(_button(
            section.title + (f" · {own}" if own else ""), _cb(chat_id, "ss", section.id),
        ))
    rows: List[List[InlineKeyboardButton]] = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if keys:
        rows.append([_button("♻️ Сбросить все", _cb(chat_id, "sa"), style="danger")])
    me = await bot.me()
    if getattr(me, "has_main_web_app", False) and me.username:
        rows.append([InlineKeyboardButton(
            text="🖥 Открыть в Mini App", url=f"https://t.me/{me.username}?startapp=g{chat_id}",
        )])
    rows.append([_button("⬅️ Назад", _cb(chat_id, "h"))])
    return _note("\n".join(lines), note), InlineKeyboardMarkup(inline_keyboard=rows)


def build_settings_section(
    chat_id: int,
    section_id: str,
    settings_service: SettingsService,
    note: str = "",
) -> Tuple[str, InlineKeyboardMarkup]:
    """Settings of one section with group values; booleans toggle right here."""
    section = SECTIONS_BY_ID[section_id]
    lines = [f"<b>{_esc(section.title)}</b>", _esc(section.description), ""]
    rows: List[List[InlineKeyboardButton]] = []
    for spec in group_specs(section_id):
        value = settings_service.get(spec.key, chat_id)
        own = settings_service.is_overridden(spec.key, chat_id)
        shown = settings_service.display(spec.key, chat_id)
        lines.append(f"• {_esc(spec.label)}: <code>{_esc(shown)}</code>{' ✎' if own else ''}")
        if spec.kind == KIND_BOOL:
            rows.append([_button(
                f"{'✅' if value else '❌'} {spec.label}", _cb(chat_id, "sb", spec.key),
                style="success" if value else "danger",
            )])
        else:
            rows.append([_button(_short(f"{spec.label}: {shown}"), _cb(chat_id, "sk", spec.key))])
    lines.append("\n<i>✎ — своё значение группы, остальное как в глобальных</i>")
    rows.append([_button("⬅️ Настройки группы", _cb(chat_id, "st"))])
    return _note("\n".join(lines), note), InlineKeyboardMarkup(inline_keyboard=rows)


async def build_setting_card(
    bot: Bot,
    chat_id: int,
    key: str,
    settings_service: SettingsService,
    note: str = "",
) -> Tuple[str, InlineKeyboardMarkup]:
    """One setting: quick options, link to type a value in the private chat, reset."""
    spec = get_spec(key)
    info = settings_service.describe(key, chat_id)
    section = SECTIONS_BY_ID[spec.section]
    text = f"<b>{_esc(section.title)} · {_esc(spec.label)}</b>\n{_esc(spec.help)}\n\n"
    if spec.kind == KIND_TEXT:
        value = str(info["value"] or "")
        if len(value) > TEXT_PREVIEW_LIMIT:
            value = value[:TEXT_PREVIEW_LIMIT] + "…"
        status = "своя для группы" if info["overridden"] else "как в глобальных"
        text += f"Сейчас ({status}, {info['display']}):\n<blockquote expandable>{_esc(value)}</blockquote>"
    else:
        text += f"Сейчас: <code>{_esc(info['display'])}</code>"
        if info["overridden"]:
            text += f"\nГлобально: <code>{_esc(info['default_display'])}</code>"
        else:
            text += " (как в глобальных)"

    options = []
    for option in info["options"]:
        label = _short(option["text"], 24)
        if option["current"]:
            options.append(InlineKeyboardButton(text=label, disabled=DisabledButton(), style="primary"))
        else:
            options.append(_button(label, _cb(chat_id, "so", key, option["index"])))
    rows: List[List[InlineKeyboardButton]] = [options[i:i + 3] for i in range(0, len(options), 3)]
    if info["text_input"]:
        link = await _bot_link(bot, group_setting_payload(chat_id, key))
        if link:
            rows.append([InlineKeyboardButton(text="✏️ Ввести значение в личке", url=link)])
    if info["overridden"]:
        rows.append([_button("↩️ Как в глобальных", _cb(chat_id, "sr", key))])
    rows.append([_button("⬅️ Назад", _section_back(chat_id, spec.section))])
    return _note(text, note), InlineKeyboardMarkup(inline_keyboard=rows)


def build_reset_confirm(chat_id: int, settings_service: SettingsService) -> Tuple[str, InlineKeyboardMarkup]:
    count = len(settings_service.overridden_keys(chat_id))
    text = (
        "♻️ <b>Сбросить настройки группы?</b>\n\n"
        f"Своих значений: {count}. Группа снова будет работать по глобальным настройкам."
    )
    rows = [
        [_button("♻️ Да, сбросить", _cb(chat_id, "sy"), style="danger")],
        [_button("Отмена", _cb(chat_id, "st"))],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _settings_action(
    callback: CallbackQuery,
    bot: Bot,
    admin_service: AdminService,
    settings_service: SettingsService,
    chat_id: int,
    action: str,
    args: List[str],
) -> None:
    """Buttons of the group settings screens (actions st, ss, sk, so, sb, sr, sa, sy)."""
    async def home(note: str = "") -> None:
        title = await _group_title(bot, admin_service, chat_id)
        await _edit(callback, *await build_settings_home(bot, chat_id, title, settings_service, note))

    async def card(key: str, note: str = "") -> None:
        await _edit(callback, *await build_setting_card(bot, chat_id, key, settings_service, note))

    if action == "st":
        await callback.answer()
        await home()
        return
    if action == "sa":
        await callback.answer()
        await _edit(callback, *build_reset_confirm(chat_id, settings_service))
        return
    if action == "sy":
        removed = await settings_service.reset_group(chat_id)
        await callback.answer("Настройки группы сброшены")
        await home(f"✅ Сброшено настроек: {removed}")
        return
    if action == "ss":
        section_id = args[0]
        if section_id not in SECTIONS_BY_ID or not group_specs(section_id):
            await callback.answer()
            return
        await callback.answer()
        specs = group_specs(section_id)
        if len(specs) == 1:
            await card(specs[0].key)
        else:
            await _edit(callback, *build_settings_section(chat_id, section_id, settings_service))
        return

    key = args[0] if args else ""
    spec = SETTINGS_BY_KEY.get(key)
    if spec is None or not spec.per_group:
        await callback.answer()
        return
    try:
        if action == "sk":
            await callback.answer()
            await card(key)
        elif action == "so":
            await settings_service.set_option(key, int(args[1]), chat_id=chat_id)
            await callback.answer("Сохранено")
            await card(key, "✅ Сохранено")
        elif action == "sb":
            value = await settings_service.toggle(key, chat_id=chat_id)
            await callback.answer(f"{spec.label}: {'вкл' if value else 'выкл'}")
            await _edit(callback, *build_settings_section(chat_id, spec.section, settings_service))
        elif action == "sr":
            await settings_service.reset(key, chat_id=chat_id)
            await callback.answer("Как в глобальных")
            await card(key, "↩️ Группа снова использует глобальное значение")
        else:
            await callback.answer()
    except ValueError as e:
        await callback.answer(f"❌ {e}", show_alert=True)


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
        settings_service: Optional[SettingsService] = None,
    ):
        """Show the group panel to the admin only."""
        chat_id = message.chat.id
        text, markup = await build_home(
            bot, chat_id, message.chat.title or str(chat_id),
            admin_service, message_service, config,
            settings_service=settings_service,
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
        settings_service: Optional[SettingsService] = None,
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

            if action in SETTINGS_ACTIONS and settings_service is not None:
                await _settings_action(
                    callback, bot, admin_service, settings_service, chat_id, action, args,
                )
                return

            if action == "an":
                await callback.answer()
                default_hours = (
                    settings_service.get("analysis_period_hours", chat_id)
                    if settings_service is not None else config.analysis_period_hours
                )
                await _edit(callback, *build_periods(chat_id, default_hours))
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
                settings_service=settings_service,
            ))
        except Exception as e:
            logger.error(f"Group panel action '{action}' failed: {e}", exc_info=True)
            try:
                await callback.answer("❌ Ошибка, подробности в логах", show_alert=True)
            except TelegramAPIError:
                pass

    return router
