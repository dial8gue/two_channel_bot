"""
Registry of runtime-configurable bot settings.

Every setting is described once by a ``SettingSpec``: its DB key, type,
validation limits, presets for the admin UI and how to read / apply the value
to the live objects (OpenAI client, services, config). ``SettingsService``
uses the registry to load saved values at startup, change values from the
admin panel and Mini App, and reset them back to the ``.env`` defaults.

Adding a new setting means adding one ``SettingSpec`` to ``SETTINGS``.
Settings marked ``per_group`` can also be overridden for a single group;
a group without an override uses the global value. ``per_thread`` and
``per_guest`` settings can be overridden in the threads and Guest Mode
profiles (stored like groups under THREADS_SCOPE / GUEST_SCOPE).
"""
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from config.settings import KNOWN_WEB_SEARCH_ENGINES, Config, normalize_web_search_engine
from openai_client.prompts import PROMPT_TEXT_PLACEHOLDERS
from services import summary_defaults
from services.settings_spec import (  # noqa: F401  (re-exported for the UI modules)
    KIND_BOOL, KIND_CHOICE, KIND_FLOAT, KIND_INT, KIND_LIST, KIND_SECRET, KIND_STR, KIND_TEXT,
    KIND_URL, Section, SettingSpec,
)
from utils.active_hours import normalize_active_hours
from utils.i18n import LANG_AUTO, LANG_RU, UI_LANGUAGE_KEY, LocalizedError, tr


logger = logging.getLogger(__name__)


# Words meaning "no value" for url / list settings
_EMPTY_WORDS = {"", "-", "default", "none", "reset", "нет"}
_TRUE_WORDS = {"1", "true", "on", "yes", "да", "вкл"}
_FALSE_WORDS = {"0", "false", "off", "no", "нет", "выкл"}

# Value and words of "auto" for settings with ``auto``
AUTO_VALUE = summary_defaults.AUTO
_AUTO_WORDS = {"0", "auto", "авто", "default"}

MAX_STR_LENGTH = 200
MAX_PERSONA_LENGTH = 3600


@dataclass
class SettingsTargets:
    """Live objects that settings are applied to."""
    openai_client: Any
    analysis_service: Any
    message_service: Any
    config: Config
    # Global values of plugin settings: {plugin id: {name: value}} (see plugins.base)
    plugins: Dict[str, Dict[str, Any]] = field(default_factory=dict)


