"""
Registry of runtime-configurable bot settings.

Every setting is described once by a ``SettingSpec``: its DB key, type,
validation limits, presets for the admin UI and how to read / apply the value
to the live objects (OpenAI client, services, config). ``SettingsService``
uses the registry to load saved values at startup, change values from the
admin panel and Mini App, and reset them back to the ``.env`` defaults.

Adding a new setting means adding one ``SettingSpec`` to ``SETTINGS``.
"""
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from config.settings import Config


logger = logging.getLogger(__name__)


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

# Words meaning "no value" for url / list settings
_EMPTY_WORDS = {"", "-", "default", "none", "reset", "нет"}
_TRUE_WORDS = {"1", "true", "on", "yes", "да", "вкл"}
_FALSE_WORDS = {"0", "false", "off", "no", "нет", "выкл"}

MAX_STR_LENGTH = 200
MAX_PERSONA_LENGTH = 2000


@dataclass
class SettingsTargets:
    """Live objects that settings are applied to."""
    openai_client: Any
    analysis_service: Any
    message_service: Any
    config: Config


@dataclass(frozen=True)
class Section:
    """Group of settings shown on one screen."""
    id: str
    title: str
    description: str = ""


@dataclass(frozen=True)
class SettingSpec:
    """Description of one runtime setting."""
    key: str
    label: str
    section: str
    kind: str
    getter: Callable[[SettingsTargets], Any]
    setter: Callable[[SettingsTargets, Any], None]
    help: str = ""
    unit: str = ""
    presets: Tuple[Any, ...] = ()
    choices: Tuple[Tuple[str, str], ...] = ()
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    # Sensitive settings are edited only in the private chat / Mini App
    sensitive: bool = False

    @property
    def allows_text_input(self) -> bool:
        return self.kind not in (KIND_BOOL, KIND_CHOICE)


SECTIONS: List[Section] = [
    Section("models", "🧠 Модели", "Какие модели использует бот."),
    Section("connection", "🔌 Подключение", "API-ключ, endpoint и провайдеры OpenRouter."),
    Section("analysis", "📝 Анализ", "Параметры /analyze и /anal."),
    Section("ask", "💬 Ответы /ask", "Параметры ответов на вопросы и упоминания."),
    Section("vision", "🖼 Vision", "Распознавание картинок, стикеров и GIF."),
    Section("web", "🌐 Web Search", "Поиск в интернете через OpenRouter."),
    Section("guest", "👤 Guest Mode", "Ответы в чатах, где бота нет."),
    Section("persona", "🎭 Персона", "Роль и стиль бота в системных промптах."),
    Section("data", "🗄 Данные", "Сбор и хранение сообщений."),
]

_REASONING_CHOICES = (
    ("default", "default"),
    ("none", "none"),
    ("minimal", "minimal"),
    ("low", "low"),
    ("medium", "medium"),
    ("high", "high"),
    ("xhigh", "xhigh"),
    ("max", "max"),
)
_REASONING_HELP = (
    "default — параметр не передаётся, none — без рассуждений. "
    "Набор уровней зависит от модели: если API вернёт ошибку, верни default."
)
_TEMPERATURE_HELP = "0.3 — сдержанно, 0.8 — стандартно, 1.1 — смелее, от 1.4 — риск бреда."


def _set_attr(obj_name: str, attr: str) -> Callable[[SettingsTargets, Any], None]:
    def setter(t: SettingsTargets, value: Any) -> None:
        setattr(getattr(t, obj_name), attr, value)
    return setter


def _set_analysis_period(t: SettingsTargets, value: int) -> None:
    t.config.analysis_period_hours = value
    t.analysis_service.analysis_period_hours = value


def _base_url_value(t: SettingsTargets) -> str:
    value = t.openai_client.get_base_url()
    return "" if value == "default" else value


