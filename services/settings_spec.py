"""
Building blocks of the settings registry: value kinds, ``Section`` and ``SettingSpec``.

Kept apart from ``services.settings_service`` so plugins (``plugins/``) can
declare their settings without importing the service, which itself collects
the plugins' settings into the registry.
"""
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple


# Value kinds
KIND_BOOL = "bool"
KIND_INT = "int"
KIND_FLOAT = "float"
KIND_CHOICE = "choice"
KIND_STR = "str"
KIND_URL = "url"
KIND_LIST = "list"
KIND_SECRET = "secret"
KIND_TEXT = "text"


@dataclass(frozen=True)
class Section:
    """Group of settings shown on one screen."""
    id: str
    title: str
    description: str = ""
    # Key of the setting shown under the title in the Mini App list; "" = the first one
    primary: str = ""
    # Section of a plugin: listed on the "Plugins" screen instead of the main menu
    plugin: bool = False


@dataclass(frozen=True)
class SettingSpec:
    """Description of one runtime setting."""
    key: str
    label: str
    section: str
    kind: str
    getter: Callable[[Any], Any]
    setter: Callable[[Any, Any], None]
    help: str = ""
    unit: str = ""
    presets: Tuple[Any, ...] = ()
    choices: Tuple[Tuple[str, str], ...] = ()
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    # Sensitive settings are edited only in the private chat / Mini App
    sensitive: bool = False
    # Can be overridden for a single group (see SettingsService chat_id arguments)
    per_group: bool = False
    # Can be overridden in the threads profile (chat_id=THREADS_SCOPE)
    per_thread: bool = False
    # Can be overridden in the Guest Mode profile (chat_id=GUEST_SCOPE)
    per_guest: bool = False
    # Str / text settings: an empty value ("") is allowed and shown with this
    # label (e.g. "as the main model"). Int / float settings: the empty value
    # is None ("as in answers"), so 0 stays a normal number.
    empty_label: str = ""
    # Int settings only: 0 means "auto" = the recommended value (see ``recommend``)
    auto: bool = False
    # Recommended value computed from other settings: recommend(get, lang) ->
    # (value, explanation) or None; get(key) reads a value in the same scope
    recommend: Optional[Callable[[Callable[[str], Any], str], Optional[Tuple[Any, str]]]] = None
    # Choice settings only: labels are shown as is, not translated (language names)
    native_choices: bool = False
    # Str and text settings: validator(text) -> normalized text, raises LocalizedError.
    # For str it runs instead of the generic length / whitespace checks, for text
    # after the length check.
    validator: Optional[Callable[[str], str]] = None

    @property
    def allows_text_input(self) -> bool:
        return self.kind not in (KIND_BOOL, KIND_CHOICE)
