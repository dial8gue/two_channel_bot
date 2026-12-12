"""
Broadcast windows of the admin panel: choose recipients, send the
announcement (any message: it is copied as is), confirm, history.

The announcement is the admin's own message in the private chat; the bot
copies it with copy_message / copy_messages (albums), so it must stay in
the chat until the broadcast is over.
"""
import logging
from typing import Any, Dict, List, Optional

from aiogram import F
from aiogram.enums import ContentType
from aiogram.types import CallbackQuery, Message
from aiogram_dialog import DialogManager, ShowMode, Window
from aiogram_dialog.widgets.input import MessageInput
from aiogram_dialog.widgets.kbd import Button, Column, Row, ScrollingGroup, Select, SwitchTo
from aiogram_dialog.widgets.text import Format

from bot.broadcast_sender import delete_broadcast, start_broadcast
from bot.panel.states import Panel
from bot.panel.widgets import DANGER, PRIMARY, Tr, esc, panel_lang, short
from bot.panel.windows import BACK_TO_MAIN, _data, _err, _ok, _pop_flash, _set_flash, _t, _window
from services.broadcast_service import (
    AUDIENCE_ALL_GROUPS, AUDIENCE_ALL_USERS, AUDIENCE_GROUPS, AUDIENCE_USERS, AUDIENCES,
    BLOCKED, DELETING, DONE, GROUP_AUDIENCES, INTERRUPTED, KIND_COPY, REMOVED, SENDING, Draft,
    make_preview,
)
from utils.i18n import LocalizedError, error_text, tr


logger = logging.getLogger(__name__)

# dialog_data keys
AUDIENCE = "bc_audience"
SELECTED = "bc_selected"
QUERY = "bc_query"
DRAFT = "bc_draft"
PIN = "bc_pin"
CARD = "bc_id"

RECIPIENTS_SHOWN = 10
ALBUM = "album"
CONTENT_ICONS = {
    "text": "💬", "photo": "🖼️", "video": "🎬", "animation": "🎞️", "document": "📄",
    "audio": "🎵", "voice": "🎤", "video_note": "⏺️", "sticker": "🌟", "poll": "📊",
    "location": "📍", ALBUM: "🗂️",
}


def content_icon(content_type: str) -> str:
    return CONTENT_ICONS.get(content_type, "📎")


def audience_text(audience: str, lang: str) -> str:
    if audience == AUDIENCE_ALL_GROUPS:
        return tr("все группы", lang)
    if audience == AUDIENCE_GROUPS:
        return tr("выбранные группы", lang)
    if audience == AUDIENCE_ALL_USERS:
        return tr("все пользователи", lang)
    return tr("выбранные пользователи", lang)


def status_text(status: str, lang: str) -> str:
    if status == SENDING:
        return tr("⏳ отправляется", lang)
    if status == DONE:
        return tr("✅ отправлена", lang)
    if status == INTERRUPTED:
        return tr("⚠️ прервана", lang)
    if status == DELETING:
        return tr("🧹 удаляется", lang)
    return tr("🗑️ удалена", lang)


STATUS_ICONS = {SENDING: "⏳", DONE: "✅", INTERRUPTED: "⚠️", DELETING: "🧹", REMOVED: "🗑️"}


def _is_groups(audience: Optional[str]) -> bool:
    return audience in GROUP_AUDIENCES


def _matches(item: Dict[str, Any], needle: str) -> bool:
    if not needle:
        return True
    values = [item.get("title") or item.get("name") or "", str(item.get("chat_id", item.get("user_id")))]
    if item.get("username"):
        values.append(item["username"])
    return any(needle in value.lower() for value in values)


async def _items(manager: DialogManager) -> List[Dict[str, Any]]:
    """Groups or users of the current audience, filtered by the search query."""
    service = _data(manager, "broadcast_service")
    audience = manager.dialog_data.get(AUDIENCE)
    items = await service.groups() if _is_groups(audience) else await service.users()
    needle = manager.dialog_data.get(QUERY, "").strip().lstrip("@").lower()
    return [item for item in items if _matches(item, needle)]


