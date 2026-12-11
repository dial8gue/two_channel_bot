"""
Windows of the admin panel.

Setting screens are generated from the registry in services/settings_service.py:
a new SettingSpec shows up in its section without changes here.
"""
import logging
from typing import Any, Dict, List

from aiogram import Bot, F
from aiogram.enums import ContentType, ParseMode
from aiogram.types import CallbackQuery, Message
from aiogram_dialog import Dialog, DialogManager, ShowMode, Window
from aiogram_dialog.widgets.input import MessageInput
from aiogram_dialog.widgets.kbd import (
    Button, Column, CopyText, Group, Row, ScrollingGroup, Select, SwitchTo, WebApp,
)
from aiogram_dialog.widgets.style import StyleCase, EMPTY_STYLE
from aiogram_dialog.widgets.text import Const, Format

from bot.analysis_sender import start_analysis_in_background
from bot.group_actions import leave_group
from bot.panel.states import Panel
from bot.panel.widgets import (
    DANGER, PRIMARY, STYLE_BY_ITEM, SUCCESS, OptionSelect, esc, short,
)
from services.settings_service import (
    KIND_BOOL, KIND_FLOAT, KIND_INT, KIND_LIST, KIND_SECRET, KIND_STR, KIND_TEXT,
    KIND_URL, MAX_PERSONA_LENGTH, SECTIONS, SECTIONS_BY_ID, get_spec, section_specs,
)


logger = logging.getLogger(__name__)

ANALYSIS_PERIODS = (1, 3, 6, 12, 24)
PERSONA_KEY = "persona"
# Telegram limit for copy_text buttons
COPY_TEXT_LIMIT = 256
LIST_TEXT_LIMIT = 1500



# ---------------------------------------------------------------------- #
# Helpers                                                                #
# ---------------------------------------------------------------------- #

def _data(manager: DialogManager, name: str) -> Any:
    return manager.middleware_data[name]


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
    on, off = "✅", "❌"

    def flag(key: str) -> str:
        return on if settings_service.get(key) else off

    total = await admin_service.count_messages()
    text = (
        "⚙️ <b>Панель управления</b>\n\n"
        f"🧠 Модель: <code>{esc(settings_service.display('openai_model'))}</code>\n"
        f"📥 Сбор сообщений {flag('collection_enabled')} · "
        f"🖼 Vision {flag('vision_enabled')}\n"
        f"🌐 Web Search {flag('web_search_enabled')} · "
        f"👤 Guest {flag('guest_mode_enabled')}\n"
        f"💬 В базе: {total} сообщ."
        f"{_pop_flash(dialog_manager)}"
    )
    sections = [{"id": section.id, "text": section.title} for section in SECTIONS]
    return {
        "text": text,
        "sections": sections,
        "webapp_url": getattr(config, "webapp_url", None) or "",
    }


async def on_section_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    if item_id == PERSONA_KEY:
        await manager.switch_to(Panel.persona)
        return
    manager.dialog_data["section"] = item_id
    await manager.switch_to(Panel.section)


async def on_close(callback: CallbackQuery, button: Button, manager: DialogManager):
    await manager.done(show_mode=ShowMode.NO_UPDATE)
    if callback.message:
        await _delete_quietly(callback.message)


# ---------------------------------------------------------------------- #
# Section with settings                                                  #
# ---------------------------------------------------------------------- #

async def section_getter(dialog_manager: DialogManager, settings_service, **_):
    section = SECTIONS_BY_ID[dialog_manager.dialog_data.get("section", "models")]
    lines: List[str] = []
    items: List[Dict[str, Any]] = []
    for spec in section_specs(section.id):
        info = settings_service.describe(spec.key)
        mark = " ✎" if info["overridden"] else ""
        lines.append(f"• {esc(spec.label)}: <code>{esc(info['display'])}</code>{mark}")
        if spec.kind == KIND_BOOL:
            enabled = bool(info["value"])
            items.append({
                "id": spec.key,
                "text": f"{'✅' if enabled else '❌'} {spec.label}",
                "style": "success" if enabled else "danger",
            })
        else:
            items.append({
                "id": spec.key,
                "text": short(f"{spec.label}: {info['display']}"),
                "style": None,
            })
    text = (
        f"<b>{esc(section.title)}</b>\n{esc(section.description)}\n\n"
        + "\n".join(lines)
        + "\n\n<i>✎ — задано в панели, остальное из .env</i>"
        + _pop_flash(dialog_manager)
    )
    return {"text": text, "items": items, "is_data": section.id == "data"}


