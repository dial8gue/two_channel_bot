"""
Windows of the admin panel.

Setting screens are generated from the registry in services/settings_service.py:
a new SettingSpec shows up in its section without changes here.

All texts are Russian source strings passed through ``tr`` / ``Tr``
(utils/i18n.py); English translations live in utils/i18n_en.py.
"""
import logging
from typing import Any, Dict, List, Optional

from aiogram import Bot, F
from aiogram.enums import ContentType, ParseMode
from aiogram.types import CallbackQuery, Message
from aiogram_dialog import Dialog, DialogManager, ShowMode, Window
from aiogram_dialog.widgets.input import MessageInput
from aiogram_dialog.widgets.kbd import (
    Button, Column, CopyText, Group, Row, ScrollingGroup, Select, SwitchTo, WebApp,
)
from aiogram_dialog.widgets.style import StyleCase, EMPTY_STYLE
from aiogram_dialog.widgets.text import Format

from bot.analysis_sender import start_analysis_in_background
from bot.group_actions import leave_group
from bot.initiative_text import (
    history_html, load_history, preview_lines, run_result_text,
    status_lines as initiative_status_lines,
)
from bot.panel.states import Panel
from bot.panel.widgets import (
    DANGER, PRIMARY, STYLE_BY_ITEM, SUCCESS, OptionSelect, Tr, esc, panel_lang, short,
)
from services.settings_service import (
    KIND_BOOL, KIND_FLOAT, KIND_INT, KIND_LIST, KIND_SECRET, KIND_STR, KIND_TEXT,
    KIND_URL, MAX_PERSONA_LENGTH, SECTIONS_BY_ID, GUEST_SCOPE, THREADS_SCOPE, get_spec, is_persona_key,
    main_sections,
    plugin_sections, scope_sections, scope_specs, section_specs,
)
from bot.thread_users_text import access_label, default_hint
from services.thread_service import ALLOWED, BLOCKED, PENDING, STATUS_DEFAULT
from utils.i18n import error_text, tr


logger = logging.getLogger(__name__)

ANALYSIS_PERIODS = (1, 3, 6, 12, 24)
PERSONA_KEY = "persona"
# dialog_data key: chat id of the group whose settings are edited (None = global)
SCOPE_KEY = "scope_chat"
# Telegram limit for copy_text buttons
COPY_TEXT_LIMIT = 256
LIST_TEXT_LIMIT = 1500



# ---------------------------------------------------------------------- #
# Helpers                                                                #
# ---------------------------------------------------------------------- #

def _data(manager: DialogManager, name: str) -> Any:
    return manager.middleware_data[name]


def _t(manager: DialogManager, text: str, **params: Any) -> str:
    """Translate a source string to the language of the current user."""
    return tr(text, panel_lang(manager), **params)


def _set_flash(manager: DialogManager, text_html: str) -> None:
    """Show a one-time status line on the next render."""
    manager.dialog_data["flash"] = text_html


def _pop_flash(manager: DialogManager) -> str:
    flash = manager.dialog_data.pop("flash", None)
    return f"\n\n{flash}" if flash else ""


def _ok(text: str) -> str:
    return f"✅ {esc(text)}"


def _err(text: str) -> str:
    return f"❌ {esc(text)}"


async def _group_titles(manager: DialogManager) -> Dict[int, str]:
    groups = await _data(manager, "admin_service").get_all_groups()
    return {group.chat_id: group.title for group in groups}


def _scope(manager: DialogManager) -> Optional[int]:
    """Chat id of the group whose settings are edited, None for global settings."""
    return manager.dialog_data.get(SCOPE_KEY)


async def _scope_title(manager: DialogManager, chat_id: int) -> str:
    if chat_id == THREADS_SCOPE:
        return _t(manager, "Профиль тредов")
    if chat_id == GUEST_SCOPE:
        return _t(manager, "Профиль Guest Mode")
    group = await _data(manager, "admin_service").get_group(chat_id)
    return group.title if group else str(chat_id)


async def _scope_label(manager: DialogManager, chat_id: int) -> str:
    """Line under a setting title: which group (or profile) is edited."""
    if chat_id == THREADS_SCOPE:
        return _t(manager, "<i>Профиль тредов</i>")
    if chat_id == GUEST_SCOPE:
        return _t(manager, "<i>Профиль Guest Mode</i>")
    title = esc(await _scope_title(manager, chat_id))
    return _t(manager, "<i>Группа «{title}»</i>", title=title)


def _scope_back_text(manager: DialogManager, chat_id: Optional[int]) -> str:
    if chat_id is None:
        section = SECTIONS_BY_ID.get(manager.dialog_data.get("section", ""))
        if section and section.plugin:
            return _t(manager, "⬅️ Плагины")
        return _t(manager, "⬅️ В меню")
    if chat_id == THREADS_SCOPE:
        return _t(manager, "⬅️ Профиль тредов")
    if chat_id == GUEST_SCOPE:
        return _t(manager, "⬅️ Профиль Guest Mode")
    return _t(manager, "⬅️ Настройки группы")


async def on_dialog_start(start_data: Any, manager: DialogManager) -> None:
    """Deep links pass the screen state (group, setting) as start data."""
    if isinstance(start_data, dict):
        manager.dialog_data.update(start_data)


async def _delete_quietly(message: Message) -> None:
    try:
        await message.delete()
    except Exception as e:
        logger.debug(f"Could not delete message: {e}")


def _blockquote(text: str, limit: int = LIST_TEXT_LIMIT) -> str:
    text = text.strip()
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n…"
    return f"<blockquote expandable>{esc(text)}</blockquote>"


# ---------------------------------------------------------------------- #
# Main                                                                   #
# ---------------------------------------------------------------------- #

async def main_getter(dialog_manager: DialogManager, settings_service, admin_service, config, **_):
    lang = panel_lang(dialog_manager)
    on, off = "✅", "❌"

    def flag(key: str) -> str:
        return on if settings_service.get(key) else off

    total = await admin_service.count_messages()
    text = tr(
        "⚙️ <b>Панель управления</b>\n\n"
        "🧠 Модель: <code>{model}</code>\n"
        "📥 Сбор сообщений {collection} · 🖼️ Vision {vision}\n"
        "🌐 Web Search {web} · 👤 Guest {guest}\n"
        "💬 В базе: {total} сообщ.",
        lang,
        model=esc(settings_service.display("openai_model", lang=lang)),
        collection=flag("collection_enabled"), vision=flag("vision_enabled"),
        web=flag("web_search_enabled"), guest=flag("guest_mode_enabled"),
        total=total,
    ) + _pop_flash(dialog_manager)
    sections = [{"id": section.id, "text": tr(section.title, lang)} for section in main_sections()]
    return {
        "text": text,
        "sections": sections,
        "has_plugins": bool(plugin_sections()),
        "webapp_url": getattr(config, "webapp_url", None) or "",
    }


# ---------------------------------------------------------------------- #
# Plugins                                                                #
# ---------------------------------------------------------------------- #

async def plugins_getter(dialog_manager: DialogManager, settings_service, **_):
    lang = panel_lang(dialog_manager)
    lines, items = [], []
    for section in plugin_sections():
        title = tr(section.title, lang)
        values = []
        for spec in section_specs(section.id):
            if spec.kind == KIND_BOOL:
                mark = "✅" if settings_service.get(spec.key) else "❌"
                values.append(f"{esc(tr(spec.label, lang))} {mark}")
        suffix = f": {' · '.join(values)}" if values else ""
        lines.append(f"• <b>{esc(title)}</b>{suffix}\n  {esc(tr(section.description, lang))}")
        items.append({"id": section.id, "text": title})
    text = (
        tr("🧩 <b>Плагины</b>\n\nДополнительные функции бота. Каждый плагин включается "
           "и настраивается отдельно.", lang)
        + "\n\n" + "\n".join(lines)
        + _pop_flash(dialog_manager)
    )
    return {"text": text, "plugins": items}


async def on_plugin_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data.pop(SCOPE_KEY, None)
    manager.dialog_data["section"] = item_id
    await manager.switch_to(Panel.section)


def _single_text_key(chat_id: Optional[int], section_id: str) -> Optional[str]:
    """Key of the only setting of a section when it is a text (persona), else None."""
    specs = scope_specs(chat_id, section_id)
    if len(specs) == 1 and specs[0].kind == KIND_TEXT:
        return specs[0].key
    return None


def _is_text_key(key: str) -> bool:
    return get_spec(key).kind == KIND_TEXT


async def _open_section(manager: DialogManager, section_id: str) -> None:
    """Section list, or the text editor right away when it is the only setting."""
    manager.dialog_data["section"] = section_id
    key = _single_text_key(_scope(manager), section_id)
    if key:
        manager.dialog_data["key"] = key
        await manager.switch_to(Panel.persona)
        return
    await manager.switch_to(Panel.section)


async def on_section_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    # The main menu always edits global settings
    manager.dialog_data.pop(SCOPE_KEY, None)
    await _open_section(manager, item_id)


