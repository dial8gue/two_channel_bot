"""Configuration module for loading and validating environment variables."""

import os
import re
import logging
from dataclasses import dataclass, field
from typing import List, Optional
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Engines of the OpenRouter web search tool known at the time of writing.
# Any other name matching _WEB_SEARCH_ENGINE_RE is accepted as a custom engine,
# so a newly added OpenRouter engine can be used without a code change.
KNOWN_WEB_SEARCH_ENGINES = ("auto", "exa", "native", "perplexity", "parallel", "firecrawl")
_WEB_SEARCH_ENGINE_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,39}$")


def normalize_web_search_engine(value) -> Optional[str]:
    """Lowercased engine name, or None when it is not a valid identifier."""
    text = str(value or "").strip().lower()
    return text if _WEB_SEARCH_ENGINE_RE.match(text) else None


@dataclass
class Config:
    """Configuration class for bot settings loaded from environment variables."""
    
    # Telegram
    bot_token: str
    admin_id: int
    debug_mode: bool
    
    # OpenAI
    openai_api_key: str
    openai_base_url: Optional[str]
    openai_model: str
    classifier_model: str
    max_tokens: int
    
    # Database
    db_path: str
    storage_period_hours: int
    
    # Analysis
    analysis_period_hours: int
    
    # User Analysis Command
    anal_period_hours: int
    
    # Cache
    cache_ttl_minutes: int
    
    # Debounce
    debounce_interval_seconds: int
    
    # Collection
    collection_enabled: bool
    
    # Buffering
    buffer_size: int
    buffer_flush_interval_seconds: int
    
    # Message Formatting
    default_parse_mode: str
    enable_markdown_escaping: bool
    max_message_length: int
    
    # Timezone
    timezone: Optional[str]
    
    # Inline Mode
    inline_debounce_seconds: int
    inline_max_tokens: int
    
    # Vision (image recognition)
    vision_model: str
    vision_enabled: bool
    vision_max_tokens: int
    
    # Guest Mode (Bot API 10.0 / aiogram 3.28+)
    guest_mode_enabled: bool
    guest_debounce_seconds: int
    
    # Web Search (OpenRouter server tool: openrouter:web_search)
    web_search_enabled: bool
    web_search_engine: str  # KNOWN_WEB_SEARCH_ENGINES or a custom OpenRouter engine name
    web_search_max_results: int
    web_search_max_total_results: int
    web_search_context_size: str  # low | medium | high
    # Reasoning control (OpenRouter ``reasoning.effort``); None = parameter is not sent
    reasoning_effort: Optional[str] = None
    # Reasoning effort for /ask answers; same semantics as reasoning_effort
    inline_reasoning_effort: Optional[str] = None
    # Chat messages before/after the quote (or last N) used as context for answers
    inline_context_messages: int = 10
    # Flame limit: max answers to one user in a group per window (0 = off)
    inline_flame_limit: int = 0
    inline_flame_window_minutes: int = 10
    # An answer may start with the addressee's name once in N answers (0 = never)
    inline_name_opening_every: int = 5
    # Sampling temperatures: analysis (/analyze) and inline answers (/ask)
    temperature: float = 0.7
    inline_temperature: float = 0.7
    # OpenRouter provider routing: slugs sent as provider.only
    openrouter_providers: List[str] = field(default_factory=list)
    # Admin Mini App: public HTTPS URL (None = the web server is not started)
    webapp_url: Optional[str] = None
    webapp_host: str = "0.0.0.0"
    webapp_port: int = 8080
    # Language of the admin panel and Mini App: auto | ru | en
    ui_language: str = "auto"
    # A group added by someone other than the admin waits for the admin's approval
    group_approval_required: bool = True
    # Threads: dialogs with the LLM in topics of private chats with the bot
    threads_enabled: bool = True
    threads_access: str = "allowlist"  # admin | allowlist | all
    threads_access_requests: bool = True
    threads_history_messages: int = 20
    # Messages before and after a quoted one older than the history window; 0 = off
    threads_quote_context: int = 5
    threads_auto_title: bool = True
    threads_retention_days: int = 30
    # Limits for everyone except the admin; 0 = no limit
    threads_user_debounce_seconds: int = 5
    threads_user_daily_requests: int = 50
    threads_user_daily_tokens: int = 200_000
    # Thread memory: old messages of a topic are folded into a summary
    threads_summary_enabled: bool = False
    threads_summary_model: str = ""  # "" = the model of the threads profile
    threads_summary_reasoning: str = "none"  # "default" = the parameter is not sent
    threads_summary_max_tokens: int = 1500
    # 0 = auto: computed from the history window (services/summary_defaults.py)
    threads_summary_batch: int = 0
    threads_summary_max_messages: int = 0
    # Chat memory: summary of the earlier group chat for answers to questions
    chat_summary_enabled: bool = False
    chat_summary_model: str = ""  # "" = the main model of the group
    chat_summary_reasoning: str = "none"
    chat_summary_max_tokens: int = 1500
    # 0 = auto: computed from the context window (services/summary_defaults.py)
    chat_summary_batch: int = 0
    chat_summary_max_messages: int = 0
    # Initiative: the bot writes into groups on its own at random moments
    initiative_enabled: bool = False
    initiative_mode: str = "mix"  # mix | reply | post
    initiative_reply_share: int = 70  # % of replies in the mix mode
    initiative_interval_min: int = 60  # minutes
    initiative_interval_max: int = 240
    initiative_active_hours: str = "10-23"
    initiative_timezone: str = ""  # "" = TIMEZONE of the bot
    initiative_daily_limit: int = 5  # 0 = no limit
    initiative_min_new_messages: int = 10  # 0 = not checked
    initiative_recent_window: int = 30  # minutes; 0 = also write into a silent chat
    initiative_cooldown_after_bot: int = 15  # minutes; 0 = off
    initiative_context_messages: int = 50
    initiative_use_chat_summary: bool = True
    initiative_model: str = ""  # "" = the main model of the group
    # None = as in answers (inline_max_tokens / inline_temperature)
    initiative_max_tokens: Optional[int] = None
    initiative_temperature: Optional[float] = None
    initiative_allow_skip: bool = True
    # The model scores its own message 1-10; lower scores are not sent. 0 = off
    initiative_min_score: int = 7
    # timer = at the scheduled moment; activity = after the pause, when the chat livens up
    initiative_trigger: str = "timer"
    initiative_burst_messages: int = 8  # messages from people ...
    initiative_burst_minutes: int = 10  # ... within this many minutes
    # Emoji reactions per day on top of the messages, own schedule; 0 = off
    initiative_reactions_per_day: int = 0
    # People silent this many hours: the bot writes once to liven the chat up; 0 = off
    initiative_revive_hours: int = 0
    # People the bot never answers or mentions on its own: @usernames or ids
    initiative_excluded: List[str] = field(default_factory=list)

    @classmethod
    def from_env(cls) -> "Config":
        """
        Load configuration from environment variables.
        
        Returns:
            Config: Configuration instance with loaded values
            
        Raises:
            ValueError: If required environment variables are missing or invalid
        """
        # Load .env file if it exists
        load_dotenv()
        
        # Validate and load required parameters
        bot_token = cls._get_required_env("BOT_TOKEN")
        admin_id = cls._get_required_int_env("ADMIN_ID")
        openai_api_key = cls._get_required_env("OPENAI_API_KEY")
        
        # Load optional parameters with defaults
        debug_mode = cls._get_bool_env("DEBUG_MODE", default=False)
        openai_base_url = os.getenv("OPENAI_BASE_URL")  # Optional, defaults to OpenAI's endpoint
        openai_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        classifier_model = os.getenv("CLASSIFIER_MODEL", "deepseek/deepseek-chat")
        max_tokens = cls._get_int_env("MAX_TOKENS", default=4000)
        db_path = os.getenv("DB_PATH", "/app/data/bot.db")
        storage_period_hours = cls._get_int_env("STORAGE_PERIOD_HOURS", default=168)  # 7 days
        analysis_period_hours = cls._get_int_env("ANALYSIS_PERIOD_HOURS", default=24)
        anal_period_hours = cls._get_int_env("ANAL_PERIOD_HOURS", default=8)
        cache_ttl_minutes = cls._get_int_env("CACHE_TTL_MINUTES", default=60)
        debounce_interval_seconds = cls._get_int_env("DEBOUNCE_INTERVAL_SECONDS", default=300)  # 5 minutes
        collection_enabled = cls._get_bool_env("COLLECTION_ENABLED", default=True)
        buffer_size = cls._get_int_env("BUFFER_SIZE", default=50)  # Flush after 50 messages
        buffer_flush_interval_seconds = cls._get_int_env("BUFFER_FLUSH_INTERVAL_SECONDS", default=30)  # Flush every 30 seconds
        default_parse_mode = os.getenv("DEFAULT_PARSE_MODE", "Markdown")
        enable_markdown_escaping = cls._get_bool_env("ENABLE_MARKDOWN_ESCAPING", default=True)
        max_message_length = cls._get_int_env("MAX_MESSAGE_LENGTH", default=4096)
        timezone = cls._get_validated_timezone_env("TIMEZONE", default=None)
        inline_debounce_seconds = cls._get_int_env("INLINE_DEBOUNCE_SECONDS", default=3600)  # 1 hour
        inline_max_tokens = cls._get_int_env("INLINE_MAX_TOKENS", default=500)
        vision_model = os.getenv("VISION_MODEL", "google/gemini-2.5-flash")
        vision_enabled = cls._get_bool_env("VISION_ENABLED", default=True)
        vision_max_tokens = cls._get_int_env("VISION_MAX_TOKENS", default=2000)
        
        # Guest Mode settings
        guest_mode_enabled = cls._get_bool_env("GUEST_MODE_ENABLED", default=False)
        guest_debounce_seconds = cls._get_int_env("GUEST_DEBOUNCE_SECONDS", default=60)
        
        # Web Search (OpenRouter server tool)
        web_search_enabled = cls._get_bool_env("WEB_SEARCH_ENABLED", default=False)
        web_search_engine = os.getenv("WEB_SEARCH_ENGINE", "exa").strip().lower()
        web_search_max_results = cls._get_int_env("WEB_SEARCH_MAX_RESULTS", default=3)
        web_search_max_total_results = cls._get_int_env("WEB_SEARCH_MAX_TOTAL_RESULTS", default=3)
        web_search_context_size = os.getenv("WEB_SEARCH_CONTEXT_SIZE", "low").strip().lower()
        
        # Reasoning effort: empty / "default" means "do not send the parameter"
        reasoning_effort = cls._get_reasoning_effort_env("REASONING_EFFORT")
        # Inline (/ask) effort: unset or empty inherits REASONING_EFFORT,
        # so existing setups keep one value for both request types
        if os.getenv("INLINE_REASONING_EFFORT", "").strip():
            inline_reasoning_effort = cls._get_reasoning_effort_env("INLINE_REASONING_EFFORT")
        else:
            inline_reasoning_effort = reasoning_effort
        inline_context_messages = cls._get_int_env("INLINE_CONTEXT_MESSAGES", default=10)
        inline_flame_limit = cls._get_int_env("INLINE_FLAME_LIMIT", default=0)
        if inline_flame_limit < 0:
            raise ValueError("INLINE_FLAME_LIMIT must be 0 (off) or a positive number")
        inline_flame_window_minutes = cls._get_int_env("INLINE_FLAME_WINDOW_MINUTES", default=10)
        inline_name_opening_every = cls._get_int_env("INLINE_NAME_OPENING_EVERY", default=5)
        if inline_name_opening_every < 0:
            raise ValueError("INLINE_NAME_OPENING_EVERY must be 0 (never) or a positive number")
        temperature = cls._get_temperature_env("TEMPERATURE", default=0.7)
        inline_temperature = cls._get_temperature_env("INLINE_TEMPERATURE", default=0.7)
        openrouter_providers = cls.parse_providers(os.getenv("OPENROUTER_PROVIDERS"))
        webapp_url = (os.getenv("WEBAPP_URL") or "").strip() or None
        if webapp_url and not webapp_url.startswith("https://"):
            raise ValueError("WEBAPP_URL must start with https:// (Telegram requires HTTPS)")
        webapp_host = (os.getenv("WEBAPP_HOST") or "0.0.0.0").strip()
        webapp_port = cls._get_int_env("WEBAPP_PORT", default=8080)
        ui_language = (os.getenv("UI_LANGUAGE") or "auto").strip().lower()
        if ui_language not in ("auto", "ru", "en"):
            raise ValueError(f"UI_LANGUAGE must be one of auto, ru, en, got: {ui_language}")
        group_approval_required = cls._get_bool_env(
            "GROUP_APPROVAL_REQUIRED", default=cls.group_approval_required
        )
        threads_enabled = cls._get_bool_env("THREADS_ENABLED", default=cls.threads_enabled)
        threads_access = (os.getenv("THREADS_ACCESS") or cls.threads_access).strip().lower()
        if threads_access not in ("admin", "allowlist", "all"):
            raise ValueError(f"THREADS_ACCESS must be one of admin, allowlist, all, got: {threads_access}")
        threads_access_requests = cls._get_bool_env(
            "THREADS_ACCESS_REQUESTS", default=cls.threads_access_requests
        )
        threads_history_messages = cls._get_int_env(
            "THREADS_HISTORY_MESSAGES", default=cls.threads_history_messages
        )
        threads_quote_context = cls._get_int_env("THREADS_QUOTE_CONTEXT", default=cls.threads_quote_context)
        if threads_quote_context < 0:
            raise ValueError(f"Parameter 'THREADS_QUOTE_CONTEXT' must not be negative, got: {threads_quote_context}")
        threads_auto_title = cls._get_bool_env("THREADS_AUTO_TITLE", default=cls.threads_auto_title)
        threads_retention_days = cls._get_int_env(
            "THREADS_RETENTION_DAYS", default=cls.threads_retention_days
        )
        threads_user_debounce_seconds = cls._get_int_env(
            "THREADS_USER_DEBOUNCE_SECONDS", default=cls.threads_user_debounce_seconds
        )
        threads_user_daily_requests = cls._get_int_env(
            "THREADS_USER_DAILY_REQUESTS", default=cls.threads_user_daily_requests
        )
        threads_user_daily_tokens = cls._get_int_env(
            "THREADS_USER_DAILY_TOKENS", default=cls.threads_user_daily_tokens
        )
        summary = {}
        for prefix in ("threads", "chat"):
            env = prefix.upper()
            summary[f"{prefix}_summary_enabled"] = cls._get_bool_env(
                f"{env}_SUMMARY_ENABLED", default=getattr(cls, f"{prefix}_summary_enabled")
            )
            model = (os.getenv(f"{env}_SUMMARY_MODEL") or "").strip()
            summary[f"{prefix}_summary_model"] = "" if model.lower() in ("", "-", "default") else model
            summary[f"{prefix}_summary_reasoning"] = cls._get_summary_reasoning_env(
                f"{env}_SUMMARY_REASONING", default=getattr(cls, f"{prefix}_summary_reasoning")
            )
            key = f"{prefix}_summary_max_tokens"
            summary[key] = cls._get_int_env(key.upper(), default=getattr(cls, key))
            cls._validate_positive(key.upper(), summary[key])
            for name in ("batch", "max_messages"):
                # Empty, "auto" or 0 = computed from the history / context window
                key = f"{prefix}_summary_{name}"
                raw = (os.getenv(key.upper()) or "").strip().lower()
                if raw in ("", "auto"):
                    summary[key] = 0
                    continue
                try:
                    summary[key] = int(raw)
                except ValueError:
                    raise ValueError(f"{key.upper()} must be a whole number or 'auto', got: {raw}")
                if summary[key] < 0:
                    raise ValueError(f"Parameter '{key.upper()}' must not be negative, got: {raw}")
        cls._validate_positive("THREADS_HISTORY_MESSAGES", threads_history_messages)
        cls._validate_positive("THREADS_RETENTION_DAYS", threads_retention_days)
        for key, value in (
            ("THREADS_USER_DEBOUNCE_SECONDS", threads_user_debounce_seconds),
            ("THREADS_USER_DAILY_REQUESTS", threads_user_daily_requests),
            ("THREADS_USER_DAILY_TOKENS", threads_user_daily_tokens),
        ):
            if value < 0:
                raise ValueError(f"Parameter '{key}' must not be negative, got: {value}")
        # Validate positive values
        cls._validate_positive("MAX_TOKENS", max_tokens)
        cls._validate_positive("INLINE_CONTEXT_MESSAGES", inline_context_messages)
        cls._validate_positive("INLINE_FLAME_WINDOW_MINUTES", inline_flame_window_minutes)
        cls._validate_positive("STORAGE_PERIOD_HOURS", storage_period_hours)
        cls._validate_positive("ANALYSIS_PERIOD_HOURS", analysis_period_hours)
        cls._validate_positive("ANAL_PERIOD_HOURS", anal_period_hours)
        cls._validate_positive("CACHE_TTL_MINUTES", cache_ttl_minutes)
        cls._validate_positive("DEBOUNCE_INTERVAL_SECONDS", debounce_interval_seconds)
        cls._validate_positive("BUFFER_SIZE", buffer_size)
        cls._validate_positive("BUFFER_FLUSH_INTERVAL_SECONDS", buffer_flush_interval_seconds)
        cls._validate_positive("MAX_MESSAGE_LENGTH", max_message_length)
        cls._validate_positive("INLINE_DEBOUNCE_SECONDS", inline_debounce_seconds)
        cls._validate_positive("INLINE_MAX_TOKENS", inline_max_tokens)
        cls._validate_positive("VISION_MAX_TOKENS", vision_max_tokens)
        cls._validate_positive("GUEST_DEBOUNCE_SECONDS", guest_debounce_seconds)
        cls._validate_positive("WEB_SEARCH_MAX_RESULTS", web_search_max_results)
        cls._validate_positive("WEB_SEARCH_MAX_TOTAL_RESULTS", web_search_max_total_results)
        
        # Validate web search engine
        if normalize_web_search_engine(web_search_engine) is None:
            raise ValueError(
                f"WEB_SEARCH_ENGINE must be an engine name like "
                f"{', '.join(KNOWN_WEB_SEARCH_ENGINES)}, got: {web_search_engine}"
            )
        
        # Validate web search context size
        valid_context_sizes = {"low", "medium", "high"}
        if web_search_context_size not in valid_context_sizes:
            raise ValueError(
                f"WEB_SEARCH_CONTEXT_SIZE must be one of {sorted(valid_context_sizes)}, "
                f"got: {web_search_context_size}"
            )
        
        # Validate parse mode
        valid_parse_modes = ["Markdown", "HTML", "None", None]
        if default_parse_mode not in valid_parse_modes:
            raise ValueError(f"DEFAULT_PARSE_MODE must be one of {valid_parse_modes}, got: {default_parse_mode}")
        
        return cls(
            bot_token=bot_token,
            admin_id=admin_id,
            debug_mode=debug_mode,
            openai_api_key=openai_api_key,
            openai_base_url=openai_base_url,
            openai_model=openai_model,
            classifier_model=classifier_model,
            max_tokens=max_tokens,
            db_path=db_path,
            storage_period_hours=storage_period_hours,
            analysis_period_hours=analysis_period_hours,
            anal_period_hours=anal_period_hours,
            cache_ttl_minutes=cache_ttl_minutes,
            debounce_interval_seconds=debounce_interval_seconds,
            collection_enabled=collection_enabled,
            buffer_size=buffer_size,
            buffer_flush_interval_seconds=buffer_flush_interval_seconds,
            default_parse_mode=default_parse_mode,
            enable_markdown_escaping=enable_markdown_escaping,
            max_message_length=max_message_length,
            timezone=timezone,
            inline_debounce_seconds=inline_debounce_seconds,
            inline_max_tokens=inline_max_tokens,
            vision_model=vision_model,
            vision_enabled=vision_enabled,
            vision_max_tokens=vision_max_tokens,
            guest_mode_enabled=guest_mode_enabled,
            guest_debounce_seconds=guest_debounce_seconds,
            web_search_enabled=web_search_enabled,
            web_search_engine=web_search_engine,
            web_search_max_results=web_search_max_results,
            web_search_max_total_results=web_search_max_total_results,
            web_search_context_size=web_search_context_size,
            reasoning_effort=reasoning_effort,
            inline_reasoning_effort=inline_reasoning_effort,
            inline_context_messages=inline_context_messages,
            inline_flame_limit=inline_flame_limit,
            inline_flame_window_minutes=inline_flame_window_minutes,
            inline_name_opening_every=inline_name_opening_every,
            temperature=temperature,
            inline_temperature=inline_temperature,
            openrouter_providers=openrouter_providers,
            webapp_url=webapp_url,
            webapp_host=webapp_host,
            webapp_port=webapp_port,
            ui_language=ui_language,
            group_approval_required=group_approval_required,
            threads_enabled=threads_enabled,
            threads_access=threads_access,
            threads_access_requests=threads_access_requests,
            threads_history_messages=threads_history_messages,
            threads_quote_context=threads_quote_context,
            threads_auto_title=threads_auto_title,
            threads_retention_days=threads_retention_days,
            threads_user_debounce_seconds=threads_user_debounce_seconds,
            threads_user_daily_requests=threads_user_daily_requests,
            threads_user_daily_tokens=threads_user_daily_tokens,
            **summary,
            **cls._get_initiative_env(),
        )

    @classmethod
    def _get_initiative_env(cls) -> dict:
        """INITIATIVE_* variables: the bot's own messages in groups."""
        from utils.active_hours import normalize_active_hours

        values = {
            "initiative_enabled": cls._get_bool_env("INITIATIVE_ENABLED", cls.initiative_enabled),
            "initiative_use_chat_summary": cls._get_bool_env(
                "INITIATIVE_USE_CHAT_SUMMARY", cls.initiative_use_chat_summary
            ),
            "initiative_allow_skip": cls._get_bool_env(
                "INITIATIVE_ALLOW_SKIP", cls.initiative_allow_skip
            ),
        }
        mode = (os.getenv("INITIATIVE_MODE") or cls.initiative_mode).strip().lower()
        if mode not in ("mix", "reply", "post"):
            raise ValueError(f"INITIATIVE_MODE must be one of mix, reply, post, got: {mode}")
        values["initiative_mode"] = mode
        trigger = (os.getenv("INITIATIVE_TRIGGER") or cls.initiative_trigger).strip().lower()
        if trigger not in ("timer", "activity"):
            raise ValueError(f"INITIATIVE_TRIGGER must be timer or activity, got: {trigger}")
        values["initiative_trigger"] = trigger
        values["initiative_excluded"] = cls.parse_providers(os.getenv("INITIATIVE_EXCLUDED"))
        limits = {
            # name: (minimum, maximum)
            "reply_share": (0, 100),
            "interval_min": (1, 7 * 24 * 60),
            "interval_max": (1, 7 * 24 * 60),
            "daily_limit": (0, 1000),
            "min_new_messages": (0, 1000),
            "recent_window": (0, 7 * 24 * 60),
            "cooldown_after_bot": (0, 7 * 24 * 60),
            "context_messages": (1, 500),
            "min_score": (0, 10),
            "burst_messages": (1, 500),
            "burst_minutes": (1, 24 * 60),
            "reactions_per_day": (0, 100),
            "revive_hours": (0, 7 * 24),
        }
        for name, (low, high) in limits.items():
            key = f"initiative_{name}"
            value = cls._get_int_env(key.upper(), default=getattr(cls, key))
            if not low <= value <= high:
                raise ValueError(f"{key.upper()} must be between {low} and {high}, got: {value}")
            values[key] = value
        raw_hours = os.getenv("INITIATIVE_ACTIVE_HOURS")
        hours = normalize_active_hours(raw_hours) if raw_hours and raw_hours.strip() \
            else cls.initiative_active_hours
        if hours is None:
            raise ValueError(f"INITIATIVE_ACTIVE_HOURS must look like 10-23, got: {raw_hours}")
        values["initiative_active_hours"] = hours
        timezone = (os.getenv("INITIATIVE_TIMEZONE") or "").strip()
        if timezone:
            timezone = cls._get_validated_timezone_env("INITIATIVE_TIMEZONE", default=None) or ""
        values["initiative_timezone"] = timezone
        model = (os.getenv("INITIATIVE_MODEL") or "").strip()
        values["initiative_model"] = "" if model.lower() in ("", "-", "default") else model
        raw_tokens = (os.getenv("INITIATIVE_MAX_TOKENS") or "").strip()
        if raw_tokens:
            tokens = cls._get_int_env("INITIATIVE_MAX_TOKENS", default=0)
            cls._validate_positive("INITIATIVE_MAX_TOKENS", tokens)
            values["initiative_max_tokens"] = tokens
        else:
            values["initiative_max_tokens"] = None
        values["initiative_temperature"] = cls._get_temperature_env(
            "INITIATIVE_TEMPERATURE", default=None
        )
        return values

    @staticmethod
    def _get_summary_reasoning_env(key: str, default: str) -> str:
        """Reasoning effort of summaries: "default" (not sent) or an effort level."""
        value = (os.getenv(key) or "").strip().lower() or default
        valid = {"default", "none", "minimal", "low", "medium", "high", "xhigh", "max"}
        if value not in valid:
            raise ValueError(f"{key} must be one of {sorted(valid)}, got: {value}")
        return value
    
    @staticmethod
    def _get_reasoning_effort_env(key: str) -> Optional[str]:
        """
        Get reasoning effort from environment.

        Empty value or "default" -> None (the parameter is not sent).

        Raises:
            ValueError: If the value is not a known effort level
        """
        value = os.getenv(key, "").strip().lower() or None
        if value == "default":
            return None
        # Keep in sync with OpenAIClient._VALID_REASONING_EFFORTS
        valid = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
        if value is not None and value not in valid:
            raise ValueError(
                f"{key} must be empty, 'default' or one of {sorted(valid)}, got: {value}"
            )
        return value

    @staticmethod
    def parse_providers(raw: Optional[str]) -> List[str]:
        """
        Parse a list of OpenRouter provider slugs (comma or whitespace separated).
        Empty value or "default" -> empty list (no provider routing).
        Duplicates are removed, order is preserved.
        """
        if raw is None:
            return []
        value = raw.strip()
        if not value or value.lower() in ("default", "reset", "none", "-"):
            return []
        result: List[str] = []
        for item in re.split(r"[,\s]+", value):
            item = item.strip()
            if item and item not in result:
                result.append(item)
        return result

    @staticmethod
    def _get_temperature_env(key: str, default: float) -> float:
        """
        Get sampling temperature from environment (float in range 0.0 - 2.0).
        
        Raises:
            ValueError: If the value is not a number or is out of range
        """
        raw = os.getenv(key)
        if raw is None or not raw.strip():
            return default
        try:
            value = float(raw.strip().replace(",", "."))
        except ValueError:
            raise ValueError(f"{key} must be a number, got: {raw}")
        if not 0.0 <= value <= 2.0:
            raise ValueError(f"{key} must be between 0.0 and 2.0, got: {value}")
        return value
    
    @staticmethod
    def _get_required_env(key: str) -> str:
        """
        Get required environment variable.
        
        Args:
            key: Environment variable name
            
        Returns:
            str: Environment variable value
            
        Raises:
            ValueError: If environment variable is not set or empty
        """
        value = os.getenv(key)
        if not value:
            raise ValueError(f"Required environment variable '{key}' is not set")
        return value
    
    @staticmethod
    def _get_required_int_env(key: str) -> int:
        """
        Get required integer environment variable.
        
        Args:
            key: Environment variable name
            
        Returns:
            int: Environment variable value as integer
            
        Raises:
            ValueError: If environment variable is not set, empty, or not a valid integer
        """
        value = Config._get_required_env(key)
        try:
            return int(value)
        except ValueError:
            raise ValueError(f"Environment variable '{key}' must be a valid integer, got: {value}")
    
    @staticmethod
    def _get_int_env(key: str, default: int) -> int:
        """
        Get optional integer environment variable with default.
        
        Args:
            key: Environment variable name
            default: Default value if not set
            
        Returns:
            int: Environment variable value as integer or default
            
        Raises:
            ValueError: If environment variable is set but not a valid integer
        """
        value = os.getenv(key)
        if value is None:
            return default
        try:
            return int(value)
        except ValueError:
            raise ValueError(f"Environment variable '{key}' must be a valid integer, got: {value}")
    
    @staticmethod
    def _get_bool_env(key: str, default: bool) -> bool:
        """
        Get optional boolean environment variable with default.
        
        Args:
            key: Environment variable name
            default: Default value if not set
            
        Returns:
            bool: Environment variable value as boolean or default
        """
        value = os.getenv(key)
        if value is None:
            return default
        return value.lower() in ("true", "1", "yes", "on")
    
    @staticmethod
    def _validate_positive(key: str, value: int) -> None:
        """
        Validate that a value is positive.
        
        Args:
            key: Parameter name for error message
            value: Value to validate
            
        Raises:
            ValueError: If value is not positive
        """
        if value <= 0:
            raise ValueError(f"Parameter '{key}' must be positive, got: {value}")
    
    @staticmethod
    def _get_validated_timezone_env(key: str, default: Optional[str]) -> Optional[str]:
        """
        Get and validate timezone environment variable.
        
        Args:
            key: Environment variable name
            default: Default value if not set
            
        Returns:
            Optional[str]: Valid timezone identifier or None (UTC)
            
        Logs warning if invalid timezone provided.
        """
        value = os.getenv(key)
        if value is None:
            return default
        
        try:
            import pytz
            pytz.timezone(value)  # Validate timezone exists
            return value
        except pytz.exceptions.UnknownTimeZoneError:
            logger.warning(f"Invalid timezone '{value}', defaulting to UTC")
            return None