SETTINGS: List[SettingSpec] = [
    # --- Models ---
    SettingSpec(
        key="openai_model", label="Основная модель", section="models", kind=KIND_STR,
        getter=lambda t: t.openai_client.get_model(),
        setter=lambda t, v: t.openai_client.set_model(v),
        help="Модель для /analyze, /anal и ответов /ask.",
    ),
    SettingSpec(
        key="classifier_model", label="Классификатор /ask", section="models", kind=KIND_STR,
        getter=lambda t: t.openai_client.get_classifier_model(),
        setter=lambda t, v: t.openai_client.set_classifier_model(v),
        help="Решает, нужен ли вопросу контекст чата. Подойдёт быстрая и дешёвая модель.",
    ),
    SettingSpec(
        key="vision_model", label="Vision-модель", section="models", kind=KIND_STR,
        getter=lambda t: t.openai_client.get_vision_model(),
        setter=lambda t, v: t.openai_client.set_vision_model(v),
        help="Описывает картинки, стикеры и GIF.",
    ),
    # --- Connection ---
    SettingSpec(
        key="openai_api_key", label="API-ключ", section="connection", kind=KIND_SECRET,
        getter=lambda t: t.openai_client.get_api_key(),
        setter=lambda t, v: t.openai_client.set_api_key(v),
        help="Сообщение с ключом бот удалит сразу после сохранения.",
        sensitive=True,
    ),
    SettingSpec(
        key="openai_base_url", label="Base URL", section="connection", kind=KIND_URL,
        getter=_base_url_value,
        setter=lambda t, v: t.openai_client.set_base_url(v or None),
        help="Endpoint OpenAI-совместимого API. Пустое значение — стандартный OpenAI.",
        presets=("https://openrouter.ai/api/v1", "https://api.openai.com/v1"),
        sensitive=True,
    ),
    SettingSpec(
        key="openrouter_providers", label="Провайдеры", section="connection", kind=KIND_LIST,
        getter=lambda t: t.openai_client.get_providers(),
        setter=lambda t, v: t.openai_client.set_providers(v),
        help="Список провайдеров OpenRouter через запятую (provider.only). "
             "Действует только на основную модель.",
        presets=((),),
    ),
    # --- Analysis ---
    SettingSpec(
        key="analysis_period_hours", label="Период анализа", section="analysis", kind=KIND_INT,
        getter=lambda t: t.config.analysis_period_hours,
        setter=_set_analysis_period,
        help="Сколько часов истории берёт /analyze по умолчанию.",
        unit="ч", presets=(6, 12, 24, 48), min_value=1, max_value=24 * 30,
    ),
    SettingSpec(
        key="max_tokens", label="max_tokens", section="analysis", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_max_tokens(),
        setter=lambda t, v: t.openai_client.set_max_tokens(v),
        help="Лимит токенов ответа при анализе.",
        presets=(2000, 4000, 8000), min_value=1, max_value=200_000,
    ),
    SettingSpec(
        key="temperature", label="temperature", section="analysis", kind=KIND_FLOAT,
        getter=lambda t: t.openai_client.get_temperature(),
        setter=lambda t, v: t.openai_client.set_temperature(v),
        help=_TEMPERATURE_HELP,
        presets=(0.3, 0.7, 0.8, 1.0, 1.2), min_value=0.0, max_value=2.0,
    ),
    SettingSpec(
        key="reasoning_effort", label="reasoning", section="analysis", kind=KIND_CHOICE,
        getter=lambda t: t.openai_client.get_reasoning_effort() or "default",
        setter=lambda t, v: t.openai_client.set_reasoning_effort(v),
        help=_REASONING_HELP, choices=_REASONING_CHOICES,
    ),
    # --- /ask answers ---
    SettingSpec(
        key="inline_max_tokens", label="max_tokens", section="ask", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_inline_max_tokens(),
        setter=lambda t, v: t.openai_client.set_inline_max_tokens(v),
        help="Лимит токенов ответа. Reasoning-моделям нужен запас.",
        presets=(500, 1000, 2000, 4000), min_value=1, max_value=200_000,
    ),
    SettingSpec(
        key="inline_temperature", label="temperature", section="ask", kind=KIND_FLOAT,
        getter=lambda t: t.openai_client.get_inline_temperature(),
        setter=lambda t, v: t.openai_client.set_inline_temperature(v),
        help=_TEMPERATURE_HELP,
        presets=(0.3, 0.7, 0.8, 1.0, 1.2), min_value=0.0, max_value=2.0,
    ),
    SettingSpec(
        key="inline_reasoning_effort", label="reasoning", section="ask", kind=KIND_CHOICE,
        getter=lambda t: t.openai_client.get_inline_reasoning_effort() or "default",
        setter=lambda t, v: t.openai_client.set_inline_reasoning_effort(v),
        help=_REASONING_HELP, choices=_REASONING_CHOICES,
    ),
    SettingSpec(
        key="inline_context_messages", label="Контекст", section="ask", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_inline_context_messages(),
        setter=lambda t, v: t.openai_client.set_inline_context_messages(v),
        help="Сколько сообщений брать до и после цитаты (без цитаты — последние N).",
        unit="сообщ.", presets=(5, 10, 20, 30), min_value=1, max_value=500,
    ),
    SettingSpec(
        key="inline_debounce_seconds", label="Антиспам", section="ask", kind=KIND_INT,
        getter=lambda t: t.analysis_service.inline_debounce_seconds,
        setter=_set_attr("analysis_service", "inline_debounce_seconds"),
        help="Пауза между вопросами одного пользователя.",
        unit="сек", presets=(30, 60, 600, 3600), min_value=1, max_value=7 * 24 * 3600,
    ),
    # --- Vision ---
    SettingSpec(
        key="vision_enabled", label="Распознавание", section="vision", kind=KIND_BOOL,
        getter=lambda t: bool(t.openai_client.vision_enabled),
        setter=_set_attr("openai_client", "vision_enabled"),
        help="Описывать картинки, стикеры и GIF для анализа и ответов.",
    ),
    SettingSpec(
        key="vision_max_tokens", label="max_tokens", section="vision", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_vision_max_tokens(),
        setter=lambda t, v: t.openai_client.set_vision_max_tokens(v),
        help="Лимит токенов на одно описание.",
        presets=(1000, 2000, 4000), min_value=1, max_value=100_000,
    ),
    # --- Web Search ---
    SettingSpec(
        key="web_search_enabled", label="Web Search", section="web", kind=KIND_BOOL,
        getter=lambda t: t.openai_client.get_web_search_enabled(),
        setter=lambda t, v: t.openai_client.set_web_search_enabled(v),
        help="Работает только через OpenRouter (Base URL https://openrouter.ai/api/v1).",
    ),
    SettingSpec(
        key="web_search_engine", label="Движок", section="web", kind=KIND_CHOICE,
        getter=lambda t: t.openai_client.get_web_search_engine(),
        setter=lambda t, v: t.openai_client.set_web_search_engine(v),
        help="exa — универсальный, native — поиск провайдера, auto — native, если есть. "
             "firecrawl требует BYOK.",
        choices=(("auto", "auto"), ("exa", "exa"), ("native", "native"),
                 ("firecrawl", "firecrawl"), ("parallel", "parallel")),
    ),
    SettingSpec(
        key="web_search_max_results", label="Результатов на поиск", section="web", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_web_search_max_results(),
        setter=lambda t, v: t.openai_client.set_web_search_max_results(v),
        help="Сколько результатов возвращает один поиск.",
        presets=(3, 5, 10), min_value=1, max_value=25,
    ),
    SettingSpec(
        key="web_search_max_total_results", label="Результатов всего", section="web",
        kind=KIND_INT,
        getter=lambda t: t.openai_client.get_web_search_max_total_results(),
        setter=lambda t, v: t.openai_client.set_web_search_max_total_results(v),
        help="Потолок результатов на один вопрос (защита от агентских петель).",
        presets=(3, 5, 10), min_value=1, max_value=100,
    ),
    SettingSpec(
        key="web_search_context_size", label="Размер фрагмента", section="web", kind=KIND_CHOICE,
        getter=lambda t: t.openai_client.get_web_search_context_size(),
        setter=lambda t, v: t.openai_client.set_web_search_context_size(v),
        help="Сколько текста из каждого результата попадает в промпт. low — дешевле всего.",
        choices=(("low", "low"), ("medium", "medium"), ("high", "high")),
    ),
    # --- Guest Mode ---
    SettingSpec(
        key="guest_mode_enabled", label="Guest Mode", section="guest", kind=KIND_BOOL,
        getter=lambda t: bool(t.config.guest_mode_enabled),
        setter=_set_attr("config", "guest_mode_enabled"),
        help="Guest Mode должен быть включён и в @BotFather, иначе Telegram "
             "не присылает гостевые запросы.",
    ),
    SettingSpec(
        key="guest_debounce_seconds", label="Антиспам", section="guest", kind=KIND_INT,
        getter=lambda t: t.config.guest_debounce_seconds,
        setter=_set_attr("config", "guest_debounce_seconds"),
        help="Пауза между гостевыми ответами одному пользователю.",
        unit="сек", presets=(30, 60, 300), min_value=1, max_value=24 * 3600,
    ),
    # --- Persona ---
    SettingSpec(
        key="persona", label="Персона", section="persona", kind=KIND_TEXT,
        getter=lambda t: t.openai_client.get_persona(),
        setter=lambda t, v: t.openai_client.set_persona(v),
        help="Кто бот, как шутит, насколько дерзок, что запрещено. "
             "Правила формата и длины ответов остаются прежними.",
    ),
    # --- Data ---
    SettingSpec(
        key="collection_enabled", label="Сбор сообщений", section="data", kind=KIND_BOOL,
        getter=lambda t: bool(t.config.collection_enabled),
        setter=_set_attr("config", "collection_enabled"),
        help="Сохранять ли новые сообщения групп в базу.",
    ),
    SettingSpec(
        key="storage_period_hours", label="Хранение", section="data", kind=KIND_INT,
        getter=lambda t: t.message_service.storage_period_hours,
        setter=_set_attr("message_service", "storage_period_hours"),
        help="Сообщения старше этого срока удаляются при очистке.",
        unit="ч", presets=(72, 168, 336, 720), min_value=1, max_value=24 * 365,
    ),
]