async def on_close(callback: CallbackQuery, button: Button, manager: DialogManager):
    await manager.done(show_mode=ShowMode.NO_UPDATE)
    if callback.message:
        await _delete_quietly(callback.message)


# ---------------------------------------------------------------------- #
# Section with settings                                                  #
# ---------------------------------------------------------------------- #

async def _threads_summary(manager: DialogManager, thread_service) -> str:
    if thread_service is None:
        return ""
    try:
        stats = await thread_service.stats()
    except Exception as e:
        logger.error(f"Failed to read thread stats: {e}", exc_info=True)
        return ""
    return "\n\n" + _t(
        manager,
        "Тем: {threads} · пользователей: {users} · сообщений: {messages}\n"
        "Сегодня: запросов {requests}, токенов {tokens}\n"
        "Список: разрешено {allowed}, ждут {pending}, заблокировано {blocked}",
        threads=stats["threads"], users=stats["users"], messages=stats["messages"],
        requests=stats["requests_today"], tokens=stats["tokens_today"],
        allowed=stats["allowed"], pending=stats["pending"], blocked=stats["blocked"],
    )


async def section_getter(dialog_manager: DialogManager, settings_service, thread_service=None, **_):
    lang = panel_lang(dialog_manager)
    section = SECTIONS_BY_ID[dialog_manager.dialog_data.get("section", "models")]
    chat_id = _scope(dialog_manager)
    specs = scope_specs(chat_id, section.id)
    lines: List[str] = []
    items: List[Dict[str, Any]] = []
    for spec in specs:
        info = settings_service.describe(spec.key, chat_id, lang=lang)
        mark = " ✎" if info["overridden"] else ""
        lines.append(f"• {esc(info['label'])}: <code>{esc(info['display'])}</code>{mark}")
        if spec.kind == KIND_BOOL:
            enabled = bool(info["value"])
            items.append({
                "id": spec.key,
                "text": f"{'✅' if enabled else '❌'} {info['label']}",
                "style": "success" if enabled else "danger",
            })
        else:
            items.append({
                "id": spec.key,
                "text": short(f"{info['label']}: {info['display']}"),
                "style": None,
            })
    section_title = tr(section.title, lang)
    is_threads = chat_id is None and section.id == "threads"
    if chat_id is None:
        title = f"<b>{esc(section_title)}</b>"
        legend = tr("✎ — задано в панели, остальное из .env", lang)
    else:
        group_title = await _scope_title(dialog_manager, chat_id)
        title = f"<b>{esc(section_title)} · {esc(group_title)}</b>"
        if chat_id == THREADS_SCOPE:
            legend = tr("✎ — своё значение тредов, остальное как в глобальных настройках", lang)
        elif chat_id == GUEST_SCOPE:
            legend = tr("✎ — своё значение Guest Mode, остальное как в глобальных настройках", lang)
        else:
            legend = tr("✎ — своё значение группы, остальное как в глобальных настройках", lang)
    text = (
        f"{title}\n{esc(tr(section.description, lang))}\n\n"
        + "\n".join(lines)
        + f"\n\n<i>{legend}</i>"
        + (await _threads_summary(dialog_manager, thread_service) if is_threads else "")
        + _pop_flash(dialog_manager)
    )
    return {
        "text": text,
        "items": items,
        "is_data": chat_id is None and section.id == "data",
        "is_threads": is_threads,
        "is_guest": chat_id is None and section.id == "guest",
        "is_initiative": section.id == "initiative"
        and "initiative_service" in dialog_manager.middleware_data,
        "back_text": _scope_back_text(dialog_manager, chat_id),
    }


async def on_threads_profile(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data[SCOPE_KEY] = THREADS_SCOPE
    await manager.switch_to(Panel.group_settings)


async def on_guest_profile(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data[SCOPE_KEY] = GUEST_SCOPE
    await manager.switch_to(Panel.group_settings)


async def on_section_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    if _scope(manager) is None:
        section = SECTIONS_BY_ID.get(manager.dialog_data.get("section", ""))
        await manager.switch_to(Panel.plugins if section and section.plugin else Panel.main)
    else:
        await manager.switch_to(Panel.group_settings)


async def on_setting_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    spec = get_spec(item_id)
    settings_service = _data(manager, "settings_service")
    if spec.kind == KIND_BOOL:
        try:
            value = await settings_service.toggle(spec.key, chat_id=_scope(manager))
        except Exception as e:
            logger.error(f"Failed to toggle {spec.key}: {e}", exc_info=True)
            await callback.answer(_t(manager, "❌ Не удалось сохранить"), show_alert=True)
            return
        await callback.answer(
            f"{_t(manager, spec.label)}: {_t(manager, 'вкл' if value else 'выкл')}"
        )
        return
    manager.dialog_data["key"] = spec.key
    await manager.switch_to(Panel.persona if spec.kind == KIND_TEXT else Panel.setting)


# ---------------------------------------------------------------------- #
# One setting                                                            #
# ---------------------------------------------------------------------- #

def _current_key(manager: DialogManager) -> str:
    return manager.dialog_data.get("key", PERSONA_KEY)


async def setting_getter(dialog_manager: DialogManager, settings_service, **_):
    lang = panel_lang(dialog_manager)
    key = _current_key(dialog_manager)
    spec = get_spec(key)
    chat_id = _scope(dialog_manager)
    info = settings_service.describe(key, chat_id, lang=lang)
    section = SECTIONS_BY_ID[spec.section]
    text = f"<b>{esc(tr(section.title, lang))} · {esc(info['label'])}</b>\n"
    if chat_id is not None:
        text += await _scope_label(dialog_manager, chat_id) + "\n"
    text += f"{esc(info['help'])}\n\n"
    text += tr("Сейчас: <code>{value}</code>", lang, value=esc(info["display"]))
    if chat_id is None:
        if info["overridden"]:
            text += "\n" + tr("В .env: <code>{value}</code>", lang, value=esc(info["default_display"]))
    elif info["overridden"]:
        text += "\n" + tr("Глобально: <code>{value}</code>", lang, value=esc(info["default_display"]))
    else:
        text += tr(" (как в глобальных)", lang)
    recommended = info.get("recommended")
    if recommended:
        text += "\n\n" + tr("⭐ Рекомендуется: <code>{value}</code>. {hint}", lang,
                            value=esc(recommended["display"]), hint=esc(recommended["hint"]))
    text += _pop_flash(dialog_manager)

    copy_value = ""
    if spec.kind in (KIND_STR, KIND_URL, KIND_LIST) and not spec.sensitive:
        raw = info["value"]
        copy_value = ", ".join(raw) if isinstance(raw, list) else str(raw or "")
        if len(copy_value) > COPY_TEXT_LIMIT:
            copy_value = ""
    options = [
        {"index": option["index"], "text": short(option["text"], 24), "current": option["current"]}
        for option in info["options"]
    ]
    return {
        "text": text,
        "options": options,
        "can_input": info["text_input"],
        "can_reset": info["overridden"],
        "reset_text": tr("↩️ Сбросить к .env", lang) if chat_id is None else tr("↩️ Как в глобальных", lang),
        "copy_value": copy_value,
    }


async def on_option_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: int):
    key = _current_key(manager)
    try:
        await _data(manager, "settings_service").set_option(key, int(item_id), chat_id=_scope(manager))
        _set_flash(manager, _ok(_t(manager, "Сохранено")))
    except ValueError as e:
        _set_flash(manager, _err(error_text(e, panel_lang(manager))))
    except Exception as e:
        logger.error(f"Failed to set {key}: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось сохранить, подробности в логах.")))


async def on_input_start(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("error", None)
    await manager.switch_to(Panel.input)


async def on_reset(callback: CallbackQuery, button: Button, manager: DialogManager):
    key = _current_key(manager)
    chat_id = _scope(manager)
    try:
        await _data(manager, "settings_service").reset(key, chat_id=chat_id)
        if chat_id is None:
            flash = _t(manager, "↩️ Возвращено значение из .env")
        elif chat_id == THREADS_SCOPE:
            flash = _t(manager, "↩️ Треды снова используют глобальное значение")
        elif chat_id == GUEST_SCOPE:
            flash = _t(manager, "↩️ Guest Mode снова использует глобальное значение")
        else:
            flash = _t(manager, "↩️ Группа снова использует глобальное значение")
        _set_flash(manager, flash)
    except Exception as e:
        logger.error(f"Failed to reset {key}: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось сбросить, подробности в логах.")))


async def on_setting_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    if _is_text_key(_current_key(manager)):
        await manager.switch_to(Panel.persona)
    else:
        await manager.switch_to(Panel.section)