async def on_setting_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    spec = get_spec(item_id)
    settings_service = _data(manager, "settings_service")
    if spec.kind == KIND_BOOL:
        try:
            value = await settings_service.toggle(spec.key)
        except Exception as e:
            logger.error(f"Failed to toggle {spec.key}: {e}", exc_info=True)
            await callback.answer("❌ Не удалось сохранить", show_alert=True)
            return
        await callback.answer(f"{spec.label}: {'вкл' if value else 'выкл'}")
        return
    manager.dialog_data["key"] = spec.key
    await manager.switch_to(Panel.setting)


# ---------------------------------------------------------------------- #
# One setting                                                            #
# ---------------------------------------------------------------------- #

def _current_key(manager: DialogManager) -> str:
    return manager.dialog_data.get("key", PERSONA_KEY)


async def setting_getter(dialog_manager: DialogManager, settings_service, **_):
    key = _current_key(dialog_manager)
    spec = get_spec(key)
    info = settings_service.describe(key)
    section = SECTIONS_BY_ID[spec.section]
    text = (
        f"<b>{esc(section.title)} · {esc(spec.label)}</b>\n"
        f"{esc(spec.help)}\n\n"
        f"Сейчас: <code>{esc(info['display'])}</code>"
    )
    if info["overridden"]:
        text += f"\nВ .env: <code>{esc(info['default_display'])}</code>"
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
        "copy_value": copy_value,
    }


async def on_option_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: int):
    key = _current_key(manager)
    try:
        await _data(manager, "settings_service").set_option(key, int(item_id))
        _set_flash(manager, _ok("Сохранено"))
    except ValueError as e:
        _set_flash(manager, _err(str(e)))
    except Exception as e:
        logger.error(f"Failed to set {key}: {e}", exc_info=True)
        _set_flash(manager, _err("Не удалось сохранить, подробности в логах."))