def _item_id(item: Dict[str, Any]) -> int:
    return item["chat_id"] if "chat_id" in item else item["user_id"]


# ---------------------------------------------------------------------- #
# Start: who receives it                                                 #
# ---------------------------------------------------------------------- #

async def broadcast_getter(dialog_manager: DialogManager, broadcast_service, **_):
    lang = panel_lang(dialog_manager)
    groups = [g for g in await broadcast_service.groups() if g["default"]]
    users = [u for u in await broadcast_service.users() if u["default"]]
    text = tr(
        "📢 <b>Рассылка</b>\n\n"
        "Объявление уйдёт как есть: текст с форматированием, фото, видео, файл или альбом.\n\n"
        "«Все группы» — включённые группы, кроме ждущих разрешения. "
        "«Все пользователи» — все, кто писал боту в личку, кроме заблокированных "
        "и ждущих доступа к тредам и тех, кто заблокировал бота.\n\n"
        "Кому отправить?",
        lang,
    )
    if broadcast_service.running:
        text += "\n\n" + tr("⏳ Сейчас идёт рассылка, новую можно начать после неё.", lang)
    audiences = [
        {"id": AUDIENCE_ALL_GROUPS, "text": tr("👥 Все группы ({count})", lang, count=len(groups))},
        {"id": AUDIENCE_GROUPS, "text": tr("☑️ Выбрать группы", lang)},
        {"id": AUDIENCE_ALL_USERS, "text": tr("👤 Все пользователи ({count})", lang, count=len(users))},
        {"id": AUDIENCE_USERS, "text": tr("☑️ Выбрать пользователей", lang)},
    ]
    return {"text": text + _pop_flash(dialog_manager), "audiences": audiences}


async def on_audience_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    if item_id not in AUDIENCES:
        return
    data = manager.dialog_data
    data[AUDIENCE] = item_id
    data[SELECTED] = []
    data.pop(QUERY, None)
    data.pop(DRAFT, None)
    data.pop("error", None)
    data[PIN] = False
    if item_id in (AUDIENCE_GROUPS, AUDIENCE_USERS):
        await manager.switch_to(Panel.broadcast_pick)
        return
    try:
        await _data(manager, "broadcast_service").resolve(item_id)
    except LocalizedError as e:
        await callback.answer(error_text(e, panel_lang(manager)), show_alert=True)
        return
    await manager.switch_to(Panel.broadcast_compose)


# ---------------------------------------------------------------------- #
# Picking groups or users                                                #
# ---------------------------------------------------------------------- #

def _pick_button(item: Dict[str, Any], selected: set) -> str:
    mark = "✅" if _item_id(item) in selected else "▫️"
    if "chat_id" in item:
        state = " ⏳" if item["pending"] else "" if item["enabled"] else " ⛔"
        return short(f"{mark} {item['title']}{state}", 48)
    state = "" if item["active"] else " 🚫"
    return short(f"{mark} {item['name']}{state}", 48)


async def pick_getter(dialog_manager: DialogManager, **_):
    lang = panel_lang(dialog_manager)
    audience = dialog_manager.dialog_data.get(AUDIENCE)
    selected = set(dialog_manager.dialog_data.get(SELECTED, []))
    items = await _items(dialog_manager)
    query = dialog_manager.dialog_data.get(QUERY, "")
    if _is_groups(audience):
        text = tr(
            "☑️ <b>Выбери группы</b>\n"
            "Нажми на группу, чтобы отметить её. ⛔ — бот выключен, ⏳ — ждёт разрешения.",
            lang,
        )
    else:
        text = tr(
            "☑️ <b>Выбери пользователей</b>\n"
            "Нажми на человека, чтобы отметить его, или пришли часть имени, @username или id для поиска. "
            "🚫 — заблокировал бота.",
            lang,
        )
    text += "\n\n" + tr("Отмечено: {count}", lang, count=len(selected))
    if query:
        text += "\n" + tr("🔎 «{query}»: найдено {count}", lang, query=esc(query), count=len(items))
    if not items:
        text += "\n\n" + tr("Список пуст.", lang)
    return {
        "text": text + _pop_flash(dialog_manager),
        "items": [{"id": str(_item_id(item)), "text": _pick_button(item, selected)} for item in items],
        "has_items": bool(items),
        "has_query": bool(query),
        "next_text": tr("➡️ Далее ({count})", lang, count=len(selected)),
        "has_selected": bool(selected),
    }