def _input_hint(spec, lang: str) -> str:
    if spec.kind == KIND_INT:
        if spec.min_value is not None and spec.max_value is not None:
            return tr("целое число от {min} до {max}", lang,
                      min=f"{spec.min_value:g}", max=f"{spec.max_value:g}")
        return tr("целое число", lang)
    if spec.kind == KIND_FLOAT:
        return tr("число от {min} до {max}, например <code>0.8</code>", lang,
                  min=f"{spec.min_value:g}", max=f"{spec.max_value:g}")
    if spec.kind == KIND_STR:
        return tr("название модели, например <code>google/gemini-2.5-flash</code>", lang)
    if spec.kind == KIND_URL:
        return tr("URL, например <code>https://openrouter.ai/api/v1</code>, "
                  "или <code>-</code> для стандартного OpenAI", lang)
    if spec.kind == KIND_LIST:
        return tr("провайдеров через запятую, например <code>deepinfra, together</code>, "
                  "или <code>-</code> без ограничений", lang)
    if spec.kind == KIND_SECRET:
        return tr("новый ключ. Сообщение с ключом я сразу удалю", lang)
    if spec.kind == KIND_TEXT:
        return tr("новый текст, до {limit} символов, можно в несколько строк", lang,
                  limit=MAX_PERSONA_LENGTH)
    return tr("новое значение", lang)


async def input_getter(dialog_manager: DialogManager, settings_service, **_):
    lang = panel_lang(dialog_manager)
    key = _current_key(dialog_manager)
    spec = get_spec(key)
    chat_id = _scope(dialog_manager)
    text = f"✏️ <b>{esc(tr(spec.label, lang))}</b>\n"
    if chat_id is not None:
        text += await _scope_label(dialog_manager, chat_id) + "\n"
    text += "\n" + tr(
        "Пришли {hint}.\nСейчас: <code>{value}</code>", lang,
        hint=_input_hint(spec, lang), value=esc(settings_service.display(key, chat_id, lang=lang)),
    )
    error = dialog_manager.dialog_data.get("error")
    if error:
        text += f"\n\n{_err(error)}"
    return {"text": text}


async def on_setting_input(message: Message, widget: MessageInput, manager: DialogManager):
    key = _current_key(manager)
    raw = message.text or ""
    # The panel stays the last message in the chat, so it can be edited in place
    await _delete_quietly(message)
    manager.show_mode = ShowMode.EDIT
    try:
        await _data(manager, "settings_service").set(key, raw, chat_id=_scope(manager))
    except ValueError as e:
        manager.dialog_data["error"] = error_text(e, panel_lang(manager))
        return
    except Exception as e:
        logger.error(f"Failed to set {key}: {e}", exc_info=True)
        manager.dialog_data["error"] = _t(manager, "Не удалось сохранить, подробности в логах.")
        return
    manager.dialog_data.pop("error", None)
    _set_flash(manager, _ok(_t(manager, "Сохранено")))
    if _is_text_key(key):
        await manager.switch_to(Panel.persona, show_mode=ShowMode.EDIT)
    else:
        await manager.switch_to(Panel.setting, show_mode=ShowMode.EDIT)