SECTIONS: List[Section] = [
    Section("models", "🧠 Модели", "Какие модели использует бот."),
    Section("connection", "🔌 Подключение", "API-ключ, endpoint и провайдеры OpenRouter.",
            primary="openai_base_url"),
    Section("analysis", "📝 Анализ", "Параметры /analyze и /anal."),
    Section("ask", "💬 Ответы", "Параметры ответов на вопросы и упоминания.",
            primary="inline_context_messages"),
    Section("chat_memory", "📚 Память чата",
            "Резюме ранней переписки группы: при ответах бот помнит больше, чем окно контекста.",
            primary="chat_summary_enabled"),
    Section("initiative", "💭 Инициатива",
            "Бот сам пишет в группу в случайное время: отвечает на чьё-то сообщение или "
            "вставляет реплику по теме.",
            primary="initiative_enabled"),
    Section("vision", "🖼️ Vision", "Распознавание картинок, стикеров и GIF."),
    Section("web", "🌐 Web Search", "Поиск в интернете через OpenRouter."),
    Section("guest", "👤 Guest Mode", "Ответы в чатах, где бота нет."),
    Section("persona", "🎭 Персона и правила",
            "Роль, стиль и правила бота в системных промптах. Технические части промптов "
            "(формат лога, язык, упоминания) бот добавляет сам."),
    Section("new_groups", "🔐 Новые группы", "Что делать, когда бота добавляет в группу не админ."),
    Section("threads", "🧵 Треды", "Диалоги с ботом в темах личного чата: доступ, история и лимиты.",
            primary="threads_access"),
    Section("thread_memory", "🧾 Память тредов",
            "Резюме длинных диалогов в темах: старые сообщения сжимаются, модель получает "
            "резюме и последние сообщения.",
            primary="threads_summary_enabled"),
    Section("data", "🗄️ Данные", "Сбор и хранение сообщений."),
    Section("interface", "🌍 Язык", "Язык панели, Mini App и меню команд админа."),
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


def _cfg(t: SettingsTargets, attr: str) -> Any:
    """Config value; test configs may lack newer fields, then the class default is used."""
    return getattr(t.config, attr, getattr(Config, attr))


def _placeholder_validator(key: str) -> Optional[Callable[[str], str]]:
    """Validator of a prompt text that must keep the code's placeholders."""
    placeholders = PROMPT_TEXT_PLACEHOLDERS.get(key)
    if not placeholders:
        return None

    def validate(text: str) -> str:
        for placeholder in placeholders:
            if placeholder not in text:
                raise LocalizedError(
                    "В тексте должен остаться {placeholder}: туда бот подставляет число.",
                    placeholder=placeholder,
                )
        return text
    return validate


def _prompt_text_spec(key: str, label: str, help_text: str, section: str = "persona",
                      **scopes: bool) -> SettingSpec:
    """Editable prompt text (PROMPT_TEXT_DEFAULTS) stored on OpenAIClient."""
    return SettingSpec(
        key=key, label=label, section=section, kind=KIND_TEXT,
        getter=lambda t: t.openai_client.get_prompt_text(key),
        setter=lambda t, v: t.openai_client.set_prompt_text(key, v),
        help=help_text, validator=_placeholder_validator(key),
        **scopes,
    )


def _threads_sizes(get: Callable[[str], Any]) -> Tuple[int, int, int]:
    """(history, step, messages per compression) with auto values filled in."""
    history = int(get("threads_history_messages"))
    batch, max_messages = summary_defaults.resolve_threads(
        history, int(get("threads_summary_batch") or 0),
        int(get("threads_summary_max_messages") or 0),
    )
    return history, batch, max_messages


def _chat_sizes(get: Callable[[str], Any]) -> Tuple[int, int, int]:
    """(context, step, messages per update) with auto values filled in."""
    context = int(get("inline_context_messages"))
    batch, max_messages = summary_defaults.resolve_chat(
        context, int(get("chat_summary_batch") or 0), int(get("chat_summary_max_messages") or 0),
    )
    return context, batch, max_messages


def _recommend_threads_batch(get: Callable[[str], Any], lang: str) -> Tuple[int, str]:
    history, batch, _ = _threads_sizes(get)
    low, high = summary_defaults.threads_batch(history), summary_defaults.threads_batch(history * 2)
    return summary_defaults.threads_batch(history), tr(
        "При «Истории» {history} модель видит резюме и от {history} до {window} последних "
        "сообщений, сжатие — примерно раз в {turns} отв. Разумно от {low} до {high}: больше — "
        "реже сжатия и дольше работает кэш, но длиннее каждый запрос. Самый большой запрос — "
        "резюме и {window} сообщений, он должен помещаться в контекст модели.",
        lang, history=history, window=history + batch, turns=max(batch // 2, 1), low=low, high=high,
    )


def _recommend_chat_batch(get: Callable[[str], Any], lang: str) -> Tuple[int, str]:
    context, batch, _ = _chat_sizes(get)
    low, high = max(context, 10), max(context * 3, 30)
    return summary_defaults.chat_batch(context), tr(
        "При «Контексте» {context} вопрос без цитаты видит резюме и от {context} до {window} "
        "последних сообщений чата. Резюме обновляется при вопросе, если после него накопилось "
        "{window} сообщений. Разумно от {low} до {high}: больше — реже обновления, но длиннее "
        "каждый запрос.",
        lang, context=context, window=context + batch, low=low, high=high,
    )


def _recommend_max_messages(sizes, auto_value: Callable[[int], int]):
    def recommend(get: Callable[[str], Any], lang: str) -> Tuple[int, str]:
        _, batch, current = sizes(get)
        text = tr(
            "Обычное сжатие берёт около {batch} сообщений, запас нужен, когда их накопилось "
            "больше (первое включение, долгий перерыв). Меньше {minimum} — часть сообщений "
            "пропускается при каждом сжатии.",
            lang, batch=batch, minimum=batch + 2,
        )
        if current < batch + 2:
            text += " " + tr("⚠️ Сейчас значение меньше, сообщения теряются.", lang)
        return auto_value(batch), text
    return recommend


def _validate_active_hours(text: str) -> str:
    value = normalize_active_hours(text)
    if value is None:
        raise LocalizedError("Нужен диапазон часов, например 10-23 или 22-3.")
    return value


def _validate_timezone(text: str) -> str:
    import pytz
    try:
        return pytz.timezone(text).zone
    except pytz.exceptions.UnknownTimeZoneError:
        raise LocalizedError("Неизвестный часовой пояс. Пример: Europe/Moscow.")


def _validate_web_search_engine(text: str) -> str:
    value = normalize_web_search_engine(text)
    if value is None:
        raise LocalizedError(
            "Нужно имя движка латиницей без пробелов, например exa или perplexity."
        )
    return value


_MINUTES_MAX = 7 * 24 * 60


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
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="classifier_model", label="Классификатор /ask", section="models", kind=KIND_STR,
        getter=lambda t: t.openai_client.get_classifier_model(),
        setter=lambda t, v: t.openai_client.set_classifier_model(v),
        help="Решает, нужен ли вопросу контекст чата. Подойдёт быстрая и дешёвая модель.",
        per_group=True,
    ),
    SettingSpec(
        key="vision_model", label="Vision-модель", section="models", kind=KIND_STR,
        getter=lambda t: t.openai_client.get_vision_model(),
        setter=lambda t, v: t.openai_client.set_vision_model(v),
        help="Описывает картинки, стикеры и GIF.",
        per_group=True, per_thread=True, per_guest=True,
    ),
    # --- Connection ---
    SettingSpec(
        key="openai_api_key", label="API-ключ", section="connection", kind=KIND_SECRET,
        getter=lambda t: t.openai_client.get_api_key(),
        setter=lambda t, v: t.openai_client.set_api_key(v),
        help="Сообщение с ключом бот удалит сразу после сохранения.",
        sensitive=True,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="openai_base_url", label="Base URL", section="connection", kind=KIND_URL,
        getter=_base_url_value,
        setter=lambda t, v: t.openai_client.set_base_url(v or None),
        help="Endpoint OpenAI-совместимого API. Пустое значение — стандартный OpenAI.",
        presets=("https://openrouter.ai/api/v1", "https://api.openai.com/v1"),
        sensitive=True,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="openrouter_providers", label="Провайдеры", section="connection", kind=KIND_LIST,
        getter=lambda t: t.openai_client.get_providers(),
        setter=lambda t, v: t.openai_client.set_providers(v),
        help="Список провайдеров OpenRouter через запятую (provider.only). "
             "Действует только на основную модель.",
        presets=((),),
        per_group=True, per_thread=True, per_guest=True,
    ),
    # --- Analysis ---
    SettingSpec(
        key="analysis_period_hours", label="Период анализа", section="analysis", kind=KIND_INT,
        getter=lambda t: t.config.analysis_period_hours,
        setter=_set_analysis_period,
        help="Сколько часов истории берёт /analyze по умолчанию.",
        unit="ч", presets=(6, 12, 24, 48), min_value=1, max_value=24 * 30,
        per_group=True,
    ),
    SettingSpec(
        key="max_tokens", label="max_tokens", section="analysis", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_max_tokens(),
        setter=lambda t, v: t.openai_client.set_max_tokens(v),
        help="Лимит токенов ответа при анализе.",
        presets=(2000, 4000, 8000), min_value=1, max_value=200_000,
        per_group=True,
    ),
    SettingSpec(
        key="temperature", label="temperature", section="analysis", kind=KIND_FLOAT,
        getter=lambda t: t.openai_client.get_temperature(),
        setter=lambda t, v: t.openai_client.set_temperature(v),
        help=_TEMPERATURE_HELP,
        presets=(0.3, 0.7, 0.8, 1.0, 1.2), min_value=0.0, max_value=2.0,
        per_group=True,
    ),
    SettingSpec(
        key="reasoning_effort", label="reasoning", section="analysis", kind=KIND_CHOICE,
        getter=lambda t: t.openai_client.get_reasoning_effort() or "default",
        setter=lambda t, v: t.openai_client.set_reasoning_effort(v),
        help=_REASONING_HELP, choices=_REASONING_CHOICES,
        per_group=True,
    ),
    # --- /ask answers ---
    SettingSpec(
        key="inline_max_tokens", label="max_tokens", section="ask", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_inline_max_tokens(),
        setter=lambda t, v: t.openai_client.set_inline_max_tokens(v),
        help="Лимит токенов ответа. Reasoning-моделям нужен запас.",
        presets=(500, 1000, 2000, 4000), min_value=1, max_value=200_000,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="inline_temperature", label="temperature", section="ask", kind=KIND_FLOAT,
        getter=lambda t: t.openai_client.get_inline_temperature(),
        setter=lambda t, v: t.openai_client.set_inline_temperature(v),
        help=_TEMPERATURE_HELP,
        presets=(0.3, 0.7, 0.8, 1.0, 1.2), min_value=0.0, max_value=2.0,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="inline_reasoning_effort", label="reasoning", section="ask", kind=KIND_CHOICE,
        getter=lambda t: t.openai_client.get_inline_reasoning_effort() or "default",
        setter=lambda t, v: t.openai_client.set_inline_reasoning_effort(v),
        help=_REASONING_HELP, choices=_REASONING_CHOICES,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="inline_context_messages", label="Контекст", section="ask", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_inline_context_messages(),
        setter=lambda t, v: t.openai_client.set_inline_context_messages(v),
        help="Сколько сообщений брать до и после цитаты (без цитаты — последние N).",
        unit="сообщ.", presets=(5, 10, 20, 30), min_value=1, max_value=500,
        per_group=True,
    ),
    SettingSpec(
        key="inline_debounce_seconds", label="Антиспам", section="ask", kind=KIND_INT,
        getter=lambda t: t.analysis_service.inline_debounce_seconds,
        setter=_set_attr("analysis_service", "inline_debounce_seconds"),
        help="Пауза между вопросами одного пользователя.",
        unit="сек", presets=(30, 60, 600, 3600), min_value=1, max_value=7 * 24 * 3600,
        per_group=True,
    ),
    SettingSpec(
        key="inline_name_opening_every", label="Имя в начале", section="ask", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_name_opening_every(),
        setter=lambda t, v: t.openai_client.set_name_opening_every(v),
        help="Ответ может начаться с имени собеседника не чаще одного раза за N ответов "
             "бота в чате. 1 — без ограничений, 0 — никогда.",
        unit="ответов", presets=(0, 3, 5, 10), min_value=0, max_value=100,
        per_group=True,
    ),
    SettingSpec(
        key="inline_flame_limit", label="Лимит перепалки", section="ask", kind=KIND_INT,
        getter=lambda t: getattr(t.analysis_service, "inline_flame_limit", 0),
        setter=_set_attr("analysis_service", "inline_flame_limit"),
        help="Сколько раз бот отвечает одному участнику за окно перепалки. Дальше он "
             "молчит и ставит реакцию 🥱, пока окно не пройдёт. Админа не касается. "
             "0 — без лимита.",
        unit="ответов", presets=(0, 3, 5, 10), min_value=0, max_value=1000,
        per_group=True,
    ),
    SettingSpec(
        key="inline_flame_window_minutes", label="Окно перепалки", section="ask", kind=KIND_INT,
        getter=lambda t: getattr(t.analysis_service, "inline_flame_window_minutes", 10),
        setter=_set_attr("analysis_service", "inline_flame_window_minutes"),
        help="За какой период считаются ответы одному участнику для лимита перепалки.",
        unit="мин", presets=(5, 10, 15, 30, 60), min_value=1, max_value=24 * 60,
        per_group=True,
    ),
    # --- Chat memory ---
    SettingSpec(
        key="chat_summary_enabled", label="Резюме чата", section="chat_memory", kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "chat_summary_enabled")),
        setter=_set_attr("config", "chat_summary_enabled"),
        help="Сжимать раннюю переписку группы в резюме. Вопрос о чате получает резюме и все "
             "сообщения после него. Резюме обновляется только при вопросах о чате, на общие "
             "вопросы не тратится.",
        per_group=True,
    ),
    SettingSpec(
        key="chat_summary_model", label="Модель", section="chat_memory", kind=KIND_STR,
        getter=lambda t: _cfg(t, "chat_summary_model"),
        setter=_set_attr("config", "chat_summary_model"),
        help="Модель, которая пишет резюме. По умолчанию основная модель группы.",
        presets=("",), empty_label="как основная",
        per_group=True,
    ),
    SettingSpec(
        key="chat_summary_reasoning", label="reasoning", section="chat_memory", kind=KIND_CHOICE,
        getter=lambda t: _cfg(t, "chat_summary_reasoning"),
        setter=_set_attr("config", "chat_summary_reasoning"),
        help="Рассуждения модели при сжатии. none — дешевле и быстрее. " + _REASONING_HELP,
        choices=_REASONING_CHOICES,
        per_group=True,
    ),
    SettingSpec(
        key="chat_summary_max_tokens", label="Размер резюме", section="chat_memory", kind=KIND_INT,
        getter=lambda t: _cfg(t, "chat_summary_max_tokens"),
        setter=_set_attr("config", "chat_summary_max_tokens"),
        help="Примерный объём резюме. Оно уходит модели с каждым ответом о чате, "
             "поэтому больше — дороже каждый такой ответ.",
        unit="ток.", presets=(500, 1000, 1500, 3000), min_value=100, max_value=20_000,
        per_group=True,
    ),
    SettingSpec(
        key="chat_summary_batch", label="Шаг обновления", section="chat_memory", kind=KIND_INT,
        getter=lambda t: _cfg(t, "chat_summary_batch"),
        setter=_set_attr("config", "chat_summary_batch"),
        help="Между обновлениями вопрос без цитаты видит от «Контекста» до «Контекст» + шаг "
             "последних сообщений. Когда после резюме их накопится «Контекст» + шаг, всё, кроме "
             "последних «Контекста», сжимается в резюме.",
        unit="сообщ.", presets=(0, 10, 20, 30, 50),
        min_value=summary_defaults.CHAT_BATCH_LIMITS[0],
        max_value=summary_defaults.CHAT_BATCH_LIMITS[1],
        per_group=True, recommend=_recommend_chat_batch, auto=True,
    ),
    SettingSpec(
        key="chat_summary_max_messages", label="Сообщений за раз", section="chat_memory",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "chat_summary_max_messages"),
        setter=_set_attr("config", "chat_summary_max_messages"),
        help="Сколько сообщений одно обновление отправляет модели. Если накопилось больше "
             "(например, при первом включении), самые старые пропускаются.",
        unit="сообщ.", presets=(0, 100, 300, 500, 1000),
        min_value=summary_defaults.CHAT_MAX_MESSAGES_LIMITS[0],
        max_value=summary_defaults.CHAT_MAX_MESSAGES_LIMITS[1],
        per_group=True, auto=True,
        recommend=_recommend_max_messages(_chat_sizes, summary_defaults.chat_max_messages),
    ),
    _prompt_text_spec(
        "chat_summary_prompt", "Промпт резюме",
        "Что модель записывает в резюме чата и как. {words} — размер резюме в словах, "
        "его бот подставляет сам; не удаляй его.",
        section="chat_memory", per_group=True,
    ),
    # --- Initiative ---
    SettingSpec(
        key="initiative_enabled", label="Инициатива", section="initiative", kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "initiative_enabled")),
        setter=_set_attr("config", "initiative_enabled"),
        help="Писать в группу без вызова, в случайное время. Включается глобально или "
             "в настройках отдельной группы. Бот видит чат через базу, поэтому нужен "
             "сбор сообщений.",
        per_group=True,
    ),
    SettingSpec(
        key="initiative_mode", label="Режим", section="initiative", kind=KIND_CHOICE,
        getter=lambda t: _cfg(t, "initiative_mode"),
        setter=_set_attr("config", "initiative_mode"),
        help="Реплай — ответ на конкретное сообщение, сообщение — отдельная реплика по теме. "
             "Смешанный просит то одно, то другое по «Доле реплаев», но реплика, которая "
             "отвечает на одну фразу, всё равно уйдёт реплаем.",
        choices=(("mix", "Смешанный"), ("reply", "Только реплаи"), ("post", "Только сообщения")),
        per_group=True,
    ),
    SettingSpec(
        key="initiative_reply_share", label="Доля реплаев", section="initiative", kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_reply_share"),
        setter=_set_attr("config", "initiative_reply_share"),
        help="Для смешанного режима: как часто бот отвечает на конкретное сообщение, "
             "а не пишет отдельное.",
        unit="%", presets=(30, 50, 70, 90), min_value=0, max_value=100,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_interval_min", label="Интервал от", section="initiative", kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_interval_min"),
        setter=_set_attr("config", "initiative_interval_min"),
        help="Следующая попытка — через случайное время между «Интервал от» и «Интервал до».",
        unit="мин", presets=(15, 30, 60, 120), min_value=1, max_value=_MINUTES_MAX,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_interval_max", label="Интервал до", section="initiative", kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_interval_max"),
        setter=_set_attr("config", "initiative_interval_max"),
        help="Верхняя граница случайной паузы между попытками.",
        unit="мин", presets=(60, 120, 240, 480), min_value=1, max_value=_MINUTES_MAX,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_active_hours", label="Активные часы", section="initiative",
        kind=KIND_STR,
        getter=lambda t: _cfg(t, "initiative_active_hours"),
        setter=_set_attr("config", "initiative_active_hours"),
        help="Когда бот может писать, по часовому поясу группы: 10-23 — с 10:00 до 23:00, "
             "22-3 — через полночь, 0-24 — круглосуточно.",
        presets=("9-22", "10-23", "12-2", "0-24"), validator=_validate_active_hours,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_timezone", label="Часовой пояс", section="initiative", kind=KIND_STR,
        getter=lambda t: _cfg(t, "initiative_timezone"),
        setter=_set_attr("config", "initiative_timezone"),
        help="Для активных часов и суточного лимита. Название из базы IANA, "
             "например Europe/Moscow. Пусто — TIMEZONE бота.",
        presets=("", "Europe/Moscow", "UTC"), empty_label="как у бота",
        validator=_validate_timezone,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_daily_limit", label="В сутки", section="initiative", kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_daily_limit"),
        setter=_set_attr("config", "initiative_daily_limit"),
        help="Не больше стольких сообщений за сутки. 0 — без лимита.",
        unit="сообщ.", presets=(3, 5, 10, 0), min_value=0, max_value=1000,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_min_new_messages", label="Новых сообщений", section="initiative",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_min_new_messages"),
        setter=_set_attr("config", "initiative_min_new_messages"),
        help="Сколько сообщений людей должно появиться после прошлого сообщения бота. "
             "0 — не проверять.",
        unit="сообщ.", presets=(0, 5, 10, 20), min_value=0, max_value=1000,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_recent_window", label="Активность", section="initiative", kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_recent_window"),
        setter=_set_attr("config", "initiative_recent_window"),
        help="Писать по расписанию, только если кто-то писал за последние N минут. "
             "0 — не проверять. Для тихого чата удобнее «Оживлять тишину».",
        unit="мин", presets=(0, 15, 30, 60), min_value=0, max_value=_MINUTES_MAX,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_cooldown_after_bot", label="Пауза после бота", section="initiative",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_cooldown_after_bot"),
        setter=_set_attr("config", "initiative_cooldown_after_bot"),
        help="Пропустить попытку, если бот недавно писал сам или отвечал на вопрос. "
             "0 — не проверять.",
        unit="мин", presets=(0, 15, 30, 60), min_value=0, max_value=_MINUTES_MAX,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_context_messages", label="Контекст", section="initiative",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_context_messages"),
        setter=_set_attr("config", "initiative_context_messages"),
        help="Сколько последних сообщений чата видит модель.",
        unit="сообщ.", presets=(20, 50, 100), min_value=1, max_value=500,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_use_chat_summary", label="Резюме чата", section="initiative",
        kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "initiative_use_chat_summary")),
        setter=_set_attr("config", "initiative_use_chat_summary"),
        help="Добавлять резюме из «Памяти чата». Работает, когда память чата включена "
             "для группы.",
        per_group=True,
    ),
    SettingSpec(
        key="initiative_persona", label="Персона", section="initiative", kind=KIND_TEXT,
        getter=lambda t: t.openai_client.get_initiative_persona(),
        setter=lambda t, v: t.openai_client.set_initiative_persona(v),
        help="Характер и стиль сообщений, которые бот пишет сам. Пусто — основная персона.",
        empty_label="как основная",
        per_group=True,
    ),
    _prompt_text_spec(
        "initiative_rules", "Правила",
        "Задача и правила сообщений, которые бот пишет сам: длина, темы, повторы. "
        "Формат ответа модели (JSON), выбор действия и молчание бот добавляет сам.",
        section="initiative", per_group=True,
    ),
    SettingSpec(
        key="initiative_model", label="Модель", section="initiative", kind=KIND_STR,
        getter=lambda t: _cfg(t, "initiative_model"),
        setter=_set_attr("config", "initiative_model"),
        help="Модель для самостоятельных сообщений. По умолчанию основная модель группы.",
        presets=("",), empty_label="как основная",
        per_group=True,
    ),
    SettingSpec(
        key="initiative_max_tokens", label="max_tokens", section="initiative", kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_max_tokens"),
        setter=_set_attr("config", "initiative_max_tokens"),
        help="Лимит токенов ответа. По умолчанию как в «Ответах».",
        presets=(None, 500, 1000, 2000), min_value=1, max_value=200_000,
        empty_label="как в ответах",
        per_group=True,
    ),
    SettingSpec(
        key="initiative_temperature", label="temperature", section="initiative",
        kind=KIND_FLOAT,
        getter=lambda t: _cfg(t, "initiative_temperature"),
        setter=_set_attr("config", "initiative_temperature"),
        help=_TEMPERATURE_HELP + " По умолчанию как в «Ответах».",
        presets=(None, 0.8, 1.0, 1.2), min_value=0.0, max_value=2.0,
        empty_label="как в ответах",
        per_group=True,
    ),
    SettingSpec(
        key="initiative_allow_skip", label="Можно промолчать", section="initiative",
        kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "initiative_allow_skip")),
        setter=_set_attr("config", "initiative_allow_skip"),
        help="Модель может решить, что сказать нечего, и бот промолчит. "
             "Так меньше неуместных сообщений.",
        per_group=True,
    ),
    SettingSpec(
        key="initiative_min_score", label="Порог оценки", section="initiative", kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_min_score"),
        setter=_set_attr("config", "initiative_min_score"),
        help="Модель оценивает свою реплику от 1 до 10: насколько смешно и к месту. "
             "Бот пишет, только если оценка не ниже порога. Выше порог — реже сообщения. "
             "Работает вместе с «Можно промолчать». 0 — не проверять.",
        presets=(0, 5, 6, 7, 8), min_value=0, max_value=10,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_trigger", label="Когда писать", section="initiative", kind=KIND_CHOICE,
        getter=lambda t: _cfg(t, "initiative_trigger"),
        setter=_set_attr("config", "initiative_trigger"),
        help="По таймеру — в случайный момент между «Интервал от» и «Интервал до». "
             "По оживлению — интервал становится минимальной паузой, а после неё бот ждёт, "
             "пока чат оживится («Оживление: сообщений» за «Оживление: минут»).",
        choices=(("timer", "По таймеру"), ("activity", "По оживлению чата")),
        per_group=True,
    ),
    SettingSpec(
        key="initiative_revive_hours", label="Оживлять тишину", section="initiative",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_revive_hours"),
        setter=_set_attr("config", "initiative_revive_hours"),
        help="Если люди молчат столько часов, бот один раз пишет сам, чтобы оживить чат: "
             "подхватывает последнюю тему. Следующий раз — только после новых сообщений "
             "людей. Работает в активные часы и в пределах суточного лимита, при любом "
             "«Когда писать». 0 — не оживлять.",
        unit="ч", presets=(0, 3, 6, 12, 24), min_value=0, max_value=7 * 24,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_burst_messages", label="Оживление: сообщений", section="initiative",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_burst_messages"),
        setter=_set_attr("config", "initiative_burst_messages"),
        help="Для «По оживлению чата»: сколько сообщений людей должно появиться "
             "за «Оживление: минут».",
        unit="сообщ.", presets=(5, 8, 12, 20), min_value=1, max_value=500,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_burst_minutes", label="Оживление: минут", section="initiative",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_burst_minutes"),
        setter=_set_attr("config", "initiative_burst_minutes"),
        help="Для «По оживлению чата»: за какое время считать сообщения.",
        unit="мин", presets=(5, 10, 15, 30), min_value=1, max_value=24 * 60,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_reactions_per_day", label="Реакций в сутки", section="initiative",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "initiative_reactions_per_day"),
        setter=_set_attr("config", "initiative_reactions_per_day"),
        help="Эмодзи-реакции на чужие фразы сверх сообщений, по своему расписанию: "
             "равномерно в активные часы, только когда в чате кто-то писал за последние "
             "15 минут. Не тратят попытки сообщений, суточный лимит и «Паузу после бота», "
             "порог оценки к ним не применяется. 0 — без реакций.",
        presets=(0, 3, 5, 10), min_value=0, max_value=100,
        per_group=True,
    ),
    SettingSpec(
        key="initiative_excluded", label="Не трогать", section="initiative", kind=KIND_LIST,
        getter=lambda t: list(getattr(t.config, "initiative_excluded", None) or []),
        setter=_set_attr("config", "initiative_excluded"),
        help="Кому бот сам не отвечает, не ставит реакции и кого не упоминает: @username "
             "или числовой id через запятую. На вопросы этим людям бот отвечает как обычно.",
        presets=((),), empty_label="никого",
        per_group=True,
    ),
    # --- Vision ---
    SettingSpec(
        key="vision_enabled", label="Распознавание", section="vision", kind=KIND_BOOL,
        getter=lambda t: bool(t.openai_client.vision_enabled),
        setter=_set_attr("openai_client", "vision_enabled"),
        help="Описывать картинки, стикеры и GIF для анализа и ответов.",
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="vision_max_tokens", label="max_tokens", section="vision", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_vision_max_tokens(),
        setter=lambda t, v: t.openai_client.set_vision_max_tokens(v),
        help="Лимит токенов на одно описание.",
        presets=(1000, 2000, 4000), min_value=1, max_value=100_000,
        per_group=True, per_thread=True, per_guest=True,
    ),
    # --- Web Search ---
    SettingSpec(
        key="web_search_enabled", label="Web Search", section="web", kind=KIND_BOOL,
        getter=lambda t: t.openai_client.get_web_search_enabled(),
        setter=lambda t, v: t.openai_client.set_web_search_enabled(v),
        help="Работает только через OpenRouter (Base URL https://openrouter.ai/api/v1).",
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="web_search_engine", label="Движок", section="web", kind=KIND_STR,
        getter=lambda t: t.openai_client.get_web_search_engine(),
        setter=lambda t, v: t.openai_client.set_web_search_engine(v),
        help="exa — универсальный, native — поиск провайдера, auto — native, если есть, "
             "perplexity — Perplexity Search ($0.005 за запрос). firecrawl требует BYOK. "
             "Можно ввести своё имя движка OpenRouter.",
        presets=KNOWN_WEB_SEARCH_ENGINES, validator=_validate_web_search_engine,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="web_search_max_results", label="Результатов на поиск", section="web", kind=KIND_INT,
        getter=lambda t: t.openai_client.get_web_search_max_results(),
        setter=lambda t, v: t.openai_client.set_web_search_max_results(v),
        help="Сколько результатов возвращает один поиск.",
        presets=(3, 5, 10), min_value=1, max_value=25,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="web_search_max_total_results", label="Результатов всего", section="web",
        kind=KIND_INT,
        getter=lambda t: t.openai_client.get_web_search_max_total_results(),
        setter=lambda t, v: t.openai_client.set_web_search_max_total_results(v),
        help="Потолок результатов на один вопрос (защита от агентских петель).",
        presets=(3, 5, 10), min_value=1, max_value=100,
        per_group=True, per_thread=True, per_guest=True,
    ),
    SettingSpec(
        key="web_search_context_size", label="Размер фрагмента", section="web", kind=KIND_CHOICE,
        getter=lambda t: t.openai_client.get_web_search_context_size(),
        setter=lambda t, v: t.openai_client.set_web_search_context_size(v),
        help="Сколько текста из каждого результата попадает в промпт. low — дешевле всего.",
        choices=(("low", "low"), ("medium", "medium"), ("high", "high")),
        per_group=True, per_thread=True, per_guest=True,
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
        key="persona", label="Основная", section="persona", kind=KIND_TEXT,
        getter=lambda t: t.openai_client.get_persona(),
        setter=lambda t, v: t.openai_client.set_persona(v),
        help="Характер и стиль бота в ответах на вопросы и в тредах. "
             "Длина и правила ответов задаются отдельно.",
        per_group=True, per_thread=True, per_guest=True,
    ),
    _prompt_text_spec(
        "answer_rules", "Правила ответов в группе",
        "Задача и правила ответов на вопросы, упоминания и реплаи в группе: длина, "
        "поведение в перепалке, повторы, начало ответа. Идут после основной персоны.",
        per_group=True,
    ),
    SettingSpec(
        key="analysis_persona", label="Для анализа", section="persona", kind=KIND_TEXT,
        getter=lambda t: t.openai_client.get_analysis_persona(),
        setter=lambda t, v: t.openai_client.set_analysis_persona(v),
        help="Характер и стиль сводок /analyze. Структура сводки задаётся отдельно.",
        per_group=True,
    ),
    _prompt_text_spec(
        "analysis_format", "Формат сводки",
        "Структура сводки /analyze: разделы, число тем, вайб-чек. Заголовки разделов "
        "выделяй *жирным*, как в тексте по умолчанию: бот отправляет сводку с Markdown.",
        per_group=True,
    ),
    SettingSpec(
        key="simple_persona", label="Для общих вопросов", section="persona", kind=KIND_TEXT,
        getter=lambda t: t.openai_client.get_simple_persona(),
        setter=lambda t, v: t.openai_client.set_simple_persona(v),
        help="Ответы на вопросы без контекста чата: общие вопросы в группах, "
             "личка и Guest Mode. Пусто — как основная персона.",
        empty_label="как основная",
        per_group=True,
    ),
    _prompt_text_spec(
        "simple_rules", "Правила общих вопросов",
        "Правила ответов без контекста чата: общие вопросы в группах, личка и Guest Mode.",
        per_group=True, per_guest=True,
    ),
    _prompt_text_spec(
        "thread_rules", "Правила тредов",
        "Задача и правила ответов в личных темах (тредах): длина, стиль, цитаты.",
        per_thread=True,
    ),
    # --- New groups ---
    SettingSpec(
        key="group_approval_required", label="Разрешение админа", section="new_groups",
        kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "group_approval_required")),
        setter=_set_attr("config", "group_approval_required"),
        help="Если бота добавил не админ, бот молчит и не собирает сообщения, пока админ "
             "не разрешит группу кнопкой в личке или не включит её в «Группах». "
             "Выключено — бот сразу работает, админу приходит уведомление.",
    ),
    # --- Threads ---
    SettingSpec(
        key="threads_enabled", label="Треды", section="threads", kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "threads_enabled")),
        setter=_set_attr("config", "threads_enabled"),
        help="Отвечать в темах личного чата. Выключено — бот молчит в темах у всех, "
             "кроме админа.",
    ),
    SettingSpec(
        key="threads_access", label="Доступ", section="threads", kind=KIND_CHOICE,
        getter=lambda t: _cfg(t, "threads_access"),
        setter=_set_attr("config", "threads_access"),
        help="Кто кроме админа может общаться с ботом в тредах. "
             "По списку — только разрешённые в разделе «Пользователи тредов».",
        choices=(("admin", "Только админ"), ("allowlist", "По списку"), ("all", "Все")),
    ),
    SettingSpec(
        key="threads_access_requests", label="Запросы доступа", section="threads", kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "threads_access_requests")),
        setter=_set_attr("config", "threads_access_requests"),
        help="Присылать админу запрос с кнопками, когда пишет пользователь не из списка.",
    ),
    SettingSpec(
        key="threads_history_messages", label="История", section="threads", kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_history_messages"),
        setter=_set_attr("config", "threads_history_messages"),
        help="Сколько последних сообщений темы отправлять модели. Больше — дороже каждый ответ.",
        unit="сообщ.", presets=(10, 20, 40, 80), min_value=1, max_value=500,
    ),
    SettingSpec(
        key="threads_quote_context", label="Контекст цитаты", section="threads", kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_quote_context"),
        setter=_set_attr("config", "threads_quote_context"),
        help="Если собеседник отвечает на сообщение старше истории, добавить столько сообщений "
             "до и после него. 0 — только сама цитата.",
        unit="сообщ.", presets=(0, 3, 5, 10), min_value=0, max_value=50,
    ),
    SettingSpec(
        key="threads_auto_title", label="Названия тем", section="threads", kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "threads_auto_title")),
        setter=_set_attr("config", "threads_auto_title"),
        help="После первого ответа переименовать тему по смыслу, если имя дал Telegram.",
    ),
    SettingSpec(
        key="threads_retention_days", label="Хранение", section="threads", kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_retention_days"),
        setter=_set_attr("config", "threads_retention_days"),
        help="История темы без новых сообщений удаляется через этот срок. Бот не узнаёт, "
             "что тему удалили в Telegram, поэтому её история живёт до этого срока.",
        unit="дн.", presets=(7, 30, 90, 365), min_value=1, max_value=3650,
    ),
    SettingSpec(
        key="threads_user_debounce_seconds", label="Антиспам", section="threads", kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_user_debounce_seconds"),
        setter=_set_attr("config", "threads_user_debounce_seconds"),
        help="Пауза между сообщениями одного пользователя. На админа не действует. 0 — без паузы.",
        unit="сек", presets=(0, 5, 30, 60), min_value=0, max_value=24 * 3600,
    ),
    SettingSpec(
        key="threads_user_daily_requests", label="Запросов в сутки", section="threads",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_user_daily_requests"),
        setter=_set_attr("config", "threads_user_daily_requests"),
        help="Лимит ответов одному пользователю за сутки. На админа не действует. 0 — без лимита.",
        presets=(0, 20, 50, 200), min_value=0, max_value=100_000,
    ),
    SettingSpec(
        key="threads_user_daily_tokens", label="Токенов в сутки", section="threads",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_user_daily_tokens"),
        setter=_set_attr("config", "threads_user_daily_tokens"),
        help="Лимит токенов (запрос + ответ) одному пользователю за сутки. "
             "На админа не действует. 0 — без лимита.",
        presets=(0, 50_000, 200_000, 1_000_000), min_value=0, max_value=100_000_000,
    ),
    # --- Thread memory ---
    SettingSpec(
        key="threads_summary_enabled", label="Резюме", section="thread_memory", kind=KIND_BOOL,
        getter=lambda t: bool(_cfg(t, "threads_summary_enabled")),
        setter=_set_attr("config", "threads_summary_enabled"),
        help="Сжимать старые сообщения темы в резюме. Модель получает резюме и последние "
             "сообщения вместо длинной истории. Выключено — только последние сообщения "
             "(«История» в разделе «Треды»).",
    ),
    SettingSpec(
        key="threads_summary_model", label="Модель", section="thread_memory", kind=KIND_STR,
        getter=lambda t: _cfg(t, "threads_summary_model"),
        setter=_set_attr("config", "threads_summary_model"),
        help="Модель, которая пишет резюме. По умолчанию та же, что отвечает в тредах.",
        presets=("",), empty_label="как в тредах",
    ),
    SettingSpec(
        key="threads_summary_reasoning", label="reasoning", section="thread_memory",
        kind=KIND_CHOICE,
        getter=lambda t: _cfg(t, "threads_summary_reasoning"),
        setter=_set_attr("config", "threads_summary_reasoning"),
        help="Рассуждения модели при сжатии. none — дешевле и быстрее. " + _REASONING_HELP,
        choices=_REASONING_CHOICES,
    ),
    SettingSpec(
        key="threads_summary_max_tokens", label="Размер резюме", section="thread_memory",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_summary_max_tokens"),
        setter=_set_attr("config", "threads_summary_max_tokens"),
        help="Примерный объём резюме. Оно уходит модели с каждым ответом, "
             "поэтому больше — дороже каждый ответ.",
        unit="ток.", presets=(500, 1000, 1500, 3000), min_value=100, max_value=20_000,
    ),
    SettingSpec(
        key="threads_summary_batch", label="Шаг сжатия", section="thread_memory", kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_summary_batch"),
        setter=_set_attr("config", "threads_summary_batch"),
        help="Сжимать, когда сверх «Истории» накопится столько сообщений. Между сжатиями "
             "начало запроса не меняется, и провайдер может брать его из кэша дешевле.",
        unit="сообщ.", presets=(0, 10, 20, 40),
        min_value=summary_defaults.THREADS_BATCH_LIMITS[0],
        max_value=summary_defaults.THREADS_BATCH_LIMITS[1],
        recommend=_recommend_threads_batch, auto=True,
    ),
    SettingSpec(
        key="threads_summary_max_messages", label="Сообщений за раз", section="thread_memory",
        kind=KIND_INT,
        getter=lambda t: _cfg(t, "threads_summary_max_messages"),
        setter=_set_attr("config", "threads_summary_max_messages"),
        help="Сколько старых сообщений одно сжатие отправляет модели. Если накопилось больше "
             "(резюме включили в длинной теме), самые старые пропускаются, их видно только "
             "через цитаты.",
        unit="сообщ.", presets=(0, 50, 100, 200, 500),
        min_value=summary_defaults.THREADS_MAX_MESSAGES_LIMITS[0],
        max_value=summary_defaults.THREADS_MAX_MESSAGES_LIMITS[1],
        auto=True,
        recommend=_recommend_max_messages(_threads_sizes, summary_defaults.threads_max_messages),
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
    # --- Interface ---
    SettingSpec(
        key=UI_LANGUAGE_KEY, label="Язык интерфейса", section="interface", kind=KIND_CHOICE,
        getter=lambda t: getattr(t.config, "ui_language", LANG_AUTO) or LANG_AUTO,
        setter=_set_attr("config", "ui_language"),
        help="Язык панели /admin, панели в группах, Mini App и меню команд админа. "
             "Авто — как в Telegram (русский для русского интерфейса, иначе английский). "
             "Ответы бота в чатах не меняются.",
        choices=((LANG_AUTO, "Авто"), ("ru", "Русский"), ("en", "English")),
    ),
]