SETTINGS_BY_KEY: Dict[str, SettingSpec] = {spec.key: spec for spec in SETTINGS}
SECTIONS_BY_ID: Dict[str, Section] = {section.id: section for section in SECTIONS}


def get_spec(key: str) -> SettingSpec:
    """Return the spec for ``key`` or raise KeyError."""
    return SETTINGS_BY_KEY[key]


def section_specs(section_id: str) -> List[SettingSpec]:
    """Settings that belong to a section, in registry order."""
    return [spec for spec in SETTINGS if spec.section == section_id]


# ---------------------------------------------------------------------- #
# Parsing, validation, (de)serialization                                 #
# ---------------------------------------------------------------------- #

def _format_number(value: float) -> str:
    return f"{value:g}"


def coerce(spec: SettingSpec, value: Any) -> Any:
    """
    Convert ``value`` (typed or raw text) to the setting type and validate it.

    Raises:
        ValueError: with a message suitable for the admin.
    """
    kind = spec.kind
    if kind == KIND_BOOL:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in _TRUE_WORDS:
            return True
        if text in _FALSE_WORDS:
            return False
        raise ValueError("Нужно значение вкл или выкл.")

    if kind in (KIND_INT, KIND_FLOAT):
        error = "Нужно целое число." if kind == KIND_INT else "Нужно число, например 0.8."
        if isinstance(value, bool):
            raise ValueError(error)
        try:
            if kind == KIND_FLOAT:
                number = float(str(value).strip().replace(",", "."))
            elif isinstance(value, int):
                number = value
            elif isinstance(value, float):
                if not value.is_integer():
                    raise ValueError(error)
                number = int(value)
            else:
                number = int(str(value).strip())
        except (TypeError, ValueError):
            raise ValueError(error)
        if spec.min_value is not None and number < spec.min_value:
            raise ValueError(f"Минимум: {_format_number(spec.min_value)}.")
        if spec.max_value is not None and number > spec.max_value:
            raise ValueError(f"Максимум: {_format_number(spec.max_value)}.")
        return number

    if kind == KIND_CHOICE:
        text = str(value).strip().lower()
        allowed = [choice for choice, _ in spec.choices]
        if text not in allowed:
            raise ValueError("Допустимые значения: " + ", ".join(allowed) + ".")
        return text

    if kind == KIND_URL:
        text = str(value or "").strip()
        if text.lower() in _EMPTY_WORDS:
            return ""
        if not (text.startswith("http://") or text.startswith("https://")):
            raise ValueError("URL должен начинаться с http:// или https://.")
        if len(text) > MAX_STR_LENGTH or any(ch.isspace() for ch in text):
            raise ValueError("Некорректный URL.")
        return text.rstrip("/")

    if kind == KIND_LIST:
        if isinstance(value, (list, tuple)):
            items = [str(item).strip() for item in value if str(item).strip()]
        else:
            text = str(value or "").strip()
            items = [] if text.lower() in _EMPTY_WORDS else Config.parse_providers(text)
        unique: List[str] = []
        for item in items:
            if item not in unique:
                unique.append(item)
        return unique

    text = str(value or "").strip()
    if not text:
        raise ValueError("Значение не может быть пустым.")
    if kind in (KIND_STR, KIND_SECRET):
        if len(text) > MAX_STR_LENGTH:
            raise ValueError(f"Слишком длинно, максимум {MAX_STR_LENGTH} символов.")
        if any(ch.isspace() for ch in text):
            raise ValueError("Значение не должно содержать пробелов.")
        return text
    if kind == KIND_TEXT:
        if len(text) > MAX_PERSONA_LENGTH:
            raise ValueError(
                f"Слишком длинно: {len(text)} символов, максимум {MAX_PERSONA_LENGTH}."
            )
        return text
    raise ValueError(f"Unknown setting kind: {kind}")