async def on_input_cancel(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("error", None)
    if _is_text_key(_current_key(manager)):
        await manager.switch_to(Panel.persona)
    else:
        await manager.switch_to(Panel.setting)


# ---------------------------------------------------------------------- #
# Persona                                                                #
# ---------------------------------------------------------------------- #

def _persona_key(manager: DialogManager) -> str:
    """Text setting shown in the persona window (main persona by default)."""
    key = _current_key(manager)
    return key if _is_text_key(key) else PERSONA_KEY


def _persona_has_list(manager: DialogManager) -> bool:
    """Whether the persona window was opened from a section list (several personas)."""
    section_id = get_spec(_persona_key(manager)).section
    return _single_text_key(_scope(manager), section_id) is None


async def persona_getter(dialog_manager: DialogManager, settings_service, **_):
    lang = panel_lang(dialog_manager)
    chat_id = _scope(dialog_manager)
    key = _persona_key(dialog_manager)
    spec = get_spec(key)
    persona = settings_service.get(key, chat_id)
    custom = settings_service.is_overridden(key, chat_id)
    is_persona = is_persona_key(key)
    # What a reset brings back: the built-in text, or the global one for a scope
    default_text = str(settings_service.get_default(key, chat_id) or "")
    can_show_default = custom and bool(default_text) and default_text != persona
    show_default = can_show_default and bool(dialog_manager.dialog_data.get("show_default"))
    label = esc(tr(spec.label, lang))
    icon = "🎭" if is_persona else "📜"
    if chat_id is None:
        header = f"{icon} <b>{label}</b>"
        if is_persona:
            status = tr("своя", lang) if custom else tr("стандартная", lang)
        else:
            status = tr("свой", lang) if custom else tr("стандартный", lang)
    else:
        group_title = await _scope_title(dialog_manager, chat_id)
        header = f"{icon} <b>{label} · {esc(group_title)}</b>"
        own = (tr("своя для тредов", lang) if chat_id == THREADS_SCOPE
               else tr("своя для Guest Mode", lang) if chat_id == GUEST_SCOPE
               else tr("своя для группы", lang))
        status = own if custom else tr("как в глобальных", lang)
    if show_default:
        title = (tr("текст по умолчанию", lang) if chat_id is None
                 else tr("глобальный текст", lang))
        body = (tr("({status}, {count} симв.)", lang, status=title, count=len(default_text))
                + f"\n{esc(tr(spec.help, lang))}\n"
                f"<blockquote expandable>{esc(default_text)}</blockquote>")
    elif persona:
        body = (tr("({status}, {count} симв.)", lang, status=status, count=len(persona))
                + f"\n{esc(tr(spec.help, lang))}\n"
                f"<blockquote expandable>{esc(persona)}</blockquote>")
    else:
        # Empty value of an optional persona: another persona is used instead
        body = (f"({esc(settings_service.display(key, chat_id, lang=lang))})"
                f"\n{esc(tr(spec.help, lang))}")
    if _persona_has_list(dialog_manager):
        back_text = tr("⬅️ Назад", lang)
    else:
        back_text = _scope_back_text(dialog_manager, chat_id)
    if chat_id is not None:
        reset_text = tr("↩️ Как в глобальных", lang)
    else:
        reset_text = tr("↩️ Стандартная персона", lang) if is_persona else tr("↩️ Стандартный текст", lang)
    if show_default:
        toggle_text = tr("📄 Показать текущий", lang)
    else:
        toggle_text = (tr("📄 Текст по умолчанию", lang) if chat_id is None
                       else tr("📄 Глобальный текст", lang))
    return {
        "text": f"{header} {body}{_pop_flash(dialog_manager)}",
        "can_reset": custom,
        "reset_text": reset_text,
        "back_text": back_text,
        "can_show_default": can_show_default,
        "default_toggle_text": toggle_text,
    }


async def on_persona_toggle_default(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data["show_default"] = not manager.dialog_data.get("show_default")


async def on_persona_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("show_default", None)
    if _persona_has_list(manager):
        await manager.switch_to(Panel.section)
    elif _scope(manager) is None:
        await manager.switch_to(Panel.main)
    else:
        await manager.switch_to(Panel.group_settings)


async def on_persona_edit(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("show_default", None)
    manager.dialog_data["key"] = _persona_key(manager)
    manager.dialog_data.pop("error", None)
    await manager.switch_to(Panel.input)


async def on_persona_reset(callback: CallbackQuery, button: Button, manager: DialogManager):
    chat_id = _scope(manager)
    manager.dialog_data.pop("show_default", None)
    key = _persona_key(manager)
    try:
        await _data(manager, "settings_service").reset(key, chat_id=chat_id)
        if not is_persona_key(key):
            flash = (_t(manager, "↩️ Возвращён стандартный текст") if chat_id is None
                     else _t(manager, "↩️ Снова используется глобальный текст"))
        elif chat_id is None:
            flash = _t(manager, "↩️ Возвращена стандартная персона")
        elif chat_id == THREADS_SCOPE:
            flash = _t(manager, "↩️ Треды снова используют глобальную персону")
        elif chat_id == GUEST_SCOPE:
            flash = _t(manager, "↩️ Guest Mode снова использует глобальную персону")
        else:
            flash = _t(manager, "↩️ Группа снова использует глобальную персону")
        _set_flash(manager, flash)
    except Exception as e:
        logger.error(f"Failed to reset persona: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось сбросить, подробности в логах.")))


# ---------------------------------------------------------------------- #
# Analysis                                                               #
# ---------------------------------------------------------------------- #

async def analyze_chat_getter(dialog_manager: DialogManager, message_service, **_):
    lang = panel_lang(dialog_manager)
    chats = await message_service.get_available_chats()
    titles = await _group_titles(dialog_manager)
    items = []
    for chat in chats:
        title = titles.get(chat["chat_id"]) or f"Chat {chat['chat_id']}"
        items.append({"id": str(chat["chat_id"]), "text": short(f"{title} · {chat['message_count']}")})
    if chats:
        text = tr("📊 <b>Анализ</b>\n\nВыбери чат. Число на кнопке — сообщений в базе.", lang)
    else:
        text = tr("📊 <b>Анализ</b>\n\nВ базе пока нет сообщений.", lang)
    return {"text": text, "chats": items}


async def on_analyze_chat(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data["analyze_chat"] = item_id
    manager.dialog_data["analyze_back"] = Panel.analyze_chat.state
    await manager.switch_to(Panel.analyze_period)


async def analyze_period_getter(dialog_manager: DialogManager, settings_service, **_):
    lang = panel_lang(dialog_manager)
    chat_id = int(dialog_manager.dialog_data["analyze_chat"])
    titles = await _group_titles(dialog_manager)
    title = titles.get(chat_id) or f"Chat {chat_id}"
    default = settings_service.get("analysis_period_hours", chat_id)
    periods = [
        {"id": str(hours), "text": tr("{hours} ч", lang, hours=hours),
         "style": "primary" if hours == default else None}
        for hours in ANALYSIS_PERIODS
    ]
    text = tr(
        "📊 <b>Анализ: {title}</b>\n\n"
        "За сколько часов? Результат придёт отдельным сообщением.",
        lang, title=esc(title),
    )
    return {"text": text, "periods": periods}


async def on_analyze_period(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    start_analysis_in_background(
        bot=_data(manager, "bot"),
        target_chat_id=callback.from_user.id,
        analysis_service=_data(manager, "analysis_service"),
        config=_data(manager, "config"),
        hours=int(item_id),
        chat_id_to_analyze=int(manager.dialog_data["analyze_chat"]),
        admin_id=callback.from_user.id,
        bypass_cache=True,
    )
    await callback.answer(_t(manager, "⏳ Анализ запущен"))
    _set_flash(manager, _t(manager, "⏳ Анализ запущен, результат придёт отдельным сообщением."))
    await manager.switch_to(Panel.main)


async def on_analyze_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    back = manager.dialog_data.get("analyze_back", Panel.analyze_chat.state)
    await manager.switch_to(Panel.group if back == Panel.group.state else Panel.analyze_chat)


# ---------------------------------------------------------------------- #
# Groups                                                                 #
# ---------------------------------------------------------------------- #

async def groups_getter(dialog_manager: DialogManager, admin_service, **_):
    lang = panel_lang(dialog_manager)
    groups = await admin_service.get_all_groups()
    pending = await _pending_groups(admin_service)

    def icon(group) -> str:
        if group.chat_id in pending:
            return "⏳"
        return "✅" if group.is_enabled else "⛔"

    items = [
        {"id": str(group.chat_id), "text": short(f"{icon(group)} {group.title}")}
        for group in groups
    ]
    if groups:
        text = tr("👥 <b>Группы</b> ({count})\n\n✅ — бот работает, ⛔ — выключен.", lang,
                  count=len(groups))
        if pending:
            text += "\n" + tr("⏳ — ждёт вашего разрешения: бота добавил кто-то другой.", lang)
    else:
        text = tr("👥 <b>Группы</b>\n\nНет зарегистрированных групп.", lang)
    return {"text": text + _pop_flash(dialog_manager), "groups": items}


async def _pending_groups(admin_service) -> set:
    pending = await admin_service.pending_group_ids()
    # Test doubles return mocks
    return pending if isinstance(pending, set) else set()


async def on_group_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data["chat_id"] = int(item_id)
    await manager.switch_to(Panel.group)


async def _initiative_block(dialog_manager: DialogManager, chat_id: int, lang: str) -> str:
    """Schedule of the bot's own messages in the group card ("" without the service)."""
    service = dialog_manager.middleware_data.get("initiative_service")
    if service is None:
        return ""
    try:
        status = await service.status(chat_id)
    except Exception as e:
        logger.warning(f"Failed to read the initiative status of {chat_id}: {e}")
        return ""
    return "\n\n" + "\n".join(esc(line) for line in initiative_status_lines(status, lang))


async def group_getter(dialog_manager: DialogManager, admin_service, message_service,
                       settings_service, **_):
    lang = panel_lang(dialog_manager)
    chat_id = dialog_manager.dialog_data.get("chat_id")
    group = await admin_service.get_group(chat_id) if chat_id is not None else None
    if group is None:
        return {
            "text": tr("Группа не найдена.", lang) + _pop_flash(dialog_manager),
            "found": False, "toggle_text": "", "toggle_style": None, "can_initiate": False,
        }
    chats = await message_service.get_available_chats()
    count = next((c["message_count"] for c in chats if c["chat_id"] == chat_id), 0)
    added = group.added_at.strftime("%d.%m.%Y") if group.added_at else "—"
    is_pending = chat_id in await _pending_groups(admin_service)
    if is_pending:
        status = tr("⏳ ждёт вашего разрешения", lang)
    else:
        status = tr("✅ работает", lang) if group.is_enabled else tr("⛔ выключен", lang)
    own = len(settings_service.overridden_keys(chat_id))
    text = f"👥 <b>{esc(group.title)}</b>\n\n" + tr(
        "ID: <code>{chat_id}</code>\n"
        "Бот: {status}\n"
        "Сообщений в базе: {count}\n"
        "Добавлена: {added}\n"
        "Свои настройки: {own}",
        lang,
        chat_id=chat_id, status=status, count=count, added=added,
        own=own if own else tr("нет, всё как в глобальных", lang),
    ) + await _initiative_block(dialog_manager, chat_id, lang) + _pop_flash(dialog_manager)
    return {
        "text": text,
        "found": True,
        "can_initiate": "initiative_service" in dialog_manager.middleware_data,
        "toggle_text": tr("✅ Разрешить группу", lang) if is_pending
        else tr("⏸ Выключить бота", lang) if group.is_enabled else tr("▶️ Включить бота", lang),
        "toggle_style": "danger" if group.is_enabled else "success",
        "title": group.title,
    }


async def on_group_toggle(callback: CallbackQuery, button: Button, manager: DialogManager):
    admin_service = _data(manager, "admin_service")
    chat_id = manager.dialog_data["chat_id"]
    enabled = await admin_service.is_group_enabled(chat_id)
    await admin_service.toggle_group(chat_id, enabled=not enabled)
    await callback.answer(
        _t(manager, "Бот выключен в группе") if enabled else _t(manager, "Бот включён в группе")
    )


async def on_group_initiative(callback: CallbackQuery, button: Button, manager: DialogManager):
    """"Write now": one initiative attempt without the checks."""
    chat_id = manager.dialog_data["chat_id"]
    await callback.answer(_t(manager, "⏳ Пишу сообщение…"))
    try:
        result = await _data(manager, "initiative_service").run(chat_id, force=True)
        text = run_result_text(result.code, bool(_data(manager, "config").debug_mode),
                               panel_lang(manager))
        _set_flash(manager, esc(text))
    except Exception as e:
        logger.error(f"Initiative run failed in {chat_id}: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось, подробности в логах.")))


async def on_group_initiative_preview(callback: CallbackQuery, button: Button,
                                      manager: DialogManager):
    """Preview: what the bot would write now; nothing goes to the group."""
    chat_id = manager.dialog_data["chat_id"]
    await callback.answer(_t(manager, "⏳ Пишу сообщение…"))
    try:
        result = await _data(manager, "initiative_service").run(chat_id, preview=True)
        _set_flash(manager, "\n".join(esc(line) for line in
                                      preview_lines(result, panel_lang(manager))))
    except Exception as e:
        logger.error(f"Initiative preview failed in {chat_id}: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось, подробности в логах.")))


async def _open_initiative_log(manager: DialogManager, chat_id: Optional[int], back: str) -> None:
    manager.dialog_data["log_chat"] = chat_id
    manager.dialog_data["log_back"] = back
    await manager.switch_to(Panel.initiative_log)


async def on_group_initiative_log(callback: CallbackQuery, button: Button, manager: DialogManager):
    await _open_initiative_log(manager, manager.dialog_data["chat_id"], Panel.group.state)


async def on_section_initiative_log(callback: CallbackQuery, button: Button,
                                    manager: DialogManager):
    await _open_initiative_log(manager, _scope(manager), Panel.section.state)


async def on_initiative_log_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    back = manager.dialog_data.pop("log_back", Panel.main.state)
    manager.dialog_data.pop("log_chat", None)
    target = {Panel.group.state: Panel.group, Panel.section.state: Panel.section}
    await manager.switch_to(target.get(back, Panel.main))


async def initiative_log_getter(dialog_manager: DialogManager, admin_service, **_):
    lang = panel_lang(dialog_manager)
    chat_id = dialog_manager.dialog_data.get("log_chat")
    service = dialog_manager.middleware_data.get("initiative_service")
    if chat_id is None:
        title = tr("📜 <b>Последние инициативы</b> · все группы", lang)
    else:
        group = await admin_service.get_group(chat_id)
        name = group.title if group else str(chat_id)
        title = tr("📜 <b>Инициативы «{title}»</b>", lang, title=esc(name))
    if service is None:
        body = esc(tr("Инициатива недоступна", lang))
    else:
        body = history_html(await load_history(service, admin_service, chat_id, lang), lang)
    return {"text": f"{title}\n\n{body}" + _pop_flash(dialog_manager),
            "back_text": tr("⬅️ К группе", lang) if dialog_manager.dialog_data.get("log_back")
            == Panel.group.state else tr("⬅️ Назад", lang)}