# Plugins add their own section and settings after the built-in ones
from plugins import PLUGINS  # noqa: E402  (plugins only import services.settings_spec)

for _plugin in PLUGINS:
    SECTIONS.append(_plugin.section)
    SETTINGS.extend(_plugin.settings)

SETTINGS_BY_KEY: Dict[str, SettingSpec] = {spec.key: spec for spec in SETTINGS}
SECTIONS_BY_ID: Dict[str, Section] = {section.id: section for section in SECTIONS}


def main_sections() -> List[Section]:
    """Sections of the main settings menu (without plugins)."""
    return [section for section in SECTIONS if not section.plugin]


def plugin_sections() -> List[Section]:
    """Sections of installed plugins, one per plugin."""
    return [section for section in SECTIONS if section.plugin]


def get_spec(key: str) -> SettingSpec:
    """Return the spec for ``key`` or raise KeyError."""
    return SETTINGS_BY_KEY[key]


def is_persona_key(key: str) -> bool:
    """Whether a text setting is a persona (the other texts are prompt rules)."""
    return key.endswith("persona")


def section_specs(section_id: str) -> List[SettingSpec]:
    """Settings that belong to a section, in registry order."""
    return [spec for spec in SETTINGS if spec.section == section_id]


def group_specs(section_id: Optional[str] = None) -> List[SettingSpec]:
    """Settings that can be overridden per group (optionally of one section)."""
    return [
        spec for spec in SETTINGS
        if spec.per_group and (section_id is None or spec.section == section_id)
    ]


