"""
Admin-facing texts about thread access, shared by the /admin panel and the Mini App.

A user card carries the stored status (allowed / blocked / pending / None) and
the effective access (ACCESS_*) under the current access mode; these helpers
turn them into one understandable line and explain the "default" choice.
"""
from typing import Dict

from services.thread_service import (
    ACCESS_BLOCKED, ACCESS_DISABLED, ACCESS_OK, ACCESS_PENDING, ALLOWED, ThreadService,
)
from utils.i18n import tr


def access_label(card: Dict, mode: str, lang: str) -> str:
    """Whether the user can talk to the bot now and why."""
    access = card["access"]
    if access == ACCESS_OK:
        if card["status"] == ALLOWED:
            return tr("✅ разрешён", lang)
        return tr("✅ есть доступ (режим «Все»)", lang)
    if access == ACCESS_BLOCKED:
        return tr("⛔ заблокирован", lang)
    if access == ACCESS_PENDING:
        return tr("⏳ ждёт решения", lang)
    if access == ACCESS_DISABLED:
        return tr("🔕 треды выключены", lang)
    if mode == "admin":
        return tr("🚫 нет доступа (режим «Только админ»)", lang)
    return tr("🚫 нет доступа", lang)


def default_hint(service: ThreadService, lang: str) -> str:
    """What "by default" means under the current access mode."""
    mode = service.access_mode
    if mode == "all":
        return tr(
            "Режим «Все»: по умолчанию доступ есть у всех. «Разрешён» сохранит доступ, "
            "если переключить режим на «По списку».",
            lang,
        )
    if mode == "allowlist":
        if service.accepts_requests:
            return tr("Режим «По списку»: по умолчанию доступа нет, пользователь может его запросить.", lang)
        return tr("Режим «По списку»: по умолчанию доступа нет.", lang)
    return tr(
        "Режим «Только админ»: доступ есть только у админа, статусы начнут действовать "
        "после смены режима.",
        lang,
    )