async def on_pick_toggle(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    selected = list(manager.dialog_data.get(SELECTED, []))
    value = int(item_id)
    if value in selected:
        selected.remove(value)
    else:
        selected.append(value)
    manager.dialog_data[SELECTED] = selected


async def on_pick_all(callback: CallbackQuery, button: Button, manager: DialogManager):
    selected = list(manager.dialog_data.get(SELECTED, []))
    for item in await _items(manager):
        if _item_id(item) not in selected:
            selected.append(_item_id(item))
    manager.dialog_data[SELECTED] = selected


async def on_pick_none(callback: CallbackQuery, button: Button, manager: DialogManager):
    visible = {_item_id(item) for item in await _items(manager)}
    manager.dialog_data[SELECTED] = [i for i in manager.dialog_data.get(SELECTED, []) if i not in visible]


async def on_pick_search(message: Message, widget: MessageInput, manager: DialogManager):
    manager.show_mode = ShowMode.EDIT
    try:
        await message.delete()
    except Exception as e:
        logger.debug(f"Could not delete message: {e}")
    manager.dialog_data[QUERY] = (message.text or "").strip()
    scroll = manager.find("bc_pick_scroll")
    if scroll is not None:
        await scroll.set_page(0)


async def on_pick_search_reset(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop(QUERY, None)


# ---------------------------------------------------------------------- #
# The announcement                                                       #
# ---------------------------------------------------------------------- #

async def compose_getter(dialog_manager: DialogManager, **_):
    lang = panel_lang(dialog_manager)
    audience = dialog_manager.dialog_data.get(AUDIENCE, AUDIENCE_ALL_GROUPS)
    count = len(dialog_manager.dialog_data.get(SELECTED, []))
    whom = audience_text(audience, lang)
    if audience in (AUDIENCE_GROUPS, AUDIENCE_USERS):
        whom += f" ({count})"
    text = tr(
        "✏️ <b>Пришли объявление</b>\n"
        "Кому: {whom}\n\n"
        "Отправь сюда сообщение так, как его должны увидеть получатели: текст с форматированием, "
        "фото, видео, файл, голосовое или альбом. Бот скопирует его без пометки «переслано».",
        lang, whom=esc(whom),
    )
    error = dialog_manager.dialog_data.pop("error", None)
    if error:
        text += f"\n\n{_err(error)}"
    return {"text": text}


async def on_compose_back(callback: CallbackQuery, button: Button, manager: DialogManager):
    if manager.dialog_data.get(AUDIENCE) in (AUDIENCE_GROUPS, AUDIENCE_USERS):
        await manager.switch_to(Panel.broadcast_pick)
    else:
        await manager.switch_to(Panel.broadcast)


async def on_broadcast_message(message: Message, widget: MessageInput, manager: DialogManager):
    """The announcement (or one more part of an album) arrived."""
    # The panel goes under the message, so the admin sees what will be sent
    manager.show_mode = ShowMode.DELETE_AND_SEND
    draft = manager.dialog_data.get(DRAFT)
    group_id = message.media_group_id
    caption = message.text or message.caption
    if draft and group_id and draft.get("media_group_id") == group_id:
        ids = sorted(set(draft["ids"]) | {message.message_id})
        draft = {**draft, "ids": ids, "content_type": ALBUM}
        if not draft["preview"] and caption:
            draft["preview"] = make_preview(caption)
    else:
        draft = {
            "chat_id": message.chat.id,
            "ids": [message.message_id],
            "media_group_id": group_id,
            "preview": make_preview(caption),
            "content_type": ALBUM if group_id else getattr(message.content_type, "value", "text"),
        }
    manager.dialog_data[DRAFT] = draft
    if manager.current_context().state != Panel.broadcast_confirm:
        await manager.switch_to(Panel.broadcast_confirm, show_mode=ShowMode.DELETE_AND_SEND)


def _draft(data: Dict[str, Any]) -> Optional[Draft]:
    raw = data.get(DRAFT)
    if not raw:
        return None
    return Draft(
        kind=KIND_COPY, source_chat_id=raw["chat_id"], source_message_ids=list(raw["ids"]),
        preview=raw["preview"], content_type=raw["content_type"],
    )


def _message_line(content_type: str, preview: str, count: int, lang: str) -> str:
    line = content_icon(content_type)
    if content_type == ALBUM:
        line += " " + tr("альбом, файлов: {count}", lang, count=count)
    if preview:
        line += f" {esc(preview)}"
    return line


async def confirm_getter(dialog_manager: DialogManager, broadcast_service, **_):
    lang = panel_lang(dialog_manager)
    data = dialog_manager.dialog_data
    audience = data.get(AUDIENCE, AUDIENCE_ALL_GROUPS)
    raw = data.get(DRAFT) or {"ids": [], "preview": "", "content_type": "text"}
    try:
        targets = await broadcast_service.resolve(audience, data.get(SELECTED, []))
        problem = None
    except LocalizedError as e:
        targets, problem = [], error_text(e, lang)
    names = ", ".join(t.title for t in targets[:RECIPIENTS_SHOWN])
    if len(targets) > RECIPIENTS_SHOWN:
        names += " " + tr("и ещё {count}", lang, count=len(targets) - RECIPIENTS_SHOWN)
    text = tr(
        "📢 <b>Проверь рассылку</b>\n\n"
        "Сообщение: {message}\n"
        "Кому: {whom}\n"
        "Получателей: {count}\n"
        "<blockquote expandable>{names}</blockquote>\n"
        "Чтобы заменить объявление, просто пришли другое сообщение. "
        "Не удаляй его из чата, пока рассылка не закончится.",
        lang,
        message=_message_line(raw["content_type"], raw["preview"], len(raw["ids"]), lang),
        whom=esc(audience_text(audience, lang)), count=len(targets), names=esc(names or "—"),
    )
    if problem:
        text += f"\n\n{_err(problem)}"
    pin = bool(data.get(PIN))
    return {
        "text": text + _pop_flash(dialog_manager),
        "can_pin": _is_groups(audience),
        "pin_text": tr("📌 Закрепить в группах: {state}", lang, state=tr("вкл" if pin else "выкл", lang)),
        "send_text": tr("🚀 Отправить ({count})", lang, count=len(targets)),
        "can_send": bool(targets) and not problem,
    }


async def on_pin_toggle(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data[PIN] = not manager.dialog_data.get(PIN, False)


async def on_send(callback: CallbackQuery, button: Button, manager: DialogManager):
    data = manager.dialog_data
    draft = _draft(data)
    if draft is None:
        await manager.switch_to(Panel.broadcast_compose)
        return
    lang = panel_lang(manager)
    config = _data(manager, "config")
    try:
        broadcast_id = await start_broadcast(
            _data(manager, "bot"), _data(manager, "broadcast_service"),
            data.get(AUDIENCE), data.get(SELECTED, []), draft, bool(data.get(PIN)),
            admin_id=config.admin_id, lang=lang,
        )
    except LocalizedError as e:
        await callback.answer(error_text(e, lang), show_alert=True)
        return
    except Exception as e:
        logger.error(f"Failed to start broadcast: {e}", exc_info=True)
        await callback.answer(_t(manager, "❌ Не удалось начать рассылку, подробности в логах."),
                              show_alert=True)
        return
    for key in (DRAFT, SELECTED, QUERY, PIN):
        data.pop(key, None)
    data[CARD] = broadcast_id
    _set_flash(manager, _ok(_t(manager, "Рассылка запущена. Когда она закончится, сюда придёт отчёт.")))
    await manager.switch_to(Panel.broadcast_card)


async def on_confirm_cancel(callback: CallbackQuery, button: Button, manager: DialogManager):
    manager.dialog_data.pop(DRAFT, None)
    await manager.switch_to(Panel.broadcast)


# ---------------------------------------------------------------------- #
# History                                                                #
# ---------------------------------------------------------------------- #

def _when(value) -> str:
    return value.strftime("%d.%m %H:%M") if value else "—"


async def history_getter(dialog_manager: DialogManager, broadcast_service, **_):
    lang = panel_lang(dialog_manager)
    history = await broadcast_service.history()
    if history:
        text = tr("📜 <b>История рассылок</b>\nПоследние {count}. Нажми, чтобы открыть.", lang,
                  count=len(history))
    else:
        text = tr("📜 <b>История рассылок</b>\n\nРассылок ещё не было.", lang)
    items = [
        {
            "id": str(item["id"]),
            "text": short(
                f"{STATUS_ICONS.get(item['status'], '·')} #{item['id']} · {_when(item['created_at'])} · "
                f"{item['sent']}/{item['total']} · {content_icon(item['content_type'])} {item['preview']}",
                56,
            ),
        }
        for item in history
    ]
    return {"text": text + _pop_flash(dialog_manager), "items": items}


async def on_history_selected(callback: CallbackQuery, widget, manager: DialogManager, item_id: str):
    manager.dialog_data[CARD] = int(item_id)
    await manager.switch_to(Panel.broadcast_card)


def _problem_line(problem: Dict[str, Any], lang: str) -> str:
    mark = "🚫" if problem["status"] == BLOCKED else "⚠️"
    return f"{mark} {esc(short(problem['title'], 40))}: {esc(short(problem['error'] or '', 120))}"


async def card_getter(dialog_manager: DialogManager, broadcast_service, **_):
    lang = panel_lang(dialog_manager)
    card = await broadcast_service.card(dialog_manager.dialog_data.get(CARD, 0))
    if card is None:
        return {"text": tr("Рассылка не найдена.", lang), "can_delete": False}
    preview = card["preview"] if card["kind"] == KIND_COPY else (card["text"] or "")
    lines = [
        tr("📢 <b>Рассылка #{id}</b> · {when}", lang, id=card["id"], when=_when(card["created_at"])),
        tr("Статус: {status}", lang, status=status_text(card["status"], lang)),
        tr("Кому: {whom}", lang, whom=esc(audience_text(card["audience"], lang))),
        tr("Сообщение: {message}", lang,
           message=f"{content_icon(card['content_type'])} {esc(make_preview(preview))}"),
        "",
        tr("Доставлено: {sent} из {total}", lang, sent=card["sent"] + card["deleted"], total=card["total"]),
        tr("Ошибок: {failed} · недоступны: {blocked}", lang, failed=card["failed"], blocked=card["blocked"]),
    ]
    if card["queued"]:
        lines.append(tr(
            "В очереди: {count}" if card["status"] == SENDING else "Не отправлено (прервана): {count}",
            lang, count=card["queued"],
        ))
    if card["pin"]:
        lines.append(tr("Закреплено: {count}", lang, count=card["pinned"]))
    if card["deleted"]:
        lines.append(tr("Удалено: {count}", lang, count=card["deleted"]))
    if card["problems"]:
        lines.append("\n" + tr("<b>Проблемы</b> ({count})", lang, count=card["problems_total"]))
        lines += [_problem_line(problem, lang) for problem in card["problems"]]
    if card["can_delete"]:
        lines.append("\n" + tr("<i>Telegram даёт удалить сообщения только в течение 48 часов после отправки.</i>", lang))
    return {"text": "\n".join(lines) + _pop_flash(dialog_manager), "can_delete": card["can_delete"]}


async def on_card_refresh(callback: CallbackQuery, button: Button, manager: DialogManager):
    await callback.answer(_t(manager, "Обновлено"))


async def delete_getter(dialog_manager: DialogManager, broadcast_service, **_):
    card = await broadcast_service.card(dialog_manager.dialog_data.get(CARD, 0))
    return {
        "text": _t(
            dialog_manager,
            "🗑️ <b>Удалить рассылку #{id} у всех?</b>\n\n"
            "Бот удалит доставленные сообщения в группах и личках ({count}). "
            "Telegram позволяет это только в течение 48 часов после отправки.",
            id=card["id"] if card else "?", count=card["sent"] if card else 0,
        )
    }


async def on_delete(callback: CallbackQuery, button: Button, manager: DialogManager):
    try:
        await delete_broadcast(_data(manager, "bot"), _data(manager, "broadcast_service"),
                               manager.dialog_data.get(CARD, 0))
        _set_flash(manager, _ok(_t(manager, "Удаление запущено. Нажми «Обновить», чтобы увидеть результат.")))
    except LocalizedError as e:
        _set_flash(manager, _err(error_text(e, panel_lang(manager))))
    await manager.switch_to(Panel.broadcast_card)


# ---------------------------------------------------------------------- #
# Windows                                                                #
# ---------------------------------------------------------------------- #

def broadcast_windows() -> List[Window]:
    return [
        _window(
            Column(
                Select(
                    Format("{item[text]}"), id="bc_aud", item_id_getter=lambda x: x["id"],
                    items="audiences", on_click=on_audience_selected,
                ),
            ),
            SwitchTo(Tr("📜 История"), id="bc_to_history", state=Panel.broadcast_history),
            BACK_TO_MAIN,
            state=Panel.broadcast, getter=broadcast_getter,
        ),
        _window(
            MessageInput(on_pick_search, content_types=[ContentType.TEXT]),
            ScrollingGroup(
                Select(
                    Format("{item[text]}"), id="bc_item", item_id_getter=lambda x: x["id"],
                    items="items", on_click=on_pick_toggle,
                ),
                id="bc_pick_scroll", width=1, height=8, hide_on_single_page=True,
            ),
            Row(
                Button(Tr("✅ Отметить все"), id="bc_all", on_click=on_pick_all),
                Button(Tr("▫️ Снять все"), id="bc_none", on_click=on_pick_none),
                when=F["has_items"],
            ),
            Button(Tr("✖️ Сбросить поиск"), id="bc_search_reset", on_click=on_pick_search_reset,
                   when=F["has_query"]),
            SwitchTo(Format("{next_text}"), id="bc_next", state=Panel.broadcast_compose,
                     when=F["has_selected"], style=PRIMARY),
            SwitchTo(Tr("⬅️ Назад"), id="bc_pick_back", state=Panel.broadcast),
            state=Panel.broadcast_pick, getter=pick_getter,
        ),
        _window(
            MessageInput(on_broadcast_message, content_types=[ContentType.ANY]),
            Button(Tr("⬅️ Назад"), id="bc_compose_back", on_click=on_compose_back),
            state=Panel.broadcast_compose, getter=compose_getter,
        ),
        _window(
            MessageInput(on_broadcast_message, content_types=[ContentType.ANY]),
            Button(Format("{pin_text}"), id="bc_pin", on_click=on_pin_toggle, when=F["can_pin"]),
            Button(Format("{send_text}"), id="bc_send", on_click=on_send, when=F["can_send"], style=PRIMARY),
            Button(Tr("Отмена"), id="bc_cancel", on_click=on_confirm_cancel),
            state=Panel.broadcast_confirm, getter=confirm_getter,
        ),
        _window(
            Column(
                Select(
                    Format("{item[text]}"), id="bc_hist", item_id_getter=lambda x: x["id"],
                    items="items", on_click=on_history_selected,
                ),
            ),
            SwitchTo(Tr("⬅️ Рассылка"), id="bc_hist_back", state=Panel.broadcast),
            state=Panel.broadcast_history, getter=history_getter,
        ),
        _window(
            Button(Tr("🔄 Обновить"), id="bc_refresh", on_click=on_card_refresh),
            SwitchTo(Tr("🗑️ Удалить у всех"), id="bc_delete", state=Panel.broadcast_delete,
                     when=F["can_delete"], style=DANGER),
            SwitchTo(Tr("⬅️ История"), id="bc_card_back", state=Panel.broadcast_history),
            state=Panel.broadcast_card, getter=card_getter,
        ),
        _window(
            Button(Tr("🗑️ Да, удалить"), id="bc_delete_yes", on_click=on_delete, style=DANGER),
            SwitchTo(Tr("Отмена"), id="bc_delete_no", state=Panel.broadcast_card),
            state=Panel.broadcast_delete, getter=delete_getter,
        ),
    ]