def group_sections() -> List[Section]:
    """Sections that have at least one per-group setting, in display order."""
    return [section for section in SECTIONS if group_specs(section.id)]


# Scope id of the threads profile: overrides stored like a group's, with a
# chat id no real chat has (users are positive, groups negative)
THREADS_SCOPE = 0


def thread_specs(section_id: Optional[str] = None) -> List[SettingSpec]:
    """Settings of the threads profile (optionally of one section)."""
    return [
        spec for spec in SETTINGS
        if spec.per_thread and (section_id is None or spec.section == section_id)
    ]


def thread_sections() -> List[Section]:
    """Sections of the threads profile, in display order."""
    return [section for section in SECTIONS if thread_specs(section.id)]


# Scope id of the Guest Mode profile. Basic groups have ids from -1 down, but
# Telegram never gives a real chat the id -1.
GUEST_SCOPE = -1

# Profiles: scopes stored like a group's overrides that are not real chats
PROFILE_SCOPES = (THREADS_SCOPE, GUEST_SCOPE)


def guest_specs(section_id: Optional[str] = None) -> List[SettingSpec]:
    """Settings of the Guest Mode profile (optionally of one section)."""
    return [
        spec for spec in SETTINGS
        if spec.per_guest and (section_id is None or spec.section == section_id)
    ]