def to_db(spec: SettingSpec, value: Any) -> str:
    """Serialize a typed value for the config table."""
    if spec.kind == KIND_BOOL:
        return "true" if value else "false"
    if spec.kind == KIND_LIST:
        return ",".join(value)
    if spec.kind == KIND_FLOAT:
        return str(float(value))
    return str(value)


def from_db(spec: SettingSpec, raw: str) -> Any:
    """Parse a stored value; raises ValueError for invalid data."""
    if spec.kind == KIND_BOOL:
        return raw.strip().lower() == "true"
    if spec.kind == KIND_LIST:
        return [item for item in raw.split(",") if item]
    return coerce(spec, raw)


def display_value(spec: SettingSpec, value: Any) -> str:
    """Human-readable value for the admin UI (plain text)."""
    kind = spec.kind
    if kind == KIND_BOOL:
        return "вкл" if value else "выкл"
    if kind == KIND_SECRET:
        from openai_client.client import OpenAIClient
        return OpenAIClient.mask_api_key(value)
    if kind == KIND_URL:
        return value or "стандартный OpenAI"
    if kind == KIND_LIST:
        return ", ".join(value) if value else "без ограничений"
    if kind == KIND_FLOAT:
        return _format_number(float(value))
    if kind == KIND_TEXT:
        return f"{len(value or '')} симв."
    text = str(value)
    return f"{text} {spec.unit}" if spec.unit else text


