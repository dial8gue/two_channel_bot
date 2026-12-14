"""
Admin panel inside a group, shown as an ephemeral message (Bot API 10.2+).

The admin sends /admin in a group; the panel is visible only to him. If the
command was not ephemeral (old client, or the command is not registered as
ephemeral for the admin) the bot tries an ephemeral message by user id, which
works when the bot is a chat administrator, and otherwise sends the panel to
the private chat.

Texts follow the interface language (utils/i18n.py): builders take ``lang``.

Callback data: gp:<chat_id>:<action>[:<arg>[:<arg>]]
"""
import logging
from typing import List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery, DisabledButton, EphemeralMessageParameters, InaccessibleMessage,
    InlineKeyboardButton, InlineKeyboardMarkup, Message, ReplyParameters,
)

from bot.analysis_sender import start_analysis_in_background
from bot.filters.admin_filter import IsAdminFilter
from bot.initiative_text import (
    history_html, load_history, preview_lines, run_result_text,
    status_lines as initiative_status_lines,
)
from bot.panel.router import group_setting_payload
from config.settings import Config
from services.admin_service import AdminService
from services.analysis_service import AnalysisService
from services.message_service import MessageService
from services.settings_service import (
    KIND_BOOL, KIND_TEXT, SECTIONS_BY_ID, SETTINGS_BY_KEY, SettingsService,
    get_spec, group_sections, group_specs,
)
from utils.i18n import LANG_RU, error_text, lang_for, tr


logger = logging.getLogger(__name__)