async def on_group_analyze(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data["analyze_chat"] = str(manager.dialog_data["chat_id"])
    manager.dialog_data["analyze_back"] = Panel.group.state
    await manager.switch_to(Panel.analyze_period)


async def on_group_settings(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data[SCOPE_KEY] = manager.dialog_data["chat_id"]
    await manager.switch_to(Panel.group_settings)


async def group_settings_getter(dialog_manager: DialogManager, settings_service, **_):
    lang = panel_lang(dialog_manager)
    chat_id = _scope(dialog_manager)
    title = await _scope_title(dialog_manager, chat_id)
    keys = settings_service.overridden_keys(chat_id)
    is_threads = chat_id == THREADS_SCOPE
    is_guest = chat_id == GUEST_SCOPE
    if is_threads:
        lines = [
            tr("🎛️ <b>Профиль тредов</b>", lang),
            tr("Модели, подключение и параметры ответов в тредах. Что не задано здесь, "
               "берётся из глобальных настроек.", lang),
        ]
    elif is_guest:
        lines = [
            tr("🎛️ <b>Профиль Guest Mode</b>", lang),
            tr("Модели, подключение и параметры гостевых ответов. Что не задано здесь, "
               "берётся из глобальных настроек.", lang),
        ]
    else:
        lines = [
            tr("🎛️ <b>Настройки группы «{title}»</b>", lang, title=esc(title)),
            tr("Действуют только в этой группе. Что не задано здесь, "
               "берётся из глобальных настроек.", lang),
        ]
    if keys:
        lines.append("\n" + (tr("<b>Своё в тредах</b>", lang) if is_threads
                             else tr("<b>Своё в Guest Mode</b>", lang) if is_guest
                             else tr("<b>Своё в группе</b>", lang)))
        for key in keys:
            spec = get_spec(key)
            section = SECTIONS_BY_ID[spec.section]
            lines.append(
                f"• {esc(tr(section.title, lang))} · {esc(tr(spec.label, lang))}: "
                f"<code>{esc(settings_service.display(key, chat_id, lang=lang))}</code>"
            )
    else:
        lines.append("\n" + tr("Своих настроек нет, всё как в глобальных.", lang))
    sections = []
    for section in scope_sections(chat_id):
        own = sum(1 for key in keys if get_spec(key).section == section.id)
        sections.append({"id": section.id, "text": tr(section.title, lang) + (f" · {own}" if own else "")})
    return {
        "text": "\n".join(lines) + _pop_flash(dialog_manager),
        "sections": sections,
        "has_overrides": bool(keys),
        "back_text": tr("⬅️ Треды", lang) if is_threads
        else tr("⬅️ Guest Mode", lang) if is_guest else tr("⬅️ К группе", lang),
    }


async def on_group_section_selected(callback: CallbackQuery, widget, manager: DialogManager,
                                    item_id: str):
    await _open_section(manager, item_id)


async def on_group_settings_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    scope = manager.dialog_data.pop(SCOPE_KEY, None)
    if scope in (THREADS_SCOPE, GUEST_SCOPE):
        manager.dialog_data["section"] = "threads" if scope == THREADS_SCOPE else "guest"
        await manager.switch_to(Panel.section)
        return
    await manager.switch_to(Panel.group)


async def group_settings_reset_getter(dialog_manager: DialogManager, settings_service, **_):
    lang = panel_lang(dialog_manager)
    chat_id = _scope(dialog_manager)
    title = await _scope_title(dialog_manager, chat_id)
    count = len(settings_service.overridden_keys(chat_id))
    if chat_id == THREADS_SCOPE:
        return {
            "text": tr(
                "♻️ <b>Сбросить профиль тредов?</b>\n\n"
                "Своих значений: {count}. Треды снова будут работать по глобальным настройкам.",
                lang, count=count,
            )
        }
    if chat_id == GUEST_SCOPE:
        return {
            "text": tr(
                "♻️ <b>Сбросить профиль Guest Mode?</b>\n\n"
                "Своих значений: {count}. Гостевые ответы снова будут работать "
                "по глобальным настройкам.",
                lang, count=count,
            )
        }
    return {
        "text": tr(
            "♻️ <b>Сбросить настройки «{title}»?</b>\n\n"
            "Своих значений: {count}. Группа снова будет работать по глобальным настройкам.",
            lang, title=esc(title), count=count,
        )
    }


async def on_group_settings_reset(callback: CallbackQuery, button: Button, manager: DialogManager):
    chat_id = _scope(manager)
    try:
        removed = await _data(manager, "settings_service").reset_group(chat_id)
        _set_flash(manager, _ok(_t(manager, "Сброшено настроек: {count}", count=removed)))
    except Exception as e:
        logger.error(f"Failed to reset settings of group {chat_id}: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось сбросить, подробности в логах.")))
    await manager.switch_to(Panel.group_settings)


async def group_leave_getter(dialog_manager: DialogManager, admin_service, **_):
    lang = panel_lang(dialog_manager)
    group = await admin_service.get_group(dialog_manager.dialog_data.get("chat_id"))
    title = group.title if group else tr("группа", lang)
    return {
        "text": tr(
            "🚪 <b>Выйти из «{title}»?</b>\n\n"
            "Бот напишет прощание, покинет группу и удалит её сообщения из базы.",
            lang, title=esc(title),
        )
    }


async def on_group_leave(callback: CallbackQuery, button: Button, manager: DialogManager):
    bot: Bot = _data(manager, "bot")
    admin_service = _data(manager, "admin_service")
    chat_id = manager.dialog_data["chat_id"]
    try:
        await leave_group(bot, admin_service, chat_id)
        _set_flash(manager, _ok(_t(manager, "Бот покинул группу")))
        await manager.switch_to(Panel.groups)
    except Exception as e:
        logger.error(f"Failed to leave group {chat_id}: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось покинуть группу")))
        await manager.switch_to(Panel.group)


# ---------------------------------------------------------------------- #
# People: aliases and genders                                            #
# ---------------------------------------------------------------------- #

GENDER_ICONS = {"f": "♀", "m": "♂"}
GENDER_OPTIONS = (("f", "♀ Женский"), ("m", "♂ Мужской"), ("none", "Не задан"))


def _person_button(person: Dict[str, Any]) -> str:
    icon = GENDER_ICONS.get(person["gender"], "·")
    text = f"{icon} {person['name']}"
    if person["aliases"]:
        text += " · " + ", ".join(person["aliases"][:2])
    return short(text, 48)


async def people_getter(dialog_manager: DialogManager, people_service, **_):
    lang = panel_lang(dialog_manager)
    query = dialog_manager.dialog_data.get("people_query", "")
    everyone = await people_service.directory()
    found = people_service.search(everyone, query)
    text = tr(
        "🏷️ <b>Люди</b> ({count})\n"
        "Алиасы помогают боту понять, о ком речь, пол — правильно склонять.\n\n"
        "Выбери человека из списка или пришли @username, id, часть имени или алиаса.\n"
        "<i>♀/♂ — пол задан, после точки — алиасы.</i>",
        lang, count=len(everyone),
    )
    if query:
        text += "\n\n" + tr("🔎 «{query}»: найдено {count}", lang, query=esc(query), count=len(found))
    text += _pop_flash(dialog_manager)
    items = [{"id": str(p["user_id"]), "text": _person_button(p)} for p in found]
    return {"text": text, "people": items, "has_query": bool(query)}


async def on_person_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data["person_id"] = int(item_id)
    await manager.switch_to(Panel.person)


async def on_people_search(message: Message, widget: MessageInput, manager: DialogManager):
    query = (message.text or "").strip()
    await _delete_quietly(message)
    manager.show_mode = ShowMode.EDIT
    people_service = _data(manager, "people_service")
    # An exact @username or id opens the person right away
    if query.startswith("@") or query.lstrip("-").isdigit():
        user_id = await people_service.resolve(query)
        if user_id is not None:
            manager.dialog_data.pop("people_query", None)
            manager.dialog_data["person_id"] = user_id
            await manager.switch_to(Panel.person, show_mode=ShowMode.EDIT)
            return
    manager.dialog_data["people_query"] = query
    scroll = manager.find("people_scroll")
    if scroll is not None:
        await scroll.set_page(0)