# ---------------------------------------------------------------------- #
# Service                                                                #
# ---------------------------------------------------------------------- #

class SettingsService:
    """Reads, changes and persists runtime settings described in ``SETTINGS``."""

    def __init__(self, config_repository, targets: SettingsTargets):
        self.config_repository = config_repository
        self.targets = targets
        # Values before any DB override: the .env / code defaults
        self._defaults: Dict[str, Any] = {
            spec.key: spec.getter(targets) for spec in SETTINGS
        }
        # Keys that have a saved value in the DB
        self._overridden: set = set()

    async def load_all(self) -> None:
        """Apply values saved in the DB on top of the .env defaults."""
        for spec in SETTINGS:
            try:
                raw = await self.config_repository.get(spec.key)
            except Exception as e:
                logger.error(f"Failed to read setting '{spec.key}': {e}", exc_info=True)
                continue
            if raw is None:
                continue
            # Empty strings mean "reset" only for url and list settings
            if raw == "" and spec.kind not in (KIND_URL, KIND_LIST):
                continue
            try:
                value = from_db(spec, raw)
                spec.setter(self.targets, value)
            except (ValueError, TypeError) as e:
                logger.warning(f"Ignoring invalid saved {spec.key}: {e}")
                continue
            self._overridden.add(spec.key)
            shown = display_value(spec, value)
            logger.info(f"Loaded saved {spec.key} from database: {shown}")

    def get(self, key: str) -> Any:
        """Current live value."""
        spec = get_spec(key)
        return spec.getter(self.targets)

    def get_default(self, key: str) -> Any:
        """Value from .env / code defaults."""
        return self._defaults[key]

    def is_overridden(self, key: str) -> bool:
        """Whether the value is saved in the DB (set from the panel)."""
        return key in self._overridden

    def display(self, key: str) -> str:
        spec = get_spec(key)
        return display_value(spec, self.get(key))

    async def set(self, key: str, value: Any) -> Any:
        """
        Validate, apply and persist a new value.

        Returns the typed value. Raises ValueError for invalid input; nothing
        is saved in that case.
        """
        spec = get_spec(key)
        typed = coerce(spec, value)
        previous = spec.getter(self.targets)
        spec.setter(self.targets, typed)
        try:
            await self.config_repository.set(key=key, value=to_db(spec, typed))
        except Exception:
            # Keep live state consistent with the DB
            spec.setter(self.targets, previous)
            raise
        self._overridden.add(key)
        logger.info(
            "Setting changed",
            extra={"key": key, "value": display_value(spec, typed)},
        )
        return typed

    async def toggle(self, key: str) -> bool:
        """Flip a boolean setting and return the new value."""
        spec = get_spec(key)
        if spec.kind != KIND_BOOL:
            raise ValueError(f"{key} is not a boolean setting")
        return await self.set(key, not self.get(key))

    async def reset(self, key: str) -> Any:
        """Remove the saved value and go back to the .env default."""
        spec = get_spec(key)
        await self.config_repository.delete(key)
        default = self._defaults[key]
        spec.setter(self.targets, default)
        self._overridden.discard(key)
        logger.info("Setting reset to default", extra={"key": key})
        return default

    def describe(self, key: str) -> Dict[str, Any]:
        """All data the admin UI needs to show one setting."""
        spec = get_spec(key)
        value = self.get(key)
        default = self._defaults[key]
        return {
            "key": spec.key,
            "label": spec.label,
            "section": spec.section,
            "kind": spec.kind,
            "help": spec.help,
            "unit": spec.unit,
            # Never hand out secrets, only their masked form in "display"
            "value": None if spec.kind == KIND_SECRET else value,
            "display": display_value(spec, value),
            "default_display": display_value(spec, default),
            "overridden": self.is_overridden(key),
            "sensitive": spec.sensitive,
            "options": self.options(key),
            "text_input": spec.allows_text_input,
        }

    def options(self, key: str) -> List[Dict[str, Any]]:
        """Quick-pick values for the UI: choices or presets with the current one marked."""
        spec = get_spec(key)
        current = self.get(key)
        result: List[Dict[str, Any]] = []
        if spec.kind == KIND_CHOICE:
            pairs = list(spec.choices)
        elif spec.kind == KIND_BOOL:
            pairs = [(True, "вкл"), (False, "выкл")]
        else:
            pairs = [(preset, display_value(spec, list(preset) if spec.kind == KIND_LIST else preset))
                     for preset in spec.presets]
        for index, (value, text) in enumerate(pairs):
            normalized = list(value) if spec.kind == KIND_LIST else value
            result.append({
                "index": index,
                "value": normalized,
                "text": text,
                "current": normalized == current,
            })
        return result

    async def set_option(self, key: str, index: int) -> Any:
        """Apply the quick-pick option with the given index."""
        options = self.options(key)
        if not 0 <= index < len(options):
            raise ValueError("Неизвестный вариант.")
        return await self.set(key, options[index]["value"])