PREFIX = "gp"
PERIODS = (1, 3, 6, 12, 24)
TARGET_CHAT = "c"
TARGET_ME = "m"
SETTINGS_ACTIONS = frozenset({"st", "ss", "sk", "sd", "so", "sb", "sr", "sa", "sy"})
# Persona preview in the panel (the message limit is 4096 characters)
TEXT_PREVIEW_LIMIT = 1500
# Edit error when the panel already shows the same content
NOT_MODIFIED = "message is not modified"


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
    lang: str = LANG_RU,
    initiative_service=None,
) -> Tuple[str, InlineKeyboardMarkup]:
    """Main screen of the group panel."""
    enabled = await admin_service.is_group_enabled(chat_id)
    chats = await message_service.get_available_chats()
    count = next((c["message_count"] for c in chats if c["chat_id"] == chat_id), 0)
    text = tr(
        "⚙️ <b>Панель группы «{title}»</b>\n"
        "Видна только тебе.\n\n"
        "Бот в группе: {status}\n"
        "Сбор сообщений: {collection}\n"
        "Сообщений в базе: {count}",
        lang,
        title=_esc(title),
        status=tr("✅ работает", lang) if enabled else tr("⛔ выключен", lang),
        collection="✅" if config.collection_enabled else "❌",
        count=count,
    )
    if initiative_service is not None:
        try:
            status = await initiative_service.status(chat_id)
            text += "\n\n" + "\n".join(_esc(line) for line in initiative_status_lines(status, lang))
        except Exception as e:
            logger.warning(f"Failed to read the initiative status of {chat_id}: {e}")
    if note:
        text += f"\n\n{note}"
    rows: List[List[InlineKeyboardButton]] = [
        [_button(tr("📊 Анализ", lang), _cb(chat_id, "an"))],
        [_button(
            tr("⏸ Выключить бота здесь", lang) if enabled else tr("▶️ Включить бота здесь", lang),
            _cb(chat_id, "tg"),
            style="danger" if enabled else "success",
        )],
    ]
    if initiative_service is not None:
        rows.append([
            _button(tr("💭 Написать сейчас", lang), _cb(chat_id, "iw")),
            _button(tr("👁 Предпросмотр", lang), _cb(chat_id, "iv")),
        ])
        rows.append([_button(tr("📜 Инициативы", lang), _cb(chat_id, "il"))])
    if settings_service is not None:
        own = len(settings_service.overridden_keys(chat_id))
        rows.append([_button(
            tr("🎛️ Настройки группы", lang) + (f" · {own}" if own else ""), _cb(chat_id, "st"),
        )])
    link = await _bot_link(bot, "admin")
    if link:
        rows.append([InlineKeyboardButton(text=tr("⚙️ Полная панель в личке", lang), url=link)])
    me = await bot.me()
    # web_app buttons are not allowed in groups and ephemeral messages; the
    # Main Mini App link (configured in @BotFather) opens the app instead
    if getattr(me, "has_main_web_app", False) and me.username:
        rows.append([InlineKeyboardButton(
            text=tr("🖥 Mini App", lang), url=f"https://t.me/{me.username}?startapp=admin",
        )])
    rows.append([_button(tr("✖️ Закрыть", lang), _cb(chat_id, "x"))])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def build_initiative_log(
    chat_id: int, title: str, initiative_service, admin_service: AdminService,
    lang: str = LANG_RU,
) -> Tuple[str, InlineKeyboardMarkup]:
    """Latest initiative attempts of the group."""
    items = await load_history(initiative_service, admin_service, chat_id, lang)
    text = tr("📜 <b>Инициативы «{title}»</b>", lang, title=_esc(title)) + "\n\n" \
        + history_html(items, lang)
    rows = [
        [_button(tr("🔄 Обновить", lang), _cb(chat_id, "il"))],
        [_button(tr("⬅️ Назад", lang), _cb(chat_id, "h"))],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def build_periods(chat_id: int, default_hours: int, lang: str = LANG_RU) -> Tuple[str, InlineKeyboardMarkup]:
    text = tr("📊 <b>Анализ</b>\n\nЗа сколько часов?", lang)
    row = [
        _button(tr("{hours} ч", lang, hours=h), _cb(chat_id, "p", h),
                style="primary" if h == default_hours else None)
        for h in PERIODS
    ]
    back = [_button(tr("⬅️ Назад", lang), _cb(chat_id, "h"))]
    return text, InlineKeyboardMarkup(inline_keyboard=[row, back])


def build_targets(chat_id: int, hours: int, lang: str = LANG_RU) -> Tuple[str, InlineKeyboardMarkup]:
    text = tr("📊 <b>Анализ за {hours} ч</b>\n\nКуда отправить результат?", lang, hours=hours)
    rows = [
        [_button(tr("📢 В группу", lang), _cb(chat_id, "r", hours, TARGET_CHAT))],
        [_button(tr("🔒 Мне в личку", lang), _cb(chat_id, "r", hours, TARGET_ME))],
        [_button(tr("⬅️ Назад", lang), _cb(chat_id, "an"))],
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
    lang: str = LANG_RU,
) -> Tuple[str, InlineKeyboardMarkup]:
    """Overview of the group's own settings and the list of sections."""
    keys = settings_service.overridden_keys(chat_id)
    lines = [
        tr("🎛️ <b>Настройки группы «{title}»</b>", lang, title=_esc(title)),
        tr("Действуют только здесь. Что не задано, берётся из глобальных настроек.", lang),
    ]
    if keys:
        lines.append("\n" + tr("<b>Своё в группе</b>", lang))
        for key in keys:
            spec = get_spec(key)
            lines.append(
                f"• {_esc(tr(SECTIONS_BY_ID[spec.section].title, lang))} · {_esc(tr(spec.label, lang))}: "
                f"<code>{_esc(settings_service.display(key, chat_id, lang=lang))}</code>"
            )
    else:
        lines.append("\n" + tr("Своих настроек нет, всё как в глобальных.", lang))

    buttons = []
    for section in group_sections():
        own = sum(1 for key in keys if get_spec(key).section == section.id)
        buttons.append(_button(
            tr(section.title, lang) + (f" · {own}" if own else ""), _cb(chat_id, "ss", section.id),
        ))
    rows: List[List[InlineKeyboardButton]] = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if keys:
        rows.append([_button(tr("♻️ Сбросить все", lang), _cb(chat_id, "sa"), style="danger")])
    me = await bot.me()
    if getattr(me, "has_main_web_app", False) and me.username:
        rows.append([InlineKeyboardButton(
            text=tr("🖥 Открыть в Mini App", lang),
            url=f"https://t.me/{me.username}?startapp=g{chat_id}",
        )])
    rows.append([_button(tr("⬅️ Назад", lang), _cb(chat_id, "h"))])
    return _note("\n".join(lines), note), InlineKeyboardMarkup(inline_keyboard=rows)


def build_settings_section(
    chat_id: int,
    section_id: str,
    settings_service: SettingsService,
    note: str = "",
    lang: str = LANG_RU,
) -> Tuple[str, InlineKeyboardMarkup]:
    """Settings of one section with group values; booleans toggle right here."""
    section = SECTIONS_BY_ID[section_id]
    lines = [f"<b>{_esc(tr(section.title, lang))}</b>", _esc(tr(section.description, lang)), ""]
    rows: List[List[InlineKeyboardButton]] = []
    for spec in group_specs(section_id):
        value = settings_service.get(spec.key, chat_id)
        own = settings_service.is_overridden(spec.key, chat_id)
        shown = settings_service.display(spec.key, chat_id, lang=lang)
        label = tr(spec.label, lang)
        lines.append(f"• {_esc(label)}: <code>{_esc(shown)}</code>{' ✎' if own else ''}")
        if spec.kind == KIND_BOOL:
            rows.append([_button(
                f"{'✅' if value else '❌'} {label}", _cb(chat_id, "sb", spec.key),
                style="success" if value else "danger",
            )])
        else:
            rows.append([_button(_short(f"{label}: {shown}"), _cb(chat_id, "sk", spec.key))])
    lines.append("\n<i>" + tr("✎ — своё значение группы, остальное как в глобальных", lang) + "</i>")
    rows.append([_button(tr("⬅️ Настройки группы", lang), _cb(chat_id, "st"))])
    return _note("\n".join(lines), note), InlineKeyboardMarkup(inline_keyboard=rows)


async def build_setting_card(
    bot: Bot,
    chat_id: int,
    key: str,
    settings_service: SettingsService,
    note: str = "",
    lang: str = LANG_RU,
    show_default: bool = False,
) -> Tuple[str, InlineKeyboardMarkup]:
    """
    One setting: quick options, link to type a value in the private chat, reset.
    ``show_default``: a text setting shows the global text instead of the group's.
    """
    spec = get_spec(key)
    info = settings_service.describe(key, chat_id, lang=lang)
    section = SECTIONS_BY_ID[spec.section]
    text = (
        f"<b>{_esc(tr(section.title, lang))} · {_esc(info['label'])}</b>\n"
        f"{_esc(info['help'])}\n\n"
    )
    default_text = info.get("default_text") or ""
    can_show_default = (spec.kind == KIND_TEXT and info["overridden"] and bool(default_text)
                        and default_text != (info["value"] or ""))
    if spec.kind == KIND_TEXT:
        shown = default_text if show_default and can_show_default else str(info["value"] or "")
        value = shown
        if len(value) > TEXT_PREVIEW_LIMIT:
            value = value[:TEXT_PREVIEW_LIMIT] + "…"
        if show_default and can_show_default:
            text += tr("Глобальный текст ({count} симв.):", lang, count=len(shown))
        else:
            status = tr("своя для группы", lang) if info["overridden"] else tr("как в глобальных", lang)
            text += tr("Сейчас ({status}, {size}):", lang, status=status, size=_esc(info["display"]))
        if value:
            text += f"\n<blockquote expandable>{_esc(value)}</blockquote>"
    else:
        text += tr("Сейчас: <code>{value}</code>", lang, value=_esc(info["display"]))
        if info["overridden"]:
            text += "\n" + tr("Глобально: <code>{value}</code>", lang, value=_esc(info["default_display"]))
        else:
            text += tr(" (как в глобальных)", lang)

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
            rows.append([InlineKeyboardButton(text=tr("✏️ Ввести значение в личке", lang), url=link)])
    if can_show_default:
        if show_default:
            rows.append([_button(tr("📄 Показать текущий", lang), _cb(chat_id, "sk", key))])
        else:
            rows.append([_button(tr("📄 Глобальный текст", lang), _cb(chat_id, "sd", key))])
    if info["overridden"]:
        rows.append([_button(tr("↩️ Как в глобальных", lang), _cb(chat_id, "sr", key))])
    rows.append([_button(tr("⬅️ Назад", lang), _section_back(chat_id, spec.section))])
    return _note(text, note), InlineKeyboardMarkup(inline_keyboard=rows)


def build_reset_confirm(
    chat_id: int, settings_service: SettingsService, lang: str = LANG_RU,
) -> Tuple[str, InlineKeyboardMarkup]:
    count = len(settings_service.overridden_keys(chat_id))
    text = tr(
        "♻️ <b>Сбросить настройки группы?</b>\n\n"
        "Своих значений: {count}. Группа снова будет работать по глобальным настройкам.",
        lang, count=count,
    )
    rows = [
        [_button(tr("♻️ Да, сбросить", lang), _cb(chat_id, "sy"), style="danger")],
        [_button(tr("Отмена", lang), _cb(chat_id, "st"))],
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
    lang: str = LANG_RU,
) -> None:
    """Buttons of the group settings screens (actions st, ss, sk, sd, so, sb, sr, sa, sy)."""
    async def home(note: str = "") -> None:
        title = await _group_title(bot, admin_service, chat_id)
        await _edit(callback, *await build_settings_home(
            bot, chat_id, title, settings_service, note, lang=lang,
        ))

    async def card(key: str, note: str = "", show_default: bool = False) -> None:
        await _edit(callback, *await build_setting_card(
            bot, chat_id, key, settings_service, note, lang=lang, show_default=show_default,
        ))

    if action == "st":
        await callback.answer()
        await home()
        return
    if action == "sa":
        await callback.answer()
        await _edit(callback, *build_reset_confirm(chat_id, settings_service, lang=lang))
        return
    if action == "sy":
        removed = await settings_service.reset_group(chat_id)
        await callback.answer(tr("Настройки группы сброшены", lang))
        await home("✅ " + tr("Сброшено настроек: {count}", lang, count=removed))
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
            await _edit(callback, *build_settings_section(chat_id, section_id, settings_service, lang=lang))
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
        elif action == "sd":
            await callback.answer()
            await card(key, show_default=True)
        elif action == "so":
            await settings_service.set_option(key, int(args[1]), chat_id=chat_id)
            await callback.answer(tr("Сохранено", lang))
            await card(key, "✅ " + tr("Сохранено", lang))
        elif action == "sb":
            value = await settings_service.toggle(key, chat_id=chat_id)
            await callback.answer(f"{tr(spec.label, lang)}: {tr('вкл' if value else 'выкл', lang)}")
            await _edit(callback, *build_settings_section(chat_id, spec.section, settings_service, lang=lang))
        elif action == "sr":
            await settings_service.reset(key, chat_id=chat_id)
            await callback.answer(tr("Как в глобальных", lang))
            await card(key, tr("↩️ Группа снова использует глобальное значение", lang))
        else:
            await callback.answer()
    except ValueError as e:
        await callback.answer(f"❌ {error_text(e, lang)}", show_alert=True)


def _accessible(message) -> bool:
    return message is not None and not isinstance(message, InaccessibleMessage)


def _panel_chat_id(callback: CallbackQuery) -> Optional[int]:
    """Chat of the panel: from the message, or the group id from callback data."""
    if callback.message is not None:
        return callback.message.chat.id
    try:
        return int(callback.data.split(":")[1])
    except (AttributeError, IndexError, ValueError):
        return None


async def _edit(callback: CallbackQuery, text: str, markup: Optional[InlineKeyboardMarkup]) -> None:
    """Edit the panel message: ephemeral messages have their own edit method.

    An ephemeral message can expire on the server while the client still
    shows it, and then the button press comes with an inaccessible message or
    the edit fails. Pressing a button used to do nothing in that case. Now a
    fresh panel is sent as an ephemeral reply to the callback query, which
    Telegram delivers to the exact client that pressed the button.
    """
    message = callback.message
    if _accessible(message):
        try:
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
            return
        except TelegramBadRequest as e:
            if NOT_MODIFIED in str(e).lower():
                return
            logger.warning(f"Could not edit group panel in {message.chat.id}, sending a new one: {e}")
    else:
        logger.warning(f"Group panel button without an accessible message in {_panel_chat_id(callback)}, "
                       f"sending a new panel")
    await _resend(callback, text, markup)


async def _resend(callback: CallbackQuery, text: str, markup: Optional[InlineKeyboardMarkup]) -> None:
    """Send the panel anew when the old message can't be edited."""
    message = callback.message
    if message is not None and message.chat.type == ChatType.PRIVATE:
        await callback.bot.send_message(
            chat_id=message.chat.id, text=text, parse_mode=ParseMode.HTML, reply_markup=markup,
        )
        return
    sent = await callback.bot.send_message(
        chat_id=_panel_chat_id(callback),
        text=text,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
        ephemeral_message_parameters=EphemeralMessageParameters(callback_query_id=callback.id),
    )
    # Remove the stale panel if it still exists. Ephemeral ids are reused after
    # a message expires, so never delete the id the new panel just got.
    old_id = getattr(message, "ephemeral_message_id", None) if _accessible(message) else None
    if old_id and old_id != getattr(sent, "ephemeral_message_id", None):
        await _delete(callback)


async def _delete(callback: CallbackQuery) -> None:
    message = callback.message
    if not _accessible(message):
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
        initiative_service=None,
    ):
        """Show the group panel to the admin only."""
        chat_id = message.chat.id
        text, markup = await build_home(
            bot, chat_id, message.chat.title or str(chat_id),
            admin_service, message_service, config,
            settings_service=settings_service,
            lang=lang_for(settings_service, message.from_user),
            initiative_service=initiative_service,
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
        initiative_service=None,
    ):
        """Buttons of the group panel."""
        lang = lang_for(settings_service, callback.from_user)
        if callback.from_user.id != config.admin_id:
            await callback.answer(tr("Эта панель только для администратора бота", lang), show_alert=True)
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
                    lang=lang,
                )
                return

            if action == "an":
                await callback.answer()
                default_hours = (
                    settings_service.get("analysis_period_hours", chat_id)
                    if settings_service is not None else config.analysis_period_hours
                )
                await _edit(callback, *build_periods(chat_id, default_hours, lang=lang))
                return

            if action == "p":
                await callback.answer()
                await _edit(callback, *build_targets(chat_id, int(args[0]), lang=lang))
                return

            if action == "il" and initiative_service is not None:
                await callback.answer()
                title = await _group_title(bot, admin_service, chat_id)
                await _edit(callback, *await build_initiative_log(
                    chat_id, title, initiative_service, admin_service, lang=lang,
                ))
                return

            note = ""
            if action == "tg":
                enabled = await admin_service.is_group_enabled(chat_id)
                await admin_service.toggle_group(chat_id, enabled=not enabled)
                await callback.answer(
                    tr("Бот выключен в группе", lang) if enabled else tr("Бот включён в группе", lang)
                )
            elif action == "iw" and initiative_service is not None:
                await callback.answer(tr("⏳ Пишу сообщение…", lang))
                result = await initiative_service.run(chat_id, force=True)
                note = run_result_text(result.code, bool(config.debug_mode), lang)
            elif action == "iv" and initiative_service is not None:
                await callback.answer(tr("⏳ Пишу сообщение…", lang))
                result = await initiative_service.run(chat_id, preview=True)
                note = "\n".join(_esc(line) for line in preview_lines(result, lang))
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
                await callback.answer(tr("⏳ Анализ запущен", lang))
                if to_group:
                    note = tr("⏳ Анализ за {hours} ч запущен, результат придёт в группу.", lang, hours=hours)
                else:
                    note = tr("⏳ Анализ за {hours} ч запущен, результат придёт тебе в личку.", lang, hours=hours)
            else:
                await callback.answer()

            title = await _group_title(bot, admin_service, chat_id)
            await _edit(callback, *await build_home(
                bot, chat_id, title, admin_service, message_service, config, note=note,
                settings_service=settings_service, lang=lang,
                initiative_service=initiative_service,
            ))
        except Exception as e:
            logger.error(f"Group panel action '{action}' failed: {e}", exc_info=True)
            try:
                await callback.answer(tr("❌ Ошибка, подробности в логах", lang), show_alert=True)
            except TelegramAPIError:
                pass

    return router