async def on_people_search_reset(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("people_query", None)


async def person_getter(dialog_manager: DialogManager, people_service, **_):
    lang = panel_lang(dialog_manager)
    person = await people_service.get(dialog_manager.dialog_data["person_id"])
    gender = {"f": tr("женский", lang), "m": tr("мужской", lang)}.get(
        person["gender"], tr("не задан", lang)
    )
    last_seen = person["last_seen"].strftime("%d.%m.%Y") if person["last_seen"] else "—"
    aliases = ", ".join(person["aliases"]) if person["aliases"] else tr("нет", lang)
    text = f"👤 <b>{esc(person['name'])}</b>\n" + tr(
        "ID: <code>{user_id}</code> · сообщений: {count} · последнее: {last_seen}\n\n"
        "Пол: {gender}\n"
        "Алиасы: {aliases}",
        lang,
        user_id=person["user_id"], count=person["message_count"], last_seen=last_seen,
        gender=gender, aliases=esc(aliases),
    )
    if person["aliases"]:
        text += "\n\n" + tr("<i>Нажми на алиас ниже, чтобы удалить его.</i>", lang)
    text += _pop_flash(dialog_manager)
    current_gender = person["gender"] or "none"
    genders = [
        {"index": value, "text": tr(label, lang), "current": value == current_gender}
        for value, label in GENDER_OPTIONS
    ]
    alias_items = [{"id": str(i), "text": short(f"✖ {a}", 30)} for i, a in enumerate(person["aliases"])]
    return {
        "text": text,
        "genders": genders,
        "aliases": alias_items,
        "has_aliases": bool(person["aliases"]),
    }


async def on_gender_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    user_id = manager.dialog_data["person_id"]
    await _data(manager, "people_service").set_gender(user_id, None if item_id == "none" else item_id)
    _set_flash(manager, _ok(_t(manager, "Пол сохранён") if item_id != "none" else _t(manager, "Пол сброшен")))


async def on_alias_remove(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    people_service = _data(manager, "people_service")
    user_id = manager.dialog_data["person_id"]
    person = await people_service.get(user_id)
    index = int(item_id)
    if 0 <= index < len(person["aliases"]):
        alias = person["aliases"][index]
        await people_service.remove_alias(user_id, alias)
        _set_flash(manager, _t(manager, "🗑️ Удалён алиас «{alias}»", alias=esc(alias)))


async def on_aliases_clear(callback: CallbackQuery, button: Button, manager: DialogManager):
    await _data(manager, "people_service").clear_aliases(manager.dialog_data["person_id"])
    _set_flash(manager, _ok(_t(manager, "Все алиасы удалены")))


async def on_alias_input_start(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("error", None)
    await manager.switch_to(Panel.person_alias_input)


async def alias_input_getter(dialog_manager: DialogManager, people_service, **_):
    lang = panel_lang(dialog_manager)
    person = await people_service.get(dialog_manager.dialog_data["person_id"])
    text = tr(
        "➕ <b>Алиасы для {name}</b>\n\n"
        "Пришли имена или прозвища через запятую:\n<code>Алиса, Элис, Лиса</code>\n"
        "Сейчас: {aliases}",
        lang,
        name=esc(person["name"]),
        aliases=esc(", ".join(person["aliases"]) or tr("нет", lang)),
    )
    error = dialog_manager.dialog_data.get("error")
    if error:
        text += f"\n\n{_err(error)}"
    return {"text": text}


async def on_alias_input(message: Message, widget: MessageInput, manager: DialogManager):
    text = message.text or ""
    await _delete_quietly(message)
    manager.show_mode = ShowMode.EDIT
    try:
        await _data(manager, "people_service").add_aliases(manager.dialog_data["person_id"], text)
    except ValueError as e:
        manager.dialog_data["error"] = error_text(e, panel_lang(manager))
        return
    manager.dialog_data.pop("error", None)
    _set_flash(manager, _ok(_t(manager, "Алиасы сохранены")))
    await manager.switch_to(Panel.person, show_mode=ShowMode.EDIT)


# ---------------------------------------------------------------------- #
# Thread users                                                           #
# ---------------------------------------------------------------------- #

THREAD_STATUS_ICONS = {ALLOWED: "✅", BLOCKED: "⛔", PENDING: "⏳"}
# Icon of a user without an own status (access follows the mode)
THREAD_DEFAULT_ICON = "⚪"
THREAD_FILTER_KEY = "thr_filter"
THREAD_QUERY_KEY = "thr_query"
THREAD_SCROLL_ID = "thr_users_scroll"


async def _reset_thread_users_page(manager: DialogManager) -> None:
    scroll = manager.find(THREAD_SCROLL_ID)
    if scroll is not None:
        await scroll.set_page(0)


async def thread_users_getter(dialog_manager: DialogManager, thread_service, settings_service, **_):
    lang = panel_lang(dialog_manager)
    data = dialog_manager.dialog_data
    if THREAD_FILTER_KEY not in data:
        # Requests waiting for a decision are shown first when there are any
        counts = (await thread_service.list_users())["counts"]
        data[THREAD_FILTER_KEY] = PENDING if counts[PENDING] else "all"
    current = data[THREAD_FILTER_KEY]
    query = data.get(THREAD_QUERY_KEY, "")
    result = await thread_service.list_users(current, query)
    users, counts = result["users"], result["counts"]
    text = tr(
        "👤 <b>Пользователи тредов</b> ({count})\n"
        "Доступ: {mode}\n\n"
        "Пришли имя или @username, чтобы найти человека, или id, чтобы открыть его карточку.\n"
        "✅ разрешён, ⏳ ждёт решения, ⛔ заблокирован, ⚪ по умолчанию. Число — тем у пользователя.",
        lang, count=counts["all"], mode=esc(settings_service.display("threads_access", lang=lang)),
    )
    if query:
        text += "\n\n" + tr("🔎 Поиск «{query}»: найдено {count}", lang, query=esc(query), count=len(users))
    elif not users:
        text += "\n\n" + (tr("Пока никто не писал боту.", lang) if current == "all"
                          else tr("В этом фильтре никого нет.", lang))
    error = data.pop("error", None)
    if error:
        text += f"\n\n{_err(error)}"
    filters = [
        {"index": "all", "text": tr("Все · {count}", lang, count=counts["all"]), "current": current == "all"},
    ] + [
        {"index": value, "text": f"{THREAD_STATUS_ICONS[value]} {counts[value]}", "current": current == value}
        for value in (PENDING, ALLOWED, BLOCKED)
    ]
    items = [
        {"id": str(u["user_id"]),
         "text": short(f"{THREAD_STATUS_ICONS.get(u['status'], THREAD_DEFAULT_ICON)} "
                       f"{u['name']} · {u['threads']}", 48)}
        for u in users
    ]
    return {
        "text": text + _pop_flash(dialog_manager),
        "filters": filters,
        "users": items,
        "has_query": bool(query),
    }


async def on_thread_filter_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data[THREAD_FILTER_KEY] = item_id
    await _reset_thread_users_page(manager)


async def on_thread_search_clear(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop(THREAD_QUERY_KEY, None)
    await _reset_thread_users_page(manager)


async def on_thread_user_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data["thread_user"] = int(item_id)
    await manager.switch_to(Panel.thread_user)


async def on_thread_users_text(message: Message, widget: MessageInput, manager: DialogManager):
    """An id or @username opens the card, any other text searches the list."""
    raw = (message.text or "").strip()
    await _delete_quietly(message)
    manager.show_mode = ShowMode.EDIT
    if not raw:
        return
    thread_service = _data(manager, "thread_service")
    if raw.isdigit() or (raw.startswith("@") and " " not in raw):
        user_id = await thread_service.resolve_user(raw)
        if user_id is None:
            manager.dialog_data["error"] = _t(manager, "Пользователь не найден")
            return
        manager.dialog_data["thread_user"] = user_id
        await manager.switch_to(Panel.thread_user, show_mode=ShowMode.EDIT)
        return
    manager.dialog_data[THREAD_QUERY_KEY] = raw[:64]
    # Search in the whole list, not only in the chosen filter
    manager.dialog_data[THREAD_FILTER_KEY] = "all"
    await _reset_thread_users_page(manager)


async def on_thread_users_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    for key in (SCOPE_KEY, THREAD_FILTER_KEY, THREAD_QUERY_KEY):
        manager.dialog_data.pop(key, None)
    manager.dialog_data["section"] = "threads"
    await manager.switch_to(Panel.section)


async def thread_user_getter(dialog_manager: DialogManager, thread_service, **_):
    lang = panel_lang(dialog_manager)
    card = await thread_service.user_card(dialog_manager.dialog_data["thread_user"])
    text = f"👤 <b>{esc(card['name'])}</b>\n"
    if card["username"]:
        text += f"@{esc(card['username'])}\n"
    text += tr(
        "ID: <code>{user_id}</code>\n"
        "Доступ: {access}\n"
        "Тем: {threads} · сообщений: {messages}\n"
        "Сегодня: запросов {requests}, токенов {tokens}",
        lang,
        user_id=card["user_id"], access=access_label(card, thread_service.access_mode, lang),
        threads=card["threads"], messages=card["messages"],
        requests=card["requests_today"], tokens=card["tokens_today"],
    )
    if card["last_activity"]:
        text += "\n" + tr("Последняя активность: {date}", lang, date=esc(card["last_activity"]))
    text += "\n\n" + tr("<b>Статус</b>", lang) + "\n" + esc(default_hint(thread_service, lang))
    if card["status"] == PENDING:
        text += "\n" + tr("Запрос ждёт решения: «По умолчанию» отклонит его, пользователь сможет запросить снова.", lang)
    text += _pop_flash(dialog_manager)
    current = card["status"] if card["status"] in (ALLOWED, BLOCKED) else (
        STATUS_DEFAULT if card["status"] is None else None
    )
    options = (
        (ALLOWED, tr("✅ Разрешён", lang)),
        (STATUS_DEFAULT, tr("⚪ По умолчанию", lang)),
        (BLOCKED, tr("⛔ Заблокирован", lang)),
    )
    statuses = [
        {"index": value, "text": label, "current": value == current}
        for value, label in options
    ]
    return {
        "text": text,
        "statuses": statuses,
        "has_threads": card["threads"] > 0,
    }


async def on_thread_status_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    thread_service = _data(manager, "thread_service")
    user_id = manager.dialog_data["thread_user"]
    previous = await thread_service.get_user(user_id)
    await thread_service.set_user_choice(user_id, item_id)
    if item_id == ALLOWED:
        _set_flash(manager, _ok(_t(manager, "Доступ разрешён")))
        if previous is not None and previous.status == PENDING:
            from bot.routers.thread_router import notify_user_granted
            await notify_user_granted(_data(manager, "bot"), user_id)
    elif item_id == BLOCKED:
        _set_flash(manager, _ok(_t(manager, "Пользователь заблокирован")))
    else:
        _set_flash(manager, _ok(_t(manager, "Статус сброшен: доступ как у всех по умолчанию")))


async def thread_user_clear_getter(dialog_manager: DialogManager, thread_service, **_):
    card = await thread_service.user_card(dialog_manager.dialog_data["thread_user"])
    return {
        "text": _t(
            dialog_manager,
            "🗑️ <b>Забыть треды {name}?</b>\n\n"
            "Бот удалит из базы историю всех тем пользователя ({count}). "
            "Сами темы в Telegram останутся, но бот начнёт их с чистого листа.",
            name=esc(card["name"]), count=card["threads"],
        )
    }


async def on_thread_user_clear(callback: CallbackQuery, button: Button, manager: DialogManager):
    removed = await _data(manager, "thread_service").forget_user_threads(manager.dialog_data["thread_user"])
    _set_flash(manager, _ok(_t(manager, "Забыто тем: {count}", count=removed)))
    await manager.switch_to(Panel.thread_user)


# ---------------------------------------------------------------------- #
# Statistics and maintenance                                             #
# ---------------------------------------------------------------------- #

async def stats_getter(dialog_manager: DialogManager, admin_service, message_service, **_):
    lang = panel_lang(dialog_manager)
    stats = await admin_service.get_stats()
    chats = await message_service.get_available_chats()
    titles = await _group_titles(dialog_manager)
    lines = [
        tr("📈 <b>Статистика</b>\n", lang),
        tr("• Сообщений: <b>{count}</b>", lang, count=stats["total_messages"]),
    ]
    if stats.get("oldest_message"):
        lines.append(tr("• Самое старое: {value}", lang, value=esc(stats["oldest_message"])))
    if stats.get("newest_message"):
        lines.append(tr("• Самое новое: {value}", lang, value=esc(stats["newest_message"])))
    lines.append(tr("• Записей в кеше анализа: {count}", lang, count=esc(stats["cache_entries"])))
    if chats:
        lines.append("\n" + tr("<b>По чатам</b>", lang))
        for chat in chats:
            title = titles.get(chat["chat_id"]) or f"Chat {chat['chat_id']}"
            lines.append(f"• {esc(title)}: {chat['message_count']}")
    return {"text": "\n".join(lines) + _pop_flash(dialog_manager)}


async def on_clear_sticker_cache(callback: CallbackQuery, button: Button, manager: DialogManager):
    from bot.routers.ask_router import clear_media_description_cache

    count = clear_media_description_cache()
    _set_flash(manager, _t(manager, "🧹 Кеш описаний стикеров и GIF очищен (записей: {count})", count=count))


async def on_clear_db(callback: CallbackQuery, button: Button, manager: DialogManager):
    try:
        await _data(manager, "admin_service").clear_database()
        logger.info("Database cleared from panel", extra={"admin_id": callback.from_user.id})
        _set_flash(manager, _ok(_t(manager, "База данных очищена")))
    except Exception as e:
        logger.error(f"Failed to clear database: {e}", exc_info=True)
        _set_flash(manager, _err(_t(manager, "Не удалось очистить базу")))
    await manager.switch_to(Panel.stats)


async def on_refresh(callback: CallbackQuery, button: Button, manager: DialogManager):
    await callback.answer(_t(manager, "Обновлено"))


# ---------------------------------------------------------------------- #
# Dialog                                                                 #
# ---------------------------------------------------------------------- #

TEXT = Format("{text}")
BACK_TO_MAIN = SwitchTo(Tr("⬅️ В меню"), id="to_main", state=Panel.main)


def _window(*widgets, state, getter) -> Window:
    return Window(
        TEXT, *widgets,
        state=state, getter=getter,
        parse_mode=ParseMode.HTML, disable_web_page_preview=True,
    )


def create_panel_dialog() -> Dialog:
    """Build the admin panel dialog."""
    # Imported here: the broadcast windows reuse the helpers of this module
    from bot.panel.broadcast_windows import broadcast_windows

    return Dialog(
        _window(
            Group(
                Select(
                    Format("{item[text]}"), id="sec", item_id_getter=lambda x: x["id"],
                    items="sections", on_click=on_section_selected,
                ),
                width=2,
            ),
            Row(
                SwitchTo(Tr("📊 Анализ"), id="to_an", state=Panel.analyze_chat),
                SwitchTo(Tr("📈 Статистика"), id="to_stats", state=Panel.stats),
            ),
            Row(
                SwitchTo(Tr("👥 Группы"), id="to_groups", state=Panel.groups),
                SwitchTo(Tr("🏷️ Люди"), id="to_people", state=Panel.people),
            ),
            SwitchTo(Tr("📢 Рассылка"), id="to_broadcast", state=Panel.broadcast),
            SwitchTo(Tr("🧩 Плагины"), id="to_plugins", state=Panel.plugins, when=F["has_plugins"]),
            WebApp(Tr("🖥 Mini App"), url=Format("{webapp_url}"), id="webapp", when=F["webapp_url"]),
            Button(Tr("✖️ Закрыть"), id="close", on_click=on_close),
            state=Panel.main, getter=main_getter,
        ),
        _window(
            Column(
                Select(
                    Format("{item[text]}"), id="plg", item_id_getter=lambda x: x["id"],
                    items="plugins", on_click=on_plugin_selected,
                ),
            ),
            BACK_TO_MAIN,
            state=Panel.plugins, getter=plugins_getter,
        ),
        _window(
            Column(
                Select(
                    Format("{item[text]}"), id="set", item_id_getter=lambda x: x["id"],
                    items="items", on_click=on_setting_selected, style=STYLE_BY_ITEM,
                ),
            ),
            SwitchTo(Tr("📈 Статистика и очистка"), id="data_stats", state=Panel.stats, when=F["is_data"]),
            Button(Tr("🎛️ Профиль тредов"), id="thr_profile", on_click=on_threads_profile,
                   when=F["is_threads"], style=PRIMARY),
            SwitchTo(Tr("👤 Пользователи тредов"), id="thr_users", state=Panel.thread_users,
                     when=F["is_threads"]),
            Button(Tr("🎛️ Профиль Guest Mode"), id="guest_profile", on_click=on_guest_profile,
                   when=F["is_guest"], style=PRIMARY),
            Button(Tr("📜 Последние инициативы"), id="init_log", on_click=on_section_initiative_log,
                   when=F["is_initiative"]),
            Button(Format("{back_text}"), id="sec_back", on_click=on_section_back),
            state=Panel.section, getter=section_getter,
        ),
        _window(
            Button(Tr("🔄 Обновить"), id="init_log_refresh"),
            Button(Format("{back_text}"), id="init_log_back", on_click=on_initiative_log_back),
            state=Panel.initiative_log, getter=initiative_log_getter,
        ),
        _window(
            Group(
                OptionSelect(
                    Format("{item[text]}"), id="opt", item_id_getter=lambda x: x["index"],
                    items="options", type_factory=int, on_click=on_option_selected,
                ),
                width=3,
            ),
            Button(Tr("✏️ Ввести значение"), id="input", on_click=on_input_start, when=F["can_input"]),
            CopyText(Tr("📋 Скопировать"), copy_text=Format("{copy_value}"), when=F["copy_value"]),
            Button(Format("{reset_text}"), id="reset", on_click=on_reset, when=F["can_reset"]),
            Button(Tr("⬅️ Назад"), id="set_back", on_click=on_setting_back),
            state=Panel.setting, getter=setting_getter,
        ),
        _window(
            MessageInput(on_setting_input, content_types=[ContentType.TEXT]),
            Button(Tr("⬅️ Отмена"), id="input_cancel", on_click=on_input_cancel),
            state=Panel.input, getter=input_getter,
        ),
        _window(
            Button(Tr("✏️ Изменить"), id="persona_edit", on_click=on_persona_edit, style=PRIMARY),
            Button(Format("{default_toggle_text}"), id="persona_default",
                   on_click=on_persona_toggle_default, when=F["can_show_default"]),
            Button(Format("{reset_text}"), id="persona_reset", on_click=on_persona_reset,
                   when=F["can_reset"]),
            Button(Format("{back_text}"), id="persona_back", on_click=on_persona_back),
            state=Panel.persona, getter=persona_getter,
        ),
        _window(
            Column(
                Select(
                    Format("{item[text]}"), id="an_chat", item_id_getter=lambda x: x["id"],
                    items="chats", on_click=on_analyze_chat,
                ),
            ),
            BACK_TO_MAIN,
            state=Panel.analyze_chat, getter=analyze_chat_getter,
        ),
        _window(
            Group(
                Select(
                    Format("{item[text]}"), id="an_period", item_id_getter=lambda x: x["id"],
                    items="periods", on_click=on_analyze_period, style=STYLE_BY_ITEM,
                ),
                width=5,
            ),
            Button(Tr("⬅️ Назад"), id="an_back", on_click=on_analyze_back),
            state=Panel.analyze_period, getter=analyze_period_getter,
        ),
        _window(
            Column(
                Select(
                    Format("{item[text]}"), id="grp", item_id_getter=lambda x: x["id"],
                    items="groups", on_click=on_group_selected,
                ),
            ),
            BACK_TO_MAIN,
            state=Panel.groups, getter=groups_getter,
        ),
        _window(
            Button(
                Format("{toggle_text}"), id="grp_toggle", on_click=on_group_toggle, when=F["found"],
                style=StyleCase(
                    {"success": SUCCESS, "danger": DANGER, ...: EMPTY_STYLE},
                    selector=F["toggle_style"],
                ),
            ),
            Button(Tr("📊 Анализ группы"), id="grp_an", on_click=on_group_analyze, when=F["found"]),
            Row(
                Button(Tr("💭 Написать сейчас"), id="grp_init", on_click=on_group_initiative),
                Button(Tr("👁 Предпросмотр"), id="grp_init_prev",
                       on_click=on_group_initiative_preview),
                when=F["found"] & F["can_initiate"],
            ),
            Button(Tr("📜 Инициативы"), id="grp_init_log", on_click=on_group_initiative_log,
                   when=F["found"] & F["can_initiate"]),
            Button(Tr("🎛️ Настройки группы"), id="grp_settings", on_click=on_group_settings,
                   when=F["found"], style=PRIMARY),
            SwitchTo(Tr("🚪 Покинуть группу"), id="grp_leave", state=Panel.group_leave,
                     when=F["found"], style=DANGER),
            SwitchTo(Tr("⬅️ Группы"), id="to_groups_back", state=Panel.groups),
            state=Panel.group, getter=group_getter,
        ),
        _window(
            Button(Tr("🚪 Да, выйти"), id="grp_leave_yes", on_click=on_group_leave, style=DANGER),
            SwitchTo(Tr("Отмена"), id="grp_leave_no", state=Panel.group),
            state=Panel.group_leave, getter=group_leave_getter,
        ),
        _window(
            Group(
                Select(
                    Format("{item[text]}"), id="gsec", item_id_getter=lambda x: x["id"],
                    items="sections", on_click=on_group_section_selected,
                ),
                width=2,
            ),
            SwitchTo(Tr("♻️ Сбросить все"), id="gset_reset", state=Panel.group_settings_reset,
                     when=F["has_overrides"], style=DANGER),
            Button(Format("{back_text}"), id="gset_back", on_click=on_group_settings_back),
            state=Panel.group_settings, getter=group_settings_getter,
        ),
        _window(
            Button(Tr("♻️ Да, сбросить"), id="gset_reset_yes", on_click=on_group_settings_reset,
                   style=DANGER),
            SwitchTo(Tr("Отмена"), id="gset_reset_no", state=Panel.group_settings),
            state=Panel.group_settings_reset, getter=group_settings_reset_getter,
        ),
        _window(
            MessageInput(on_people_search, content_types=[ContentType.TEXT]),
            ScrollingGroup(
                Select(
                    Format("{item[text]}"), id="person", item_id_getter=lambda x: x["id"],
                    items="people", on_click=on_person_selected,
                ),
                id="people_scroll", width=1, height=8, hide_on_single_page=True,
            ),
            Button(Tr("✖️ Сбросить поиск"), id="people_reset", on_click=on_people_search_reset,
                   when=F["has_query"]),
            BACK_TO_MAIN,
            state=Panel.people, getter=people_getter,
        ),
        _window(
            Group(
                OptionSelect(
                    Format("{item[text]}"), id="gender", item_id_getter=lambda x: x["index"],
                    items="genders", on_click=on_gender_selected,
                ),
                width=3,
            ),
            Button(Tr("➕ Добавить алиасы"), id="alias_add", on_click=on_alias_input_start, style=PRIMARY),
            Group(
                Select(
                    Format("{item[text]}"), id="alias_del", item_id_getter=lambda x: x["id"],
                    items="aliases", on_click=on_alias_remove,
                ),
                width=2,
            ),
            Button(Tr("🧹 Удалить все алиасы"), id="alias_clear", on_click=on_aliases_clear,
                   when=F["has_aliases"], style=DANGER),
            SwitchTo(Tr("⬅️ К списку"), id="to_people", state=Panel.people),
            state=Panel.person, getter=person_getter,
        ),
        _window(
            MessageInput(on_alias_input, content_types=[ContentType.TEXT]),
            SwitchTo(Tr("⬅️ Отмена"), id="alias_cancel", state=Panel.person),
            state=Panel.person_alias_input, getter=alias_input_getter,
        ),
        _window(
            Button(Tr("🔄 Обновить"), id="stats_refresh", on_click=on_refresh),
            Button(Tr("🧹 Кеш стикеров и GIF"), id="sticker_cache", on_click=on_clear_sticker_cache),
            SwitchTo(Tr("🗑️ Очистить базу"), id="to_clear_db", state=Panel.clear_db, style=DANGER),
            BACK_TO_MAIN,
            state=Panel.stats, getter=stats_getter,
        ),
        _window(
            Button(Tr("🗑️ Да, удалить всё"), id="clear_db_yes", on_click=on_clear_db, style=DANGER),
            SwitchTo(Tr("Отмена"), id="clear_db_no", state=Panel.stats),
            state=Panel.clear_db, getter=_clear_db_getter,
        ),
        _window(
            MessageInput(on_thread_users_text, content_types=[ContentType.TEXT]),
            Group(
                OptionSelect(
                    Format("{item[text]}"), id="thr_filter", item_id_getter=lambda x: x["index"],
                    items="filters", on_click=on_thread_filter_selected,
                ),
                width=4,
            ),
            Button(Tr("✖️ Сбросить поиск"), id="thr_search_clear", on_click=on_thread_search_clear,
                   when=F["has_query"]),
            ScrollingGroup(
                Select(
                    Format("{item[text]}"), id="thr_user", item_id_getter=lambda x: x["id"],
                    items="users", on_click=on_thread_user_selected,
                ),
                id=THREAD_SCROLL_ID, width=1, height=8, hide_on_single_page=True,
            ),
            Button(Tr("⬅️ Треды"), id="thr_users_back", on_click=on_thread_users_back),
            state=Panel.thread_users, getter=thread_users_getter,
        ),
        _window(
            Group(
                OptionSelect(
                    Format("{item[text]}"), id="thr_status", item_id_getter=lambda x: x["index"],
                    items="statuses", on_click=on_thread_status_selected,
                ),
                width=1,
            ),
            SwitchTo(Tr("🗑️ Забыть треды"), id="thr_user_clear", state=Panel.thread_user_clear,
                     when=F["has_threads"], style=DANGER),
            SwitchTo(Tr("⬅️ К списку"), id="thr_user_back", state=Panel.thread_users),
            state=Panel.thread_user, getter=thread_user_getter,
        ),
        _window(
            Button(Tr("🗑️ Да, забыть"), id="thr_user_clear_yes", on_click=on_thread_user_clear,
                   style=DANGER),
            SwitchTo(Tr("Отмена"), id="thr_user_clear_no", state=Panel.thread_user),
            state=Panel.thread_user_clear, getter=thread_user_clear_getter,
        ),
        *broadcast_windows(),
        on_start=on_dialog_start,
    )


async def _clear_db_getter(dialog_manager: DialogManager, **_):
    return {
        "text": _t(
            dialog_manager,
            "🗑️ <b>Очистить базу?</b>\n\n"
            "Будут удалены все сохранённые сообщения и кеш анализа. "
            "Настройки, группы, алиасы и полы останутся. Действие необратимо.",
        )
    }
