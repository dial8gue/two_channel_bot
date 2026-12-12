"""
Interface language of the admin panel, the group panel and the Mini App.

Russian text in the code is the source string and the lookup key; English
translations live in utils/i18n_en.py (gettext-style). A missing translation
falls back to the Russian source, and tests/unit/test_i18n.py checks that
every source string used in the UI has a translation.

The language is chosen by the ``ui_language`` setting: ``ru``, ``en`` or
``auto`` (follow the Telegram language of the admin).
"""
from typing import Any, Optional

from utils.i18n_en import EN


LANG_RU = "ru"
LANG_EN = "en"
LANG_AUTO = "auto"
UI_LANGUAGES = (LANG_RU, LANG_EN)
UI_LANGUAGE_KEY = "ui_language"

_TRANSLATIONS = {LANG_EN: EN}


def resolve_lang(setting: Any, language_code: Any = None) -> str:
    """
    Effective language: the explicit setting, or for ``auto`` the Telegram
    language of the user (Russian when unknown, English for other languages).
    """
    if setting in UI_LANGUAGES:
        return setting
    code = language_code.strip().lower() if isinstance(language_code, str) else ""
    if not code or code.startswith(LANG_RU):
        return LANG_RU
    return LANG_EN


def ui_language_setting(settings_service: Any) -> str:
    """Saved ``ui_language`` value; ``auto`` when unavailable (tests, mocks)."""
    if settings_service is None:
        return LANG_AUTO
    try:
        value = settings_service.get(UI_LANGUAGE_KEY)
    except Exception:
        return LANG_AUTO
    return value if isinstance(value, str) else LANG_AUTO


def lang_for(settings_service: Any, user: Any = None, language_code: Optional[str] = None) -> str:
    """Language for a user (aiogram User / WebAppUser) under the current setting."""
    if language_code is None and user is not None:
        language_code = getattr(user, "language_code", None)
    return resolve_lang(ui_language_setting(settings_service), language_code)


def tr(text: str, lang: Optional[str], **params: Any) -> str:
    """Translate a Russian source string and fill ``{name}`` placeholders."""
    table = _TRANSLATIONS.get(lang or LANG_RU)
    if table is not None:
        text = table.get(text, text)
    return text.format(**params) if params else text


def messages(lang: str) -> dict:
    """Translation table for the Mini App frontend (empty for Russian)."""
    return dict(_TRANSLATIONS.get(lang, {}))


class LocalizedError(ValueError):
    """
    ValueError whose message can be shown in the admin's language.

    ``str(error)`` is the Russian text, so existing callers keep working;
    UI code uses ``error_text`` to translate it.
    """

    def __init__(self, template: str, **params: Any):
        self.template = template
        self.params = params
        super().__init__(template.format(**params) if params else template)


def error_text(error: BaseException, lang: Optional[str]) -> str:
    """Message of an exception in the given language."""
    if isinstance(error, LocalizedError):
        return tr(error.template, lang, **error.params)
    return str(error)
