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
    if code == initiative.REACTED:
        return tr("реакция", lang)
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
    if code == initiative.SKIP_SAME_PERSON:
        return tr("тот же человек, что в прошлый раз", lang)
    if code == initiative.SKIP_EXCLUDED:
        return tr("человек из «Не трогать»", lang)
    if code == initiative.FAILED_EMPTY:
        return tr("модель не дала текста", lang)
    if code == initiative.FAILED_TEXT_NOT_REACTION:
        return tr("модель написала текст вместо реакции", lang)
    if code == initiative.FAILED_NO_REACTION:
        return tr("модель не выбрала реакцию", lang)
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
    activity = status.get("trigger") == initiative.TRIGGER_ACTIVITY
    if status.get("running"):
        lines.append(tr("Сейчас идёт попытка", lang))
    elif status.get("waiting"):
        lines.append(tr("Ждёт оживления чата: {count} сообщ. за {minutes} мин", lang,
                        count=status.get("burst_messages"), minutes=status.get("burst_minutes")))
    elif status["enabled"] and status.get("next_at"):
        time = _when(status["next_at"], zone, lang)
        lines.append(tr("Пауза до {time}, потом ждёт оживления чата", lang, time=time) if activity
                     else tr("Следующая попытка: {time}", lang, time=time))
    if status.get("last_run_at") and status.get("last_result"):
        lines.append(tr("Последняя: {time}, {reason}", lang,
                        time=_when(status["last_run_at"], zone, lang),
                        reason=result_reason(status["last_result"], lang)))
    per_day = status.get("reactions_per_day") or 0
    if status["enabled"] and per_day:
        line = tr("😶 Реакции: сегодня {today}/{limit}", lang,
                  today=status.get("reactions_today", 0), limit=per_day)
        if status.get("reaction_waiting"):
            line += ", " + tr("следующая ждёт сообщений в чате", lang)
        elif status.get("next_reaction_at"):
            line += ", " + tr("следующая {time}", lang,
                              time=_when(status["next_reaction_at"], zone, lang))
        lines.append(line)
    return lines


HISTORY_TEXT_LIMIT = 200
TARGET_TEXT_LIMIT = 120


def _cut(text: str, limit: int = HISTORY_TEXT_LIMIT) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _icon(code: str) -> str:
    if code == initiative.SENT:
        return "✅"
    if code == initiative.REACTED:
        return "😶"
    if code in (initiative.SKIP_MODEL, initiative.SKIP_LOW_SCORE, initiative.SKIP_SAME_PERSON,
                initiative.SKIP_EXCLUDED):
        return "🤐"
    return "⚠️"


def feedback_text(info: Optional[Dict[str, Any]], lang: str = LANG_RU) -> str:
    """How the chat met a message: "👍 3 · 🤣 1 · 💬 2" or "без реакций и ответов"."""
    if not info:
        return ""
    reactions = sorted((info.get("reactions") or {}).items(), key=lambda item: -item[1])
    parts = [f"{emoji} {count}" for emoji, count in reactions if count]
    if info.get("replies"):
        parts.append(f"💬 {info['replies']}")
    return " · ".join(parts) if parts else tr("без реакций и ответов", lang)