def guest_sections() -> List[Section]:
    """Sections of the Guest Mode profile, in display order."""
    return [section for section in SECTIONS if guest_specs(section.id)]


def is_profile(chat_id: Optional[int]) -> bool:
    """Whether the scope is a profile (threads, Guest Mode) and not a group."""
    return chat_id in PROFILE_SCOPES


def scope_allows(spec: SettingSpec, chat_id: int) -> bool:
    """Whether the setting can be overridden in the scope (a group or a profile)."""
    if chat_id == THREADS_SCOPE:
        return spec.per_thread
    if chat_id == GUEST_SCOPE:
        return spec.per_guest
    return spec.per_group


def scope_specs(chat_id: Optional[int], section_id: Optional[str] = None) -> List[SettingSpec]:
    """Settings editable in a scope: global (None), a profile or a group."""
    if chat_id is None:
        return [spec for spec in SETTINGS if section_id is None or spec.section == section_id]
    if chat_id == THREADS_SCOPE:
        return thread_specs(section_id)
    if chat_id == GUEST_SCOPE:
        return guest_specs(section_id)
    return group_specs(section_id)


def scope_sections(chat_id: int) -> List[Section]:
    """Sections of a profile or of a group."""
    if chat_id == THREADS_SCOPE:
        return thread_sections()
    if chat_id == GUEST_SCOPE:
        return guest_sections()
    return group_sections()