async def on_input_start(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("error", None)
    await manager.switch_to(Panel.input)


async def on_reset(callback: CallbackQuery, button: Button, manager: DialogManager):
    key = _current_key(manager)
    try:
        await _data(manager, "settings_service").reset(key)
        _set_flash(manager, "↩️ Возвращено значение из .env")
    except Exception as e:
        logger.error(f"Failed to reset {key}: {e}", exc_info=True)
        _set_flash(manager, _err("Не удалось сбросить, подробности в логах."))


async def on_setting_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    if _current_key(manager) == PERSONA_KEY:
        await manager.switch_to(Panel.persona)
    else:
        await manager.switch_to(Panel.section)


def _input_hint(spec) -> str:
    if spec.kind == KIND_INT:
        limits = ""
        if spec.min_value is not None and spec.max_value is not None:
            limits = f" от {spec.min_value:g} до {spec.max_value:g}"
        return f"целое число{limits}"
    if spec.kind == KIND_FLOAT:
        return f"число от {spec.min_value:g} до {spec.max_value:g}, например <code>0.8</code>"
    if spec.kind == KIND_STR:
        return "название модели, например <code>google/gemini-2.5-flash</code>"
    if spec.kind == KIND_URL:
        return "URL, например <code>https://openrouter.ai/api/v1</code>, или <code>-</code> для стандартного OpenAI"
    if spec.kind == KIND_LIST:
        return "провайдеров через запятую, например <code>deepinfra, together</code>, или <code>-</code> без ограничений"
    if spec.kind == KIND_SECRET:
        return "новый ключ. Сообщение с ключом я сразу удалю"
    if spec.kind == KIND_TEXT:
        return f"новый текст, до {MAX_PERSONA_LENGTH} символов, можно в несколько строк"
    return "новое значение"


async def input_getter(dialog_manager: DialogManager, settings_service, **_):
    key = _current_key(dialog_manager)
    spec = get_spec(key)
    text = (
        f"✏️ <b>{esc(spec.label)}</b>\n\n"
        f"Пришли {_input_hint(spec)}.\n"
        f"Сейчас: <code>{esc(settings_service.display(key))}</code>"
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
        await _data(manager, "settings_service").set(key, raw)
    except ValueError as e:
        manager.dialog_data["error"] = str(e)
        return
    except Exception as e:
        logger.error(f"Failed to set {key}: {e}", exc_info=True)
        manager.dialog_data["error"] = "Не удалось сохранить, подробности в логах."
        return
    manager.dialog_data.pop("error", None)
    _set_flash(manager, _ok("Сохранено"))
    if key == PERSONA_KEY:
        await manager.switch_to(Panel.persona, show_mode=ShowMode.EDIT)
    else:
        await manager.switch_to(Panel.setting, show_mode=ShowMode.EDIT)


async def on_input_cancel(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("error", None)
    if _current_key(manager) == PERSONA_KEY:
        await manager.switch_to(Panel.persona)
    else:
        await manager.switch_to(Panel.setting)


# ---------------------------------------------------------------------- #
# Persona                                                                #
# ---------------------------------------------------------------------- #

async def persona_getter(dialog_manager: DialogManager, settings_service, **_):
    persona = settings_service.get(PERSONA_KEY)
    custom = settings_service.is_overridden(PERSONA_KEY)
    status = "своя" if custom else "стандартная"
    text = (
        f"🎭 <b>Персона</b> ({status}, {len(persona)} симв.)\n"
        f"{esc(get_spec(PERSONA_KEY).help)}\n"
        f"<blockquote expandable>{esc(persona)}</blockquote>"
        f"{_pop_flash(dialog_manager)}"
    )
    return {"text": text, "can_reset": custom}


async def on_persona_edit(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data["key"] = PERSONA_KEY
    manager.dialog_data.pop("error", None)
    await manager.switch_to(Panel.input)


async def on_persona_reset(callback: CallbackQuery, button: Button, manager: DialogManager):
    try:
        await _data(manager, "settings_service").reset(PERSONA_KEY)
        _set_flash(manager, "↩️ Возвращена стандартная персона")
    except Exception as e:
        logger.error(f"Failed to reset persona: {e}", exc_info=True)
        _set_flash(manager, _err("Не удалось сбросить, подробности в логах."))


# ---------------------------------------------------------------------- #
# Analysis                                                               #
# ---------------------------------------------------------------------- #

async def analyze_chat_getter(dialog_manager: DialogManager, message_service, **_):
    chats = await message_service.get_available_chats()
    titles = await _group_titles(dialog_manager)
    items = []
    for chat in chats:
        title = titles.get(chat["chat_id"]) or f"Chat {chat['chat_id']}"
        items.append({"id": str(chat["chat_id"]), "text": short(f"{title} · {chat['message_count']}")})
    if chats:
        total = sum(chat["message_count"] for chat in chats)
        items.append({"id": "all", "text": f"📊 Все чаты · {total}"})
        text = "📊 <b>Анализ</b>\n\nВыбери чат. Число на кнопке — сообщений в базе."
    else:
        text = "📊 <b>Анализ</b>\n\nВ базе пока нет сообщений."
    return {"text": text, "chats": items}


async def on_analyze_chat(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data["analyze_chat"] = item_id
    manager.dialog_data["analyze_back"] = Panel.analyze_chat.state
    await manager.switch_to(Panel.analyze_period)


async def analyze_period_getter(dialog_manager: DialogManager, config, **_):
    chat_ref = dialog_manager.dialog_data.get("analyze_chat", "all")
    if chat_ref == "all":
        title = "все чаты"
    else:
        titles = await _group_titles(dialog_manager)
        title = titles.get(int(chat_ref)) or f"Chat {chat_ref}"
    default = config.analysis_period_hours
    periods = [
        {"id": str(hours), "text": f"{hours} ч", "style": "primary" if hours == default else None}
        for hours in ANALYSIS_PERIODS
    ]
    text = (
        f"📊 <b>Анализ: {esc(title)}</b>\n\n"
        "За сколько часов? Результат придёт отдельным сообщением."
    )
    return {"text": text, "periods": periods}


async def on_analyze_period(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    chat_ref = manager.dialog_data.get("analyze_chat", "all")
    start_analysis_in_background(
        bot=_data(manager, "bot"),
        target_chat_id=callback.from_user.id,
        analysis_service=_data(manager, "analysis_service"),
        config=_data(manager, "config"),
        hours=int(item_id),
        chat_id_to_analyze=None if chat_ref == "all" else int(chat_ref),
        admin_id=callback.from_user.id,
        bypass_cache=True,
    )
    await callback.answer("⏳ Анализ запущен")
    _set_flash(manager, "⏳ Анализ запущен, результат придёт отдельным сообщением.")
    await manager.switch_to(Panel.main)


async def on_analyze_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    back = manager.dialog_data.get("analyze_back", Panel.analyze_chat.state)
    await manager.switch_to(Panel.group if back == Panel.group.state else Panel.analyze_chat)


# ---------------------------------------------------------------------- #
# Groups                                                                 #
# ---------------------------------------------------------------------- #

async def groups_getter(dialog_manager: DialogManager, admin_service, **_):
    groups = await admin_service.get_all_groups()
    items = [
        {"id": str(group.chat_id), "text": short(f"{'✅' if group.is_enabled else '⛔'} {group.title}")}
        for group in groups
    ]
    if groups:
        text = f"👥 <b>Группы</b> ({len(groups)})\n\n✅ — бот работает, ⛔ — выключен."
    else:
        text = "👥 <b>Группы</b>\n\nНет зарегистрированных групп."
    return {"text": text + _pop_flash(dialog_manager), "groups": items}


async def on_group_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data["chat_id"] = int(item_id)
    await manager.switch_to(Panel.group)


async def group_getter(dialog_manager: DialogManager, admin_service, message_service, **_):
    chat_id = dialog_manager.dialog_data.get("chat_id")
    group = await admin_service.get_group(chat_id) if chat_id is not None else None
    if group is None:
        return {
            "text": "Группа не найдена." + _pop_flash(dialog_manager),
            "found": False, "toggle_text": "", "toggle_style": None,
        }
    chats = await message_service.get_available_chats()
    count = next((c["message_count"] for c in chats if c["chat_id"] == chat_id), 0)
    added = group.added_at.strftime("%d.%m.%Y") if group.added_at else "—"
    status = "✅ работает" if group.is_enabled else "⛔ выключен"
    text = (
        f"👥 <b>{esc(group.title)}</b>\n\n"
        f"ID: <code>{chat_id}</code>\n"
        f"Бот: {status}\n"
        f"Сообщений в базе: {count}\n"
        f"Добавлена: {added}"
        f"{_pop_flash(dialog_manager)}"
    )
    return {
        "text": text,
        "found": True,
        "toggle_text": "⏸ Выключить бота" if group.is_enabled else "▶️ Включить бота",
        "toggle_style": "danger" if group.is_enabled else "success",
        "title": group.title,
    }


async def on_group_toggle(callback: CallbackQuery, button: Button, manager: DialogManager):
    admin_service = _data(manager, "admin_service")
    chat_id = manager.dialog_data["chat_id"]
    enabled = await admin_service.is_group_enabled(chat_id)
    await admin_service.toggle_group(chat_id, enabled=not enabled)
    await callback.answer("Бот выключен в группе" if enabled else "Бот включён в группе")


async def on_group_analyze(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data["analyze_chat"] = str(manager.dialog_data["chat_id"])
    manager.dialog_data["analyze_back"] = Panel.group.state
    await manager.switch_to(Panel.analyze_period)


async def group_leave_getter(dialog_manager: DialogManager, admin_service, **_):
    group = await admin_service.get_group(dialog_manager.dialog_data.get("chat_id"))
    title = group.title if group else "группа"
    return {
        "text": (
            f"🚪 <b>Выйти из «{esc(title)}»?</b>\n\n"
            "Бот напишет прощание, покинет группу и удалит её сообщения из базы."
        )
    }


async def on_group_leave(callback: CallbackQuery, button: Button, manager: DialogManager):
    bot: Bot = _data(manager, "bot")
    admin_service = _data(manager, "admin_service")
    chat_id = manager.dialog_data["chat_id"]
    try:
        await leave_group(bot, admin_service, chat_id)
        _set_flash(manager, _ok("Бот покинул группу"))
        await manager.switch_to(Panel.groups)
    except Exception as e:
        logger.error(f"Failed to leave group {chat_id}: {e}", exc_info=True)
        _set_flash(manager, _err("Не удалось покинуть группу"))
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
    query = dialog_manager.dialog_data.get("people_query", "")
    everyone = await people_service.directory()
    found = people_service.search(everyone, query)
    text = (
        f"🏷 <b>Люди</b> ({len(everyone)})\n"
        "Алиасы помогают боту понять, о ком речь, пол — правильно склонять.\n\n"
        "Выбери человека из списка или пришли @username, id, часть имени или алиаса.\n"
        "<i>♀/♂ — пол задан, после точки — алиасы.</i>"
    )
    if query:
        text += f"\n\n🔎 «{esc(query)}»: найдено {len(found)}"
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
    person = await people_service.get(dialog_manager.dialog_data["person_id"])
    gender = {"f": "женский", "m": "мужской"}.get(person["gender"], "не задан")
    last_seen = person["last_seen"].strftime("%d.%m.%Y") if person["last_seen"] else "—"
    aliases = ", ".join(person["aliases"]) if person["aliases"] else "нет"
    text = (
        f"👤 <b>{esc(person['name'])}</b>\n"
        f"ID: <code>{person['user_id']}</code> · сообщений: {person['message_count']} · "
        f"последнее: {last_seen}\n\n"
        f"Пол: {gender}\n"
        f"Алиасы: {esc(aliases)}"
    )
    if person["aliases"]:
        text += "\n\n<i>Нажми на алиас ниже, чтобы удалить его.</i>"
    text += _pop_flash(dialog_manager)
    current_gender = person["gender"] or "none"
    genders = [
        {"index": value, "text": label, "current": value == current_gender}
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
    _set_flash(manager, _ok("Пол сохранён" if item_id != "none" else "Пол сброшен"))


async def on_alias_remove(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    people_service = _data(manager, "people_service")
    user_id = manager.dialog_data["person_id"]
    person = await people_service.get(user_id)
    index = int(item_id)
    if 0 <= index < len(person["aliases"]):
        alias = person["aliases"][index]
        await people_service.remove_alias(user_id, alias)
        _set_flash(manager, f"🗑 Удалён алиас «{esc(alias)}»")


async def on_aliases_clear(callback: CallbackQuery, button: Button, manager: DialogManager):
    await _data(manager, "people_service").clear_aliases(manager.dialog_data["person_id"])
    _set_flash(manager, _ok("Все алиасы удалены"))


async def on_alias_input_start(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop("error", None)
    await manager.switch_to(Panel.person_alias_input)


async def alias_input_getter(dialog_manager: DialogManager, people_service, **_):
    person = await people_service.get(dialog_manager.dialog_data["person_id"])
    text = (
        f"➕ <b>Алиасы для {esc(person['name'])}</b>\n\n"
        "Пришли имена или прозвища через запятую:\n<code>Катя, Кети, Катюха</code>\n"
        f"Сейчас: {esc(', '.join(person['aliases']) or 'нет')}"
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
        manager.dialog_data["error"] = str(e)
        return
    manager.dialog_data.pop("error", None)
    _set_flash(manager, _ok("Алиасы сохранены"))
    await manager.switch_to(Panel.person, show_mode=ShowMode.EDIT)


# ---------------------------------------------------------------------- #
# Statistics and maintenance                                             #
# ---------------------------------------------------------------------- #

async def stats_getter(dialog_manager: DialogManager, admin_service, message_service, **_):
    stats = await admin_service.get_stats()
    chats = await message_service.get_available_chats()
    titles = await _group_titles(dialog_manager)
    lines = [
        "📈 <b>Статистика</b>\n",
        f"• Сообщений: <b>{stats['total_messages']}</b>",
    ]
    if stats.get("oldest_message"):
        lines.append(f"• Самое старое: {esc(stats['oldest_message'])}")
    if stats.get("newest_message"):
        lines.append(f"• Самое новое: {esc(stats['newest_message'])}")
    lines.append(f"• Записей в кеше анализа: {esc(stats['cache_entries'])}")
    if chats:
        lines.append("\n<b>По чатам</b>")
        for chat in chats:
            title = titles.get(chat["chat_id"]) or f"Chat {chat['chat_id']}"
            lines.append(f"• {esc(title)}: {chat['message_count']}")
    return {"text": "\n".join(lines) + _pop_flash(dialog_manager)}


async def on_clear_sticker_cache(callback: CallbackQuery, button: Button, manager: DialogManager):
    from bot.routers.ask_router import clear_media_description_cache

    count = clear_media_description_cache()
    _set_flash(manager, f"🧹 Кеш описаний стикеров и GIF очищен (записей: {count})")


async def on_clear_db(callback: CallbackQuery, button: Button, manager: DialogManager):
    try:
        await _data(manager, "admin_service").clear_database()
        logger.info("Database cleared from panel", extra={"admin_id": callback.from_user.id})
        _set_flash(manager, _ok("База данных очищена"))
    except Exception as e:
        logger.error(f"Failed to clear database: {e}", exc_info=True)
        _set_flash(manager, _err("Не удалось очистить базу"))
    await manager.switch_to(Panel.stats)


async def on_refresh(callback: CallbackQuery, button: Button, manager: DialogManager):
    await callback.answer("Обновлено")


# ---------------------------------------------------------------------- #
# Dialog                                                                 #
# ---------------------------------------------------------------------- #

TEXT = Format("{text}")
BACK_TO_MAIN = SwitchTo(Const("⬅️ В меню"), id="to_main", state=Panel.main)


def _window(*widgets, state, getter) -> Window:
    return Window(
        TEXT, *widgets,
        state=state, getter=getter,
        parse_mode=ParseMode.HTML, disable_web_page_preview=True,
    )


def create_panel_dialog() -> Dialog:
    """Build the admin panel dialog."""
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
                SwitchTo(Const("📊 Анализ"), id="to_an", state=Panel.analyze_chat, style=PRIMARY),
                SwitchTo(Const("📈 Статистика"), id="to_stats", state=Panel.stats),
            ),
            Row(
                SwitchTo(Const("👥 Группы"), id="to_groups", state=Panel.groups),
                SwitchTo(Const("🏷 Люди"), id="to_people", state=Panel.people),
            ),
            WebApp(Const("🖥 Mini App"), url=Format("{webapp_url}"), id="webapp", when=F["webapp_url"]),
            Button(Const("✖️ Закрыть"), id="close", on_click=on_close),
            state=Panel.main, getter=main_getter,
        ),
        _window(
            Column(
                Select(
                    Format("{item[text]}"), id="set", item_id_getter=lambda x: x["id"],
                    items="items", on_click=on_setting_selected, style=STYLE_BY_ITEM,
                ),
            ),
            SwitchTo(Const("📈 Статистика и очистка"), id="data_stats", state=Panel.stats, when=F["is_data"]),
            BACK_TO_MAIN,
            state=Panel.section, getter=section_getter,
        ),
        _window(
            Group(
                OptionSelect(
                    Format("{item[text]}"), id="opt", item_id_getter=lambda x: x["index"],
                    items="options", type_factory=int, on_click=on_option_selected,
                ),
                width=3,
            ),
            Button(Const("✏️ Ввести значение"), id="input", on_click=on_input_start, when=F["can_input"]),
            CopyText(Const("📋 Скопировать"), copy_text=Format("{copy_value}"), when=F["copy_value"]),
            Button(Const("↩️ Сбросить к .env"), id="reset", on_click=on_reset, when=F["can_reset"]),
            Button(Const("⬅️ Назад"), id="set_back", on_click=on_setting_back),
            state=Panel.setting, getter=setting_getter,
        ),
        _window(
            MessageInput(on_setting_input, content_types=[ContentType.TEXT]),
            Button(Const("⬅️ Отмена"), id="input_cancel", on_click=on_input_cancel),
            state=Panel.input, getter=input_getter,
        ),
        _window(
            Button(Const("✏️ Изменить"), id="persona_edit", on_click=on_persona_edit, style=PRIMARY),
            Button(Const("↩️ Стандартная персона"), id="persona_reset", on_click=on_persona_reset,
                   when=F["can_reset"]),
            BACK_TO_MAIN,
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
            Button(Const("⬅️ Назад"), id="an_back", on_click=on_analyze_back),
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
            Button(Const("📊 Анализ группы"), id="grp_an", on_click=on_group_analyze, when=F["found"]),
            SwitchTo(Const("🚪 Покинуть группу"), id="grp_leave", state=Panel.group_leave,
                     when=F["found"], style=DANGER),
            SwitchTo(Const("⬅️ Группы"), id="to_groups_back", state=Panel.groups),
            state=Panel.group, getter=group_getter,
        ),
        _window(
            Button(Const("🚪 Да, выйти"), id="grp_leave_yes", on_click=on_group_leave, style=DANGER),
            SwitchTo(Const("Отмена"), id="grp_leave_no", state=Panel.group),
            state=Panel.group_leave, getter=group_leave_getter,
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
            Button(Const("✖️ Сбросить поиск"), id="people_reset", on_click=on_people_search_reset,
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
            Button(Const("➕ Добавить алиасы"), id="alias_add", on_click=on_alias_input_start, style=PRIMARY),
            Group(
                Select(
                    Format("{item[text]}"), id="alias_del", item_id_getter=lambda x: x["id"],
                    items="aliases", on_click=on_alias_remove,
                ),
                width=2,
            ),
            Button(Const("🧹 Удалить все алиасы"), id="alias_clear", on_click=on_aliases_clear,
                   when=F["has_aliases"], style=DANGER),
            SwitchTo(Const("⬅️ К списку"), id="to_people", state=Panel.people),
            state=Panel.person, getter=person_getter,
        ),
        _window(
            MessageInput(on_alias_input, content_types=[ContentType.TEXT]),
            SwitchTo(Const("⬅️ Отмена"), id="alias_cancel", state=Panel.person),
            state=Panel.person_alias_input, getter=alias_input_getter,
        ),
        _window(
            Button(Const("🔄 Обновить"), id="stats_refresh", on_click=on_refresh),
            Button(Const("🧹 Кеш стикеров и GIF"), id="sticker_cache", on_click=on_clear_sticker_cache),
            SwitchTo(Const("🗑 Очистить базу"), id="to_clear_db", state=Panel.clear_db, style=DANGER),
            BACK_TO_MAIN,
            state=Panel.stats, getter=stats_getter,
        ),
        _window(
            Button(Const("🗑 Да, удалить всё"), id="clear_db_yes", on_click=on_clear_db, style=DANGER),
            SwitchTo(Const("Отмена"), id="clear_db_no", state=Panel.stats),
            state=Panel.clear_db, getter=_clear_db_getter,
        ),
    )


async def _clear_db_getter(**_):
    return {
        "text": (
            "🗑 <b>Очистить базу?</b>\n\n"
            "Будут удалены все сохранённые сообщения и кеш анализа. "
            "Настройки, группы, алиасы и полы останутся. Действие необратимо."
        )
    }
