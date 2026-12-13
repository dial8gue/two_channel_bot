"""Texts about the initiative schedule and history for the panels and the Mini App."""
import html
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pytz

from services import initiative_service as initiative
from utils.i18n import LANG_RU, tr


def result_reason(code: str, lang: str = LANG_RU) -> str:
    """Short description of an attempt result."""
    if code == initiative.SENT:
        return tr("отправлено", lang)
    if code == initiative.SKIP_HOURS:
        return tr("вне активных часов", lang)
    if code == initiative.SKIP_LIMIT:
        return tr("суточный лимит исчерпан", lang)
    if code == initiative.SKIP_COOLDOWN:
        return tr("бот недавно писал", lang)
    if code == initiative.SKIP_FEW_MESSAGES:
        return tr("мало новых сообщений", lang)
    if code == initiative.SKIP_QUIET:
        return tr("в чате тихо", lang)
    if code == initiative.SKIP_NO_MESSAGES:
        return tr("нет сообщений в базе", lang)
    if code == initiative.SKIP_MODEL:
        return tr("модель решила промолчать", lang)
    if code == initiative.SKIP_LOW_SCORE:
        return tr("оценка реплики ниже порога", lang)
    if code == initiative.FAILED_EMPTY:
        return tr("модель не дала текста", lang)
    if code == initiative.SKIP_DISABLED:
        return tr("инициатива выключена", lang)
    if code == initiative.BUSY:
        return tr("попытка уже идёт", lang)
    return tr("ошибка, подробности в логах", lang)


def _when(value: Optional[datetime], zone: str, lang: str) -> str:
    """Time in the group's time zone; with the date when it is not today."""
    try:
        tz = pytz.timezone(zone)
    except pytz.exceptions.UnknownTimeZoneError:
        tz = pytz.UTC
    local = value.astimezone(tz)
    today = datetime.now(timezone.utc).astimezone(tz).date()
    if local.date() == today:
        return local.strftime("%H:%M")
    return local.strftime("%d.%m %H:%M")


def status_lines(status: Dict[str, Any], lang: str = LANG_RU) -> List[str]:
    """Lines of the schedule state: on/off, posts today, next and last attempts."""
    zone = status.get("timezone") or "UTC"
    limit = status.get("daily_limit") or 0
    today = (f"{status['today']}/{limit}" if limit else str(status["today"]))
    lines = [tr("💭 Инициатива: {state}, сегодня {today}", lang,
                state=tr("вкл", lang) if status["enabled"] else tr("выкл", lang), today=today)]
    if status.get("running"):
        lines.append(tr("Сейчас идёт попытка", lang))
    elif status["enabled"] and status.get("next_at"):
        lines.append(tr("Следующая попытка: {time}", lang, time=_when(status["next_at"], zone, lang)))
    if status.get("last_run_at") and status.get("last_result"):
        lines.append(tr("Последняя: {time}, {reason}", lang,
                        time=_when(status["last_run_at"], zone, lang),
                        reason=result_reason(status["last_result"], lang)))
    return lines


HISTORY_TEXT_LIMIT = 200


def _cut(text: str, limit: int = HISTORY_TEXT_LIMIT) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _icon(code: str) -> str:
    if code == initiative.SENT:
        return "✅"
    if code in (initiative.SKIP_MODEL, initiative.SKIP_LOW_SCORE):
        return "🤐"
    return "⚠️"


def history_item(entry, title: str, zone: str, lang: str = LANG_RU) -> Dict[str, Any]:
    """
    One attempt of the history for the UI (plain text):
    {"head": "13.12 12:23 · Группа · ✅ отправлено · 7/10", "text": ..., "reason": ...}.
    ``title`` is the group name ("" = do not show it).
    """
    parts = [_when(entry.created_at, zone, lang)]
    if title:
        parts.append(title)
    status = f"{_icon(entry.result)} {result_reason(entry.result, lang)}"
    if entry.result == initiative.SENT and entry.message_id is None:
        status += " " + tr("(debug, в личку)", lang)
    parts.append(status)
    if entry.score is not None:
        parts.append(f"{entry.score:g}/10")
    if entry.result == initiative.SENT:
        parts.append(tr("реплай", lang) if entry.reply_to else tr("сообщение", lang))
    if entry.forced:
        parts.append(tr("вручную", lang))
    return {
        "head": " · ".join(parts),
        "text": _cut(entry.text),
        "reason": _cut(entry.reason, 120),
        "result": entry.result,
        "chat_id": entry.chat_id,
    }


# Entries shown in a Telegram panel: they must fit one message (4096 chars)
PANEL_HISTORY_LIMIT = 8


async def load_history(service, admin_service, chat_id: Optional[int], lang: str = LANG_RU,
                       limit: int = PANEL_HISTORY_LIMIT) -> List[Dict[str, Any]]:
    """History items of one group (no group names) or of all groups."""
    entries = await service.history(chat_id, limit)
    titles: Dict[int, str] = {}
    if chat_id is None and entries:
        try:
            titles = {g.chat_id: g.title for g in await admin_service.get_all_groups()}
        except Exception:
            titles = {}
    return [
        history_item(entry, "" if chat_id is not None
                     else titles.get(entry.chat_id, str(entry.chat_id)),
                     service.zone(entry.chat_id), lang)
        for entry in entries
    ]


def history_html(items: List[Dict[str, Any]], lang: str = LANG_RU) -> str:
    """History items as HTML for the Telegram panels."""
    if not items:
        return html.escape(tr("Попыток пока не было. Здесь появятся сообщения бота и случаи, "
                              "когда он решил промолчать.", lang), quote=False)
    blocks = []
    for item in items:
        lines = [f"<b>{html.escape(item['head'], quote=False)}</b>"]
        if item["text"]:
            lines.append(f"«{html.escape(item['text'], quote=False)}»")
        if item["reason"]:
            lines.append(f"<i>{html.escape(item['reason'], quote=False)}</i>")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def run_result_text(code: str, debug: bool, lang: str = LANG_RU) -> str:
    """Answer to "write now"."""
    if code == initiative.SENT:
        if debug:
            return tr("✅ Готово: debug-режим, сообщение пришло тебе в личку", lang)
        return tr("✅ Сообщение отправлено в группу", lang)
    return tr("🤐 Не отправлено: {reason}", lang, reason=result_reason(code, lang))