def scope_name(chat_id: Optional[int]) -> str:
    """"global", "threads", "guest" or "group"."""
    if chat_id is None:
        return "global"
    if chat_id == THREADS_SCOPE:
        return "threads"
    if chat_id == GUEST_SCOPE:
        return "guest"
    return "group"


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
        raise LocalizedError("Нужно значение вкл или выкл.")

    if spec.auto and not isinstance(value, bool) and str(value).strip().lower() in _AUTO_WORDS:
        return AUTO_VALUE
    if kind in (KIND_INT, KIND_FLOAT) and spec.empty_label and (
        value is None or str(value).strip().lower() in _EMPTY_WORDS
    ):
        # "As in answers": the value of the related setting is used
        return None
    if kind in (KIND_INT, KIND_FLOAT):
        error = LocalizedError(
            "Нужно целое число." if kind == KIND_INT else "Нужно число, например 0.8."
        )
        if isinstance(value, bool):
            raise error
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
            raise error
        if spec.min_value is not None and number < spec.min_value:
            raise LocalizedError("Минимум: {value}.", value=_format_number(spec.min_value))
        if spec.max_value is not None and number > spec.max_value:
            raise LocalizedError("Максимум: {value}.", value=_format_number(spec.max_value))
        return number

    if kind == KIND_CHOICE:
        text = str(value).strip().lower()
        allowed = [choice for choice, _ in spec.choices]
        if text not in allowed:
            raise LocalizedError("Допустимые значения: {values}.", values=", ".join(allowed))
        return text

    if kind == KIND_URL:
        text = str(value or "").strip()
        if text.lower() in _EMPTY_WORDS:
            return ""
        if not (text.startswith("http://") or text.startswith("https://")):
            raise LocalizedError("URL должен начинаться с http:// или https://.")
        if len(text) > MAX_STR_LENGTH or any(ch.isspace() for ch in text):
            raise LocalizedError("Некорректный URL.")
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
    if spec.empty_label and text.lower() in _EMPTY_WORDS:
        return ""
    if not text:
        raise LocalizedError("Значение не может быть пустым.")
    if kind == KIND_STR and spec.validator is not None:
        return spec.validator(text)
    if kind in (KIND_STR, KIND_SECRET):
        if len(text) > MAX_STR_LENGTH:
            raise LocalizedError("Слишком длинно, максимум {limit} символов.", limit=MAX_STR_LENGTH)
        if any(ch.isspace() for ch in text):
            raise LocalizedError("Значение не должно содержать пробелов.")
        return text
    if kind == KIND_TEXT:
        if len(text) > MAX_PERSONA_LENGTH:
            raise LocalizedError(
                "Слишком длинно: {length} символов, максимум {limit}.",
                length=len(text), limit=MAX_PERSONA_LENGTH,
            )
        return spec.validator(text) if spec.validator is not None else text
    raise ValueError(f"Unknown setting kind: {kind}")