def history_item(entry, title: str, zone: str, lang: str = LANG_RU,
                 target: Optional[Dict[str, Any]] = None,
                 own: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    One attempt of the history for the UI (plain text):
    {"head": "13.12 12:23 · Группа · ✅ отправлено · 7/10", "text", "reason",
    "target" (whom the bot answered or reacted to), "feedback" (reactions
    and replies the bot's message got)}.

    ``title`` is the group name ("" = do not show it); ``target`` / ``own``
    are rows from InitiativeService.messages_info of the replied-to message
    and of the bot's own message.
    """
    parts = [_when(entry.created_at, zone, lang)]
    if title:
        parts.append(title)
    status = f"{_icon(entry.result)} {result_reason(entry.result, lang)}"
    if entry.result == initiative.REACTED:
        status += f" {entry.text}"
    if entry.result == initiative.SENT and entry.message_id is None:
        status += " " + tr("(debug, в личку)", lang)
    parts.append(status)
    if entry.score is not None:
        parts.append(f"{entry.score:g}/10")
    if entry.result == initiative.SENT:
        parts.append(tr("реплай", lang) if entry.reply_to else tr("сообщение", lang))
    if entry.requested == initiative.REVIVE:
        parts.append(tr("оживление тишины", lang))
    if entry.forced:
        parts.append(tr("вручную", lang))
    return {
        "head": " · ".join(parts),
        "text": "" if entry.result == initiative.REACTED else _cut(entry.text),
        "reason": _cut(entry.reason, 120),
        "target": f"{target['username']}: {_cut(target['text'], TARGET_TEXT_LIMIT)}"
        if target else "",
        "feedback": feedback_text(own, lang) if entry.result == initiative.SENT else "",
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
    # Replied-to messages and the bot's own messages, per chat
    wanted: Dict[int, set] = {}
    for entry in entries:
        ids = wanted.setdefault(entry.chat_id, set())
        ids.update(i for i in (entry.reply_to, entry.message_id) if i is not None)
    info = {cid: await service.messages_info(cid, ids) for cid, ids in wanted.items() if ids}
    items = []
    for entry in entries:
        rows = info.get(entry.chat_id, {})
        items.append(history_item(
            entry, "" if chat_id is not None else titles.get(entry.chat_id, str(entry.chat_id)),
            service.zone(entry.chat_id), lang,
            target=rows.get(entry.reply_to), own=rows.get(entry.message_id),
        ))
    return items


def history_html(items: List[Dict[str, Any]], lang: str = LANG_RU) -> str:
    """History items as HTML for the Telegram panels."""
    if not items:
        return html.escape(tr("Попыток пока не было. Здесь появятся сообщения бота и случаи, "
                              "когда он решил промолчать.", lang), quote=False)
    blocks = []
    for item in items:
        lines = [f"<b>{html.escape(item['head'], quote=False)}</b>"]
        if item.get("target"):
            lines.append(f"↩️ {html.escape(item['target'], quote=False)}")
        if item["text"]:
            lines.append(f"«{html.escape(item['text'], quote=False)}»")
        if item["reason"]:
            lines.append(f"<i>{html.escape(item['reason'], quote=False)}</i>")
        if item.get("feedback"):
            lines.append(html.escape(tr("Чат: {feedback}", lang, feedback=item["feedback"]),
                                     quote=False))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def preview_lines(result, lang: str = LANG_RU) -> List[str]:
    """What a preview would have done (plain text lines)."""
    lines = [tr("👁 Предпросмотр, в группу ничего не отправлено", lang)]
    if result.code == initiative.SENT:
        lines.append(tr("Бот написал бы реплаем", lang) if result.reply_to
                     else tr("Бот написал бы отдельным сообщением", lang))
    elif result.code == initiative.REACTED:
        lines.append(tr("Бот поставил бы реакцию {emoji}", lang, emoji=result.emoji))
    else:
        lines.append(tr("Бот промолчал бы: {reason}", lang, reason=result_reason(result.code, lang)))
    if result.target:
        lines.append(tr("На сообщение {target}", lang, target=_cut(result.target, TARGET_TEXT_LIMIT)))
    if result.text and result.code != initiative.REACTED:
        lines.append(f"«{result.text}»")
    if result.score is not None:
        lines.append(tr("Оценка: {score}/10 — {reason}", lang, score=f"{result.score:g}",
                        reason=result.reason or "—"))
    elif result.reason:
        lines.append(tr("Причина: {reason}", lang, reason=result.reason))
    return lines


def run_result_text(code: str, debug: bool, lang: str = LANG_RU) -> str:
    """Answer to "write now"."""
    if code == initiative.SENT:
        if debug:
            return tr("✅ Готово: debug-режим, сообщение пришло тебе в личку", lang)
        return tr("✅ Сообщение отправлено в группу", lang)
    if code == initiative.REACTED:
        if debug:
            return tr("✅ Готово: debug-режим, реакция пришла тебе в личку", lang)
        return tr("✅ Реакция поставлена", lang)
    return tr("🤐 Не отправлено: {reason}", lang, reason=result_reason(code, lang))