def to_db(spec: SettingSpec, value: Any) -> str:
    """Serialize a typed value for the config table."""
    if value is None:
        return ""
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


def display_value(spec: SettingSpec, value: Any, lang: str = LANG_RU) -> str:
    """Human-readable value for the admin UI (plain text) in the given language."""
    kind = spec.kind
    if value is None and spec.empty_label:
        return tr(spec.empty_label, lang)
    if kind == KIND_BOOL:
        return tr("вкл" if value else "выкл", lang)
    if kind == KIND_SECRET:
        from openai_client.client import OpenAIClient
        return OpenAIClient.mask_api_key(value)
    if kind == KIND_URL:
        return value or tr("стандартный OpenAI", lang)
    if kind == KIND_LIST:
        if not value:
            return tr(spec.empty_label or "без ограничений", lang)
        return ", ".join(value)
    if kind == KIND_FLOAT:
        return _format_number(float(value))
    if kind == KIND_TEXT:
        if spec.empty_label and not value:
            return tr(spec.empty_label, lang)
        return tr("{count} симв.", lang, count=len(value or ""))
    if kind == KIND_CHOICE:
        labels = dict(spec.choices)
        if value in labels:
            return labels[value] if spec.native_choices else tr(labels[value], lang)
    if spec.empty_label and not value:
        return tr(spec.empty_label, lang)
    if spec.auto and value == AUTO_VALUE:
        return tr("авто", lang)
    text = str(value)
    return f"{text} {tr(spec.unit, lang)}" if spec.unit else text


# ---------------------------------------------------------------------- #
# Service                                                                #
# ---------------------------------------------------------------------- #

class SettingsService:
    """
    Reads, changes and persists runtime settings described in ``SETTINGS``.

    Methods take an optional ``chat_id``. Without it they work with the global
    value (saved in the ``config`` table, applied to the live objects). With it
    they work with the override of one group (``group_settings`` table, kept in
    memory and handed to the services per request via ``group_overrides``).
    A group without an override uses the global value.
    """

    def __init__(self, config_repository, targets: SettingsTargets, group_repository=None):
        self.config_repository = config_repository
        self.group_repository = group_repository
        self.targets = targets
        # Values before any DB override: the .env / code defaults
        self._defaults: Dict[str, Any] = {
            spec.key: spec.getter(targets) for spec in SETTINGS
        }
        # Keys that have a saved value in the DB
        self._overridden: set = set()
        # Per-group overrides: {chat_id: {key: typed value}}
        self._groups: Dict[int, Dict[str, Any]] = {}
        # Async callbacks called with the key after a global value changes
        self._listeners: List[Callable[[str], Awaitable[None]]] = []
        # Async callbacks called with (key, chat_id) after any change: chat_id
        # None = global, key None = all overrides of the scope were reset
        self._scope_listeners: List[Callable[[Optional[str], Optional[int]], Awaitable[None]]] = []

    def add_listener(self, callback: Callable[[str], Awaitable[None]]) -> None:
        """Call ``await callback(key)`` after a global setting is changed or reset."""
        self._listeners.append(callback)

    def add_scope_listener(
        self, callback: Callable[[Optional[str], Optional[int]], Awaitable[None]],
    ) -> None:
        """Call ``await callback(key, chat_id)`` after a global or a group setting changes."""
        self._scope_listeners.append(callback)

    async def _notify(self, key: str) -> None:
        for callback in self._listeners:
            try:
                await callback(key)
            except Exception as e:
                logger.error(f"Setting listener failed for {key}: {e}", exc_info=True)
        await self._notify_scope(key, None)

    async def _notify_scope(self, key: Optional[str], chat_id: Optional[int]) -> None:
        for callback in self._scope_listeners:
            try:
                await callback(key, chat_id)
            except Exception as e:
                logger.error(f"Setting listener failed for {key} in {chat_id}: {e}", exc_info=True)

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
            # Empty strings are values only for url, list and empty_label settings
            if raw == "" and spec.kind not in (KIND_URL, KIND_LIST) and not spec.empty_label:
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
        await self._load_groups()

    async def _load_groups(self) -> None:
        if self.group_repository is None:
            return
        try:
            rows = await self.group_repository.get_all()
        except Exception as e:
            logger.error(f"Failed to read group settings: {e}", exc_info=True)
            return
        for chat_id, key, raw in rows:
            spec = SETTINGS_BY_KEY.get(key)
            allowed = spec is not None and scope_allows(spec, chat_id)
            if not allowed:
                logger.warning(f"Ignoring unknown group setting {key} for chat {chat_id}")
                continue
            try:
                value = from_db(spec, raw)
            except (ValueError, TypeError) as e:
                logger.warning(f"Ignoring invalid group setting {key} for chat {chat_id}: {e}")
                continue
            self._groups.setdefault(chat_id, {})[key] = value
        if self._groups:
            logger.info(
                "Loaded group settings",
                extra={"groups": len(self._groups),
                       "values": sum(len(v) for v in self._groups.values())},
            )

    def _group_spec(self, key: str, chat_id: Optional[int] = None) -> SettingSpec:
        """Spec of a setting that may be changed for a group (or the threads profile), or ValueError."""
        spec = get_spec(key)
        if chat_id == THREADS_SCOPE:
            if not spec.per_thread:
                raise LocalizedError("Эта настройка не меняется в профиле тредов.")
        elif chat_id == GUEST_SCOPE:
            if not spec.per_guest:
                raise LocalizedError("Эта настройка не меняется в профиле Guest Mode.")
        elif not spec.per_group:
            raise LocalizedError("Эта настройка общая для всех групп.")
        if self.group_repository is None:
            raise LocalizedError("Настройки групп недоступны.")
        return spec

    # ------------------------------------------------------------------ #
    # Reading                                                            #
    # ------------------------------------------------------------------ #

    def get(self, key: str, chat_id: Optional[int] = None) -> Any:
        """Current value: the group's override if any, otherwise the global value."""
        spec = get_spec(key)
        if chat_id is not None:
            values = self._groups.get(chat_id)
            if values and key in values:
                return values[key]
        return spec.getter(self.targets)

    def get_default(self, key: str, chat_id: Optional[int] = None) -> Any:
        """
        Value a reset brings back: the .env / code default for the global
        setting, the current global value for a group.
        """
        if chat_id is not None:
            return self.get(key)
        return self._defaults[key]

    def is_overridden(self, key: str, chat_id: Optional[int] = None) -> bool:
        """Whether the value is saved in the DB (globally or for the group)."""
        if chat_id is not None:
            return key in self._groups.get(chat_id, {})
        return key in self._overridden

    def display(self, key: str, chat_id: Optional[int] = None, lang: str = LANG_RU) -> str:
        return self._display(get_spec(key), self.get(key, chat_id), chat_id, lang)

    def _display(self, spec: SettingSpec, value: Any, chat_id: Optional[int], lang: str) -> str:
        """display_value; "auto" also shows the value it stands for now."""
        if spec.auto and value == AUTO_VALUE:
            recommended = self._recommended_value(spec, chat_id, lang)
            if recommended is not None:
                return tr("авто ({value})", lang, value=display_value(spec, recommended, lang))
        return display_value(spec, value, lang)

    def _recommended_value(self, spec: SettingSpec, chat_id: Optional[int], lang: str):
        """Recommended value within the limits (None without a rule or on errors)."""
        if spec.recommend is None:
            return None
        try:
            result = spec.recommend(lambda other: self.get(other, chat_id), lang)
        except Exception as e:
            logger.warning(f"Failed to compute the recommendation for {spec.key}: {e}")
            return None
        if result is None:
            return None
        value = result[0]
        if spec.min_value is not None:
            value = max(value, int(spec.min_value) if spec.kind == KIND_INT else spec.min_value)
        if spec.max_value is not None:
            value = min(value, int(spec.max_value) if spec.kind == KIND_INT else spec.max_value)
        return value

    def group_overrides(self, chat_id: Optional[int]) -> Dict[str, Any]:
        """Copy of the group's overrides {key: typed value}; empty when none."""
        if chat_id is None:
            return {}
        return dict(self._groups.get(chat_id, {}))

    def overridden_keys(self, chat_id: int) -> List[str]:
        """Keys overridden for the group, in registry order."""
        values = self._groups.get(chat_id, {})
        return [spec.key for spec in SETTINGS if spec.key in values]

    # ------------------------------------------------------------------ #
    # Changing                                                           #
    # ------------------------------------------------------------------ #

    async def set(self, key: str, value: Any, chat_id: Optional[int] = None) -> Any:
        """
        Validate, apply and persist a new value (for one group if ``chat_id``).

        Returns the typed value. Raises ValueError for invalid input; nothing
        is saved in that case.
        """
        if chat_id is not None:
            return await self._set_for_group(key, value, chat_id)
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
        await self._notify(key)
        return typed

    async def _set_for_group(self, key: str, value: Any, chat_id: int) -> Any:
        spec = self._group_spec(key, chat_id)
        typed = coerce(spec, value)
        await self.group_repository.set(chat_id, key, to_db(spec, typed))
        self._groups.setdefault(chat_id, {})[key] = typed
        logger.info(
            "Group setting changed",
            extra={"chat_id": chat_id, "key": key, "value": display_value(spec, typed)},
        )
        await self._notify_scope(key, chat_id)
        return typed

    async def toggle(self, key: str, chat_id: Optional[int] = None) -> bool:
        """Flip a boolean setting and return the new value."""
        spec = get_spec(key)
        if spec.kind != KIND_BOOL:
            raise ValueError(f"{key} is not a boolean setting")
        return await self.set(key, not self.get(key, chat_id), chat_id=chat_id)

    async def reset(self, key: str, chat_id: Optional[int] = None) -> Any:
        """
        Remove the saved value: the global setting goes back to the .env
        default, a group goes back to the global value.
        """
        spec = get_spec(key)
        if chat_id is not None:
            self._group_spec(key, chat_id)
            await self.group_repository.delete(chat_id, key)
            values = self._groups.get(chat_id)
            if values is not None:
                values.pop(key, None)
                if not values:
                    del self._groups[chat_id]
            logger.info("Group setting reset", extra={"chat_id": chat_id, "key": key})
            await self._notify_scope(key, chat_id)
            return self.get(key)
        await self.config_repository.delete(key)
        default = self._defaults[key]
        spec.setter(self.targets, default)
        self._overridden.discard(key)
        logger.info("Setting reset to default", extra={"key": key})
        await self._notify(key)
        return default

    async def reset_group(self, chat_id: int) -> int:
        """Remove all overrides of the group. Returns how many were removed."""
        if self.group_repository is None:
            return 0
        await self.group_repository.delete_chat(chat_id)
        removed = len(self._groups.pop(chat_id, {}))
        logger.info("Group settings reset", extra={"chat_id": chat_id, "removed": removed})
        await self._notify_scope(None, chat_id)
        return removed

    async def move_group(self, old_chat_id: int, new_chat_id: int) -> None:
        """Move overrides to the new chat id after a group -> supergroup migration."""
        if self.group_repository is None or old_chat_id == new_chat_id:
            return
        await self.group_repository.move_chat(old_chat_id, new_chat_id)
        old_values = self._groups.pop(old_chat_id, {})
        if old_values:
            # Values already set for the new id win, like in the repository
            self._groups[new_chat_id] = {**old_values, **self._groups.get(new_chat_id, {})}
            logger.info(
                "Group settings moved",
                extra={"old_chat_id": old_chat_id, "new_chat_id": new_chat_id},
            )

    # ------------------------------------------------------------------ #
    # UI helpers                                                         #
    # ------------------------------------------------------------------ #

    def describe(self, key: str, chat_id: Optional[int] = None,
                 lang: str = LANG_RU) -> Dict[str, Any]:
        """
        All data the admin UI needs to show one setting (of one group if
        ``chat_id``), with texts in the language ``lang``.
        """
        spec = get_spec(key)
        value = self.get(key, chat_id)
        default = self.get_default(key, chat_id)
        return {
            "key": spec.key,
            "label": tr(spec.label, lang),
            "section": spec.section,
            "kind": spec.kind,
            "help": tr(spec.help, lang),
            "unit": tr(spec.unit, lang),
            # Never hand out secrets, only their masked form in "display"
            "value": None if spec.kind == KIND_SECRET else value,
            "display": self._display(spec, value, chat_id, lang),
            # For a group: the global value it falls back to
            "default_display": self._display(spec, default, chat_id, lang),
            "overridden": self.is_overridden(key, chat_id),
            "sensitive": spec.sensitive,
            "per_group": spec.per_group,
            "per_thread": spec.per_thread,
            "per_guest": spec.per_guest,
            "scope": scope_name(chat_id),
            "plugin": SECTIONS_BY_ID[spec.section].plugin,
            "options": self.options(key, chat_id, lang),
            "text_input": spec.allows_text_input,
            "recommended": self.recommendation(key, chat_id, lang),
            # Text settings: what a reset brings back (the built-in text globally,
            # the global text for a group or profile), "" = nothing to show
            "default_text": str(default or "") if spec.kind == KIND_TEXT else None,
            "is_persona": spec.kind == KIND_TEXT and is_persona_key(spec.key),
        }

    def recommendation(self, key: str, chat_id: Optional[int] = None,
                       lang: str = LANG_RU) -> Optional[Dict[str, Any]]:
        """
        Value recommended for the current values of related settings (in the
        same scope), with an explanation; None when the setting has no rule.
        """
        spec = get_spec(key)
        value = self._recommended_value(spec, chat_id, lang)
        if value is None:
            return None
        try:
            hint = spec.recommend(lambda other: self.get(other, chat_id), lang)[1]
        except Exception:
            hint = ""
        current = self.get(key, chat_id)
        return {
            # Settings with "auto" recommend auto itself: it follows the related settings
            "value": AUTO_VALUE if spec.auto else value,
            "display": self._display(spec, AUTO_VALUE, chat_id, lang) if spec.auto
            else display_value(spec, value, lang),
            "hint": hint,
            "current": current == AUTO_VALUE if spec.auto else current == value,
        }

    def options(self, key: str, chat_id: Optional[int] = None,
                lang: str = LANG_RU) -> List[Dict[str, Any]]:
        """Quick-pick values for the UI: choices or presets with the current one marked."""
        spec = get_spec(key)
        current = self.get(key, chat_id)
        result: List[Dict[str, Any]] = []
        if spec.kind == KIND_CHOICE:
            pairs = [(value, text if spec.native_choices else tr(text, lang))
                     for value, text in spec.choices]
        elif spec.kind == KIND_BOOL:
            pairs = [(True, tr("вкл", lang)), (False, tr("выкл", lang))]
        else:
            pairs = [
                (preset, display_value(spec, list(preset) if spec.kind == KIND_LIST else preset, lang))
                for preset in spec.presets
            ]
            recommended = self.recommendation(key, chat_id, lang)
            if recommended is not None:
                # The recommended value is one of the quick picks, marked with a star
                value = recommended["value"]
                pairs = [
                    (v, f"⭐ {recommended['display']}" if v == value and spec.auto
                     else f"⭐ {text}" if v == value else text)
                    for v, text in pairs
                ]
                if value not in [v for v, _ in pairs]:
                    pairs.append((value, f"⭐ {recommended['display']}"))
                    pairs.sort(key=lambda pair: pair[0])
        for index, (value, text) in enumerate(pairs):
            normalized = list(value) if spec.kind == KIND_LIST else value
            result.append({
                "index": index,
                "value": normalized,
                "text": text,
                "current": normalized == current,
            })
        return result

    async def set_option(self, key: str, index: int, chat_id: Optional[int] = None) -> Any:
        """Apply the quick-pick option with the given index."""
        options = self.options(key, chat_id)
        if not 0 <= index < len(options):
            raise LocalizedError("Неизвестный вариант.")
        return await self.set(key, options[index]["value"], chat_id=chat_id)
