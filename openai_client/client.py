"""
OpenAI client for analyzing Telegram messages.
"""
import base64
import logging
import re
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional
from openai import AsyncOpenAI, RateLimitError, APIConnectionError
from openai import APIError as OpenAIAPIError
from config.settings import normalize_web_search_engine
from database.models import MessageModel
from utils.timezone_helper import format_datetime, convert_to_timezone
from utils.message_formatter import MessageFormatter
from .prompts import (
    DEFAULT_ANALYSIS_PERSONA,
    DEFAULT_PERSONA,
    QUESTION_CLASSIFIER_SYSTEM_PROMPT,
    IMAGE_DESCRIPTION_SYSTEM_PROMPT,
    WEB_SEARCH_RULE_SUFFIX,
    build_analysis_system_prompt,
    build_analysis_user_prompt,
    build_question_with_context_system_prompt,
    build_simple_question_system_prompt,
    build_question_user_prompt,
    build_aliases_block,
    build_genders_block,
    build_thread_system_prompt,
    build_summary_user_prompt,
    build_thread_summary_block,
    build_initiative_system_prompt,
    build_initiative_user_prompt,
    INITIATIVE_POST,
    INITIATIVE_REPLY,
    INITIATIVE_SKIP,
    INITIATIVE_REACT,
    INITIATIVE_ALLOWED_REACTIONS,
    PROMPT_TEXT_DEFAULTS,
    PROMPT_TEXT_PLACEHOLDERS,
    SUMMARY_COMPRESS_SYSTEM_PROMPT,
    SUMMARY_SHORTER_NOTE,
    THREAD_SUMMARY_SYSTEM_PROMPT,
    THREAD_TITLE_SYSTEM_PROMPT,
)


logger = logging.getLogger(__name__)


class OpenAIClientError(Exception):
    """OpenAI client error."""
    pass


class OpenAIClient:
    """Client for interacting with OpenAI API to analyze messages."""
    
    def __init__(self, api_key: str, base_url: str = None, model: str = "gpt-4o-mini", classifier_model: str = "deepseek/deepseek-chat", max_tokens: int = 4000, inline_max_tokens: int = 500, timezone: Optional[str] = None, vision_model: str = "google/gemini-2.5-flash", vision_enabled: bool = True, vision_max_tokens: int = 2000, web_search_enabled: bool = False, web_search_engine: str = "exa", web_search_max_results: int = 3, web_search_max_total_results: int = 3, web_search_context_size: str = "low", reasoning_effort: Optional[str] = None, inline_reasoning_effort: Optional[str] = None, inline_context_messages: int = 10, temperature: float = 0.7, inline_temperature: float = 0.8, persona: Optional[str] = None, providers: Optional[list] = None, analysis_persona: Optional[str] = None, simple_persona: Optional[str] = None):
        """
        Initialize OpenAI client.
        
        Args:
            api_key: OpenAI API key
            base_url: Optional base URL for API (defaults to OpenAI's endpoint)
            model: Model to use for analysis
            classifier_model: Model to use for question classification
            max_tokens: Maximum tokens for API requests (analysis)
            inline_max_tokens: Maximum tokens for inline question answers
            timezone: Optional IANA timezone identifier for timestamp formatting
            vision_model: Model to use for image recognition
            vision_enabled: Whether image recognition is enabled
            vision_max_tokens: Maximum tokens for vision API requests
            web_search_enabled: Whether OpenRouter web search server tool is attached
            web_search_engine: Search engine: auto | native | exa | perplexity | firecrawl | parallel
                or any other OpenRouter engine name
            web_search_max_results: Max results per single search call
            web_search_max_total_results: Max total results across all search calls in a request
            web_search_context_size: Context size per result: low | medium | high
            reasoning_effort: Optional OpenRouter ``reasoning.effort`` for analysis requests
                (none | minimal | low | medium | high | xhigh | max). None = provider default.
            inline_reasoning_effort: Same as reasoning_effort, for /ask answers.
                None = provider default.
            inline_context_messages: How many chat messages before and after the quoted
                message (or the last N without a quote) are used as context for answers
            temperature: Sampling temperature for analysis requests (0.0 - 2.0)
            inline_temperature: Sampling temperature for /ask answers (0.0 - 2.0)
            persona: Main bot persona (role and style) of answers and threads.
                None/empty = DEFAULT_PERSONA
            analysis_persona: Persona of chat analysis. None/empty = DEFAULT_ANALYSIS_PERSONA
            simple_persona: Persona of general questions without chat context.
                None/empty = the main persona
        """
        import httpx
        # Read timeout resets on each chunk received, so long generation won't be interrupted
        self._timeout = httpx.Timeout(connect=30.0, read=60.0, write=30.0, pool=30.0)
        self._api_key = api_key
        self._base_url = base_url
        self.client = self._build_client(api_key, base_url)
        self.model = model
        self.default_model = model  # Store default for reference
        self.classifier_model = classifier_model
        self.max_tokens = max_tokens
        self.inline_max_tokens = inline_max_tokens
        self.timezone = timezone
        self.vision_model = vision_model
        self.vision_enabled = vision_enabled
        self.vision_max_tokens = vision_max_tokens
        # Web search (OpenRouter server tool) settings
        self.web_search_enabled = web_search_enabled
        self.web_search_engine = web_search_engine
        self.web_search_max_results = int(web_search_max_results)
        self.web_search_max_total_results = int(web_search_max_total_results)
        self.web_search_context_size = web_search_context_size
        self.reasoning_effort = self._normalize_reasoning_effort(reasoning_effort)
        self.inline_reasoning_effort = self._normalize_reasoning_effort(inline_reasoning_effort)
        if inline_context_messages <= 0:
            raise ValueError("inline_context_messages must be positive")
        self.inline_context_messages = int(inline_context_messages)
        # Telegram id of the bot itself: its saved answers are shown as BOT_AUTHOR_LABEL
        # and replies to them as "(в ответ боту)". Set in bot/main.py.
        self.bot_user_id: Optional[int] = None
        self.temperature = self._validate_temperature(temperature, "temperature")
        self.inline_temperature = self._validate_temperature(inline_temperature, "inline_temperature")
        self.persona = self._normalize_persona(persona)
        self.analysis_persona = self._normalize_persona(analysis_persona, DEFAULT_ANALYSIS_PERSONA)
        self.simple_persona = self._normalize_persona(simple_persona, "")
        # Persona of the messages the bot writes on its own ("" = the main persona)
        self.initiative_persona = ""
        # An answer may start with the addressee's name once in N answers (0 = never)
        self.name_opening_every = 5
        # Editable prompt texts (rules after the persona, analysis format, chat
        # summary prompt): attribute = setting key, default = PROMPT_TEXT_DEFAULTS
        for key, default in PROMPT_TEXT_DEFAULTS.items():
            setattr(self, key, default)
        self.providers: list = self._normalize_providers(providers)
        logger.info(
            "OpenAI client initialized",
            extra={
                "model": model,
                "classifier_model": classifier_model,
                "max_tokens": max_tokens,
                "inline_max_tokens": inline_max_tokens,
                "base_url": base_url or "default",
                "timezone": timezone or "UTC",
                "vision_model": vision_model,
                "vision_enabled": vision_enabled,
                "vision_max_tokens": vision_max_tokens,
                "web_search_enabled": web_search_enabled,
                "web_search_engine": web_search_engine,
                "web_search_max_results": self.web_search_max_results,
                "web_search_max_total_results": self.web_search_max_total_results,
                "web_search_context_size": web_search_context_size,
                "reasoning_effort": self.reasoning_effort,
                "inline_reasoning_effort": self.inline_reasoning_effort,
                "inline_context_messages": self.inline_context_messages,
                "temperature": self.temperature,
                "inline_temperature": self.inline_temperature,
                "custom_persona": self.persona != DEFAULT_PERSONA,
                "custom_analysis_persona": self.analysis_persona != DEFAULT_ANALYSIS_PERSONA,
                "custom_simple_persona": bool(self.simple_persona),
                "providers": self.providers,
            }
        )
    
    def _build_client(self, api_key: str, base_url: Optional[str]) -> AsyncOpenAI:
        """Build a new AsyncOpenAI client with given credentials."""
        kwargs = {"api_key": api_key, "timeout": self._timeout}
        if base_url:
            kwargs["base_url"] = base_url
        return AsyncOpenAI(**kwargs)
    
    @staticmethod
    def mask_api_key(api_key: Optional[str]) -> str:
        """
        Return a masked representation of the API key safe for logging/display.
        
        Examples:
            "sk-or-v1-a32cd4..."  →  "sk-or-v1…7629a"
            ""/None               →  "(not set)"
        """
        if not api_key:
            return "(not set)"
        if len(api_key) <= 12:
            return "***"
        return f"{api_key[:8]}…{api_key[-4:]}"
    
    def set_api_key(self, api_key: str) -> None:
        """
        Replace the API key. Internally rebuilds the AsyncOpenAI client.
        """
        if not api_key or not api_key.strip():
            raise ValueError("API key cannot be empty")
        self._api_key = api_key.strip()
        self.client = self._build_client(self._api_key, self._base_url)
        logger.info(
            "OpenAI API key changed",
            extra={"api_key": self.mask_api_key(self._api_key)},
        )
    
    def get_api_key(self) -> str:
        """Return the raw API key (never log or display it)."""
        return self._api_key

    def get_api_key_masked(self) -> str:
        """Return masked current API key (safe for display)."""
        return self.mask_api_key(self._api_key)
    
    def set_base_url(self, base_url: Optional[str]) -> None:
        """
        Replace the base URL. Pass empty string or None to reset to OpenAI default.
        Rebuilds the AsyncOpenAI client.
        """
        value = base_url.strip() if base_url else None
        self._base_url = value or None
        self.client = self._build_client(self._api_key, self._base_url)
        logger.info(
            "OpenAI base URL changed",
            extra={"base_url": self._base_url or "default"},
        )
    
    def get_base_url(self) -> str:
        """Return current base URL or 'default' if not set."""
        return self._base_url or "default"
    
    def set_model(self, model: str) -> None:
        """
        Change the model used for API requests.
        
        Args:
            model: New model name to use
        """
        old_model = self.model
        self.model = model
        logger.info(
            "OpenAI model changed",
            extra={"old_model": old_model, "new_model": model}
        )
    
    def get_model(self) -> str:
        """
        Get the current model name.
        
        Returns:
            Current model name
        """
        return self.model

    def set_classifier_model(self, model: str) -> None:
        """
        Change the classifier model used for question routing (CHAT/GENERAL).
        
        Args:
            model: New classifier model name
        """
        old_model = self.classifier_model
        self.classifier_model = model
        logger.info(
            "Classifier model changed",
            extra={"old_model": old_model, "new_model": model},
        )
    
    def get_classifier_model(self) -> str:
        """Get the current classifier model name."""
        return self.classifier_model
    
    def set_vision_model(self, model: str) -> None:
        """
        Change the vision model used for image description.
        
        Args:
            model: New vision model name
        """
        old_model = self.vision_model
        self.vision_model = model
        logger.info(
            "Vision model changed",
            extra={"old_model": old_model, "new_model": model},
        )
    
    def get_vision_model(self) -> str:
        """Get the current vision model name."""
        return self.vision_model

    def set_max_tokens(self, value: int) -> None:
        """Change max_tokens used for analysis requests."""
        if value <= 0:
            raise ValueError("max_tokens must be positive")
        old = self.max_tokens
        self.max_tokens = int(value)
        logger.info("max_tokens changed", extra={"old": old, "new": self.max_tokens})
    
    def get_max_tokens(self) -> int:
        """Return current max_tokens for analysis."""
        return self.max_tokens
    
    def set_inline_max_tokens(self, value: int) -> None:
        """Change max_tokens used for inline /ask answers."""
        if value <= 0:
            raise ValueError("inline_max_tokens must be positive")
        old = self.inline_max_tokens
        self.inline_max_tokens = int(value)
        logger.info("inline_max_tokens changed", extra={"old": old, "new": self.inline_max_tokens})
    
    def get_inline_max_tokens(self) -> int:
        """Return current inline_max_tokens."""
        return self.inline_max_tokens
    
    # ------------------------------------------------------------------ #
    # Temperature and persona                                            #
    # ------------------------------------------------------------------ #

    MAX_PERSONA_LENGTH = 3600

    @staticmethod
    def _validate_temperature(value, name: str = "temperature") -> float:
        """Validate temperature is a number in range [0.0, 2.0]."""
        try:
            result = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a number")
        if not 0.0 <= result <= 2.0:
            raise ValueError(f"{name} must be between 0.0 and 2.0")
        return result

    def set_temperature(self, value: float) -> None:
        """Change temperature used for analysis requests."""
        old = self.temperature
        self.temperature = self._validate_temperature(value, "temperature")
        logger.info("temperature changed", extra={"old": old, "new": self.temperature})

    def get_temperature(self) -> float:
        """Return current temperature for analysis."""
        return self.temperature

    def set_inline_temperature(self, value: float) -> None:
        """Change temperature used for inline /ask answers."""
        old = self.inline_temperature
        self.inline_temperature = self._validate_temperature(value, "inline_temperature")
        logger.info("inline_temperature changed", extra={"old": old, "new": self.inline_temperature})

    def get_inline_temperature(self) -> float:
        """Return current temperature for /ask answers."""
        return self.inline_temperature

    @classmethod
    def _normalize_persona(cls, value: Optional[str], default: str = DEFAULT_PERSONA) -> str:
        """Strip persona text; None/empty falls back to ``default``."""
        text = (value or "").strip()
        if not text:
            return default
        if len(text) > cls.MAX_PERSONA_LENGTH:
            raise ValueError(
                f"persona is too long ({len(text)} chars, max {cls.MAX_PERSONA_LENGTH})"
            )
        return text

    def set_persona(self, value: Optional[str]) -> None:
        """Change bot persona. None/empty resets to DEFAULT_PERSONA."""
        self.persona = self._normalize_persona(value)
        logger.info(
            "persona changed",
            extra={"length": len(self.persona), "is_default": self.persona == DEFAULT_PERSONA},
        )

    def get_persona(self) -> str:
        """Return current persona text."""
        return self.persona

    def is_default_persona(self) -> bool:
        """Whether the default persona is in use."""
        return self.persona == DEFAULT_PERSONA

    def set_analysis_persona(self, value: Optional[str]) -> None:
        """Change the persona of chat analysis. None/empty resets to DEFAULT_ANALYSIS_PERSONA."""
        self.analysis_persona = self._normalize_persona(value, DEFAULT_ANALYSIS_PERSONA)
        logger.info(
            "analysis persona changed",
            extra={"length": len(self.analysis_persona),
                   "is_default": self.analysis_persona == DEFAULT_ANALYSIS_PERSONA},
        )

    def get_analysis_persona(self) -> str:
        """Return the persona of chat analysis."""
        return self.analysis_persona

    def set_simple_persona(self, value: Optional[str]) -> None:
        """Change the persona of general questions. None/empty = use the main persona."""
        self.simple_persona = self._normalize_persona(value, "")
        logger.info("simple persona changed", extra={"length": len(self.simple_persona)})

    def get_simple_persona(self) -> str:
        """Return the persona of general questions ("" = the main persona)."""
        return self.simple_persona

    def set_initiative_persona(self, value: Optional[str]) -> None:
        """Change the persona of the bot's own messages. None/empty = the main persona."""
        self.initiative_persona = self._normalize_persona(value, "")
        logger.info("initiative persona changed", extra={"length": len(self.initiative_persona)})

    def get_initiative_persona(self) -> str:
        """Return the persona of the bot's own messages ("" = the main persona)."""
        return self.initiative_persona

    @classmethod
    def _normalize_prompt_text(cls, key: str, value: Optional[str]) -> str:
        """Editable prompt text: stripped, None/empty = the default of ``key``."""
        text = cls._normalize_persona(value, PROMPT_TEXT_DEFAULTS[key])
        for placeholder in PROMPT_TEXT_PLACEHOLDERS.get(key, ()):
            if placeholder not in text:
                raise ValueError(f"{key} must contain {placeholder}")
        return text

    def set_prompt_text(self, key: str, value: Optional[str]) -> None:
        """Change an editable prompt text (see PROMPT_TEXT_DEFAULTS); empty = default."""
        text = self._normalize_prompt_text(key, value)
        setattr(self, key, text)
        logger.info(f"{key} changed: {len(text)} chars, default={text == PROMPT_TEXT_DEFAULTS[key]}")

    def get_prompt_text(self, key: str) -> str:
        """Current editable prompt text."""
        return getattr(self, key)

    def set_vision_max_tokens(self, value: int) -> None:
        """Change max_tokens used for vision image descriptions."""
        if value <= 0:
            raise ValueError("vision_max_tokens must be positive")
        old = self.vision_max_tokens
        self.vision_max_tokens = int(value)
        logger.info("vision_max_tokens changed", extra={"old": old, "new": self.vision_max_tokens})
    
    def get_vision_max_tokens(self) -> int:
        """Return current vision_max_tokens."""
        return self.vision_max_tokens

    def set_inline_context_messages(self, value: int) -> None:
        """Change how many messages around the quote are used as context for /ask answers."""
        if value <= 0:
            raise ValueError("inline_context_messages must be positive")
        old = self.inline_context_messages
        self.inline_context_messages = int(value)
        logger.info(
            "inline_context_messages changed",
            extra={"old": old, "new": self.inline_context_messages},
        )

    def get_inline_context_messages(self) -> int:
        """Return N: messages before/after the quote (or last N) used as /ask context."""
        return self.inline_context_messages

    def set_name_opening_every(self, value: int) -> None:
        """An answer may start with a name once in N answers; 0 = never."""
        if value < 0:
            raise ValueError("name_opening_every must be 0 or positive")
        self.name_opening_every = int(value)
        logger.info(f"name_opening_every changed: {self.name_opening_every}")

    def get_name_opening_every(self) -> int:
        """Once in how many answers an answer may start with a name (0 = never)."""
        return self.name_opening_every

    # ------------------------------------------------------------------ #
    # Reasoning control (OpenRouter ``reasoning`` request parameter)     #
    # ------------------------------------------------------------------ #

    _VALID_REASONING_EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}

    @classmethod
    def _normalize_reasoning_effort(cls, value: Optional[str]) -> Optional[str]:
        """Validate effort; empty value / "default" means "do not send"."""
        if value is None:
            return None
        value = value.strip().lower()
        if value in ("", "default"):
            return None
        if value not in cls._VALID_REASONING_EFFORTS:
            raise ValueError(
                f"reasoning_effort must be one of {sorted(cls._VALID_REASONING_EFFORTS)} "
                f"or empty, got: {value}"
            )
        return value

    def set_reasoning_effort(self, value: Optional[str]) -> None:
        """Change reasoning effort for analysis. None/"" resets to provider default."""
        old = self.reasoning_effort
        self.reasoning_effort = self._normalize_reasoning_effort(value)
        logger.info(
            "reasoning_effort changed",
            extra={"old": old, "new": self.reasoning_effort},
        )

    def get_reasoning_effort(self) -> Optional[str]:
        """Return current reasoning effort for analysis (None = provider default)."""
        return self.reasoning_effort

    def set_inline_reasoning_effort(self, value: Optional[str]) -> None:
        """Change reasoning effort for /ask answers. None/"" resets to provider default."""
        old = self.inline_reasoning_effort
        self.inline_reasoning_effort = self._normalize_reasoning_effort(value)
        logger.info(
            "inline_reasoning_effort changed",
            extra={"old": old, "new": self.inline_reasoning_effort},
        )

    def get_inline_reasoning_effort(self) -> Optional[str]:
        """Return current reasoning effort for /ask answers (None = provider default)."""
        return self.inline_reasoning_effort

    @staticmethod
    def _normalize_providers(value) -> list:
        """Normalize provider slugs to a list of unique non-empty strings."""
        if not value:
            return []
        if isinstance(value, str):
            value = re.split(r"[,\s]+", value)
        result: list = []
        for item in value:
            item = str(item).strip()
            if item and item not in result:
                result.append(item)
        return result

    def set_providers(self, value) -> None:
        """Set OpenRouter providers (sent as provider.only). Empty = off."""
        old = self.providers
        self.providers = self._normalize_providers(value)
        logger.info("providers changed", extra={"old": old, "new": self.providers})

    def get_providers(self) -> list:
        """Return the configured OpenRouter providers (empty list = not restricted)."""
        return list(self.providers)

    # ------------------------------------------------------------------ #
    # Per-group overrides                                                #
    # ------------------------------------------------------------------ #

    # Setting key (services/settings_service.py) -> client attribute it overrides
    GROUP_OVERRIDE_ATTRS = {
        "openai_model": "model",
        "classifier_model": "classifier_model",
        "vision_model": "vision_model",
        "vision_enabled": "vision_enabled",
        "vision_max_tokens": "vision_max_tokens",
        "max_tokens": "max_tokens",
        "temperature": "temperature",
        "reasoning_effort": "reasoning_effort",
        "inline_max_tokens": "inline_max_tokens",
        "inline_temperature": "inline_temperature",
        "inline_reasoning_effort": "inline_reasoning_effort",
        "inline_context_messages": "inline_context_messages",
        "inline_name_opening_every": "name_opening_every",
        "web_search_enabled": "web_search_enabled",
        "web_search_engine": "web_search_engine",
        "web_search_max_results": "web_search_max_results",
        "web_search_max_total_results": "web_search_max_total_results",
        "web_search_context_size": "web_search_context_size",
        "persona": "persona",
        "analysis_persona": "analysis_persona",
        "simple_persona": "simple_persona",
        "initiative_persona": "initiative_persona",
        # Editable prompt texts (PROMPT_TEXT_DEFAULTS)
        **{key: key for key in PROMPT_TEXT_DEFAULTS},
        # Connection: requests of the scope go through its own AsyncOpenAI client
        "openai_api_key": "_api_key",
        "openai_base_url": "_base_url",
        "openrouter_providers": "providers",
    }

    # AsyncOpenAI clients of scopes with their own connection, by (api_key, base_url)
    MAX_SCOPE_CLIENTS = 32

    def effective(self, overrides: Optional[Mapping[str, Any]] = None) -> SimpleNamespace:
        """
        Settings for one request: the client's values with a group's overrides on top.

        Args:
            overrides: {setting key: value} of a group (see GROUP_OVERRIDE_ATTRS);
                unknown keys are ignored.

        Returns:
            Namespace with the client attribute names (model, persona, ...).
        """
        values = {attr: getattr(self, attr, None) for attr in self.GROUP_OVERRIDE_ATTRS.values()}
        for key, value in (overrides or {}).items():
            attr = self.GROUP_OVERRIDE_ATTRS.get(key)
            if attr is None:
                continue
            if attr in ("reasoning_effort", "inline_reasoning_effort"):
                value = self._normalize_reasoning_effort(value)
            elif attr == "persona":
                value = self._normalize_persona(value)
            elif attr == "analysis_persona":
                value = self._normalize_persona(value, DEFAULT_ANALYSIS_PERSONA)
            elif attr in ("simple_persona", "initiative_persona"):
                value = self._normalize_persona(value, "")
            elif attr in PROMPT_TEXT_DEFAULTS:
                try:
                    value = self._normalize_prompt_text(attr, value)
                except ValueError:
                    # A broken saved text must not break requests: use the global one
                    continue
            elif attr == "_base_url":
                # "" = the standard OpenAI endpoint, like the global setting
                value = (value or "").strip() or None
            elif attr == "providers":
                value = self._normalize_providers(value)
            values[attr] = value
        # General questions without their own persona use the main one. The
        # closer value wins: the scope's own main persona beats the global
        # persona of general questions.
        # The persona of the bot's own messages follows the same rule.
        for attr in ("simple_persona", "initiative_persona"):
            own = bool(values.get(attr)) and attr in (overrides or {})
            if not own and ("persona" in (overrides or {}) or not values.get(attr)):
                values[attr] = values["persona"]
        return SimpleNamespace(**values)

    def _client_for(self, settings=None):
        """
        AsyncOpenAI client for the connection of ``settings`` (result of ``effective``).

        The client's own connection uses ``self.client``; a scope with its own
        API key or base URL gets a cached client of its own.
        """
        if settings is None:
            return self.client
        own = (getattr(self, "_api_key", None), getattr(self, "_base_url", None))
        wanted = (getattr(settings, "_api_key", own[0]), getattr(settings, "_base_url", own[1]))
        if wanted == own:
            return self.client
        cache = self.__dict__.setdefault("_scope_clients", {})
        client = cache.get(wanted)
        if client is None:
            if len(cache) >= self.MAX_SCOPE_CLIENTS:
                cache.clear()
            client = self._build_client(*wanted)
            cache[wanted] = client
            logger.info(
                "OpenAI client built for a scope connection",
                extra={"api_key": self.mask_api_key(wanted[0]), "base_url": wanted[1] or "default"},
            )
        return client

    def _provider_body(self, providers: Optional[list] = None) -> dict:
        """
        Return OpenRouter ``provider`` routing object, or {} when no providers are set.

        Args:
            providers: Providers of a scope (see ``effective``); None = the client's
        """
        if providers is None:
            providers = getattr(self, "providers", None)
        if not providers or not isinstance(providers, list):
            return {}
        return {"provider": {"only": list(providers)}}

    def _extra_body_kwargs(
        self,
        reasoning_effort: Optional[str],
        web_tool: Optional[dict] = None,
        providers: Optional[list] = None,
    ) -> dict:
        """
        Build ``extra_body`` kwargs for chat.completions.create.

        Merges the OpenRouter web search tool and the ``reasoning`` parameter
        so they do not overwrite each other. Returns an empty dict when there is
        nothing to send, which keeps requests identical to the previous behaviour.
        ``providers`` are the providers of a scope; None = the client's.
        """
        body: dict = {}
        if web_tool is not None:
            body["tools"] = [web_tool]
        if reasoning_effort:
            body["reasoning"] = {"effort": reasoning_effort}
        body.update(self._provider_body(providers))
        return {"extra_body": body} if body else {}

    # ------------------------------------------------------------------ #
    # Web Search (OpenRouter server tool) configuration                  #
    # ------------------------------------------------------------------ #

    # Perplexity accepts max_results 1-20 (other engines 1-25)
    _PERPLEXITY_MAX_RESULTS = 20
    _VALID_WEB_CONTEXT_SIZES = {"low", "medium", "high"}

    def set_web_search_enabled(self, enabled: bool) -> None:
        """Enable or disable attaching the OpenRouter web search tool."""
        old = self.web_search_enabled
        self.web_search_enabled = bool(enabled)
        logger.info(
            "web_search_enabled changed",
            extra={"old": old, "new": self.web_search_enabled},
        )

    def get_web_search_enabled(self) -> bool:
        """Return current web_search_enabled flag."""
        return self.web_search_enabled

    def set_web_search_engine(self, engine: str) -> None:
        """Change the search engine used by the OpenRouter web search tool."""
        if not engine:
            raise ValueError("engine cannot be empty")
        normalized = normalize_web_search_engine(engine)
        if normalized is None:
            raise ValueError(f"invalid engine name: {engine!r}")
        engine = normalized
        old = self.web_search_engine
        self.web_search_engine = engine
        logger.info(
            "web_search_engine changed",
            extra={"old": old, "new": engine},
        )

    def get_web_search_engine(self) -> str:
        """Return current web search engine."""
        return self.web_search_engine

    def set_web_search_max_results(self, value: int) -> None:
        """Change max results per single search call (1..25)."""
        if value <= 0:
            raise ValueError("web_search_max_results must be positive")
        if value > 25:
            raise ValueError("web_search_max_results must be <= 25")
        old = self.web_search_max_results
        self.web_search_max_results = int(value)
        logger.info(
            "web_search_max_results changed",
            extra={"old": old, "new": self.web_search_max_results},
        )

    def get_web_search_max_results(self) -> int:
        """Return max results per single search call."""
        return self.web_search_max_results

    def set_web_search_max_total_results(self, value: int) -> None:
        """Change max total results across all search calls in a single request."""
        if value <= 0:
            raise ValueError("web_search_max_total_results must be positive")
        old = self.web_search_max_total_results
        self.web_search_max_total_results = int(value)
        logger.info(
            "web_search_max_total_results changed",
            extra={"old": old, "new": self.web_search_max_total_results},
        )

    def get_web_search_max_total_results(self) -> int:
        """Return max total results across all search calls."""
        return self.web_search_max_total_results

    def set_web_search_context_size(self, value: str) -> None:
        """Change search_context_size: low | medium | high."""
        if not value:
            raise ValueError("context_size cannot be empty")
        value = value.strip().lower()
        if value not in self._VALID_WEB_CONTEXT_SIZES:
            raise ValueError(
                f"context_size must be one of {sorted(self._VALID_WEB_CONTEXT_SIZES)}, "
                f"got: {value}"
            )
        old = self.web_search_context_size
        self.web_search_context_size = value
        logger.info(
            "web_search_context_size changed",
            extra={"old": old, "new": value},
        )

    def get_web_search_context_size(self) -> str:
        """Return current search context size."""
        return self.web_search_context_size

    def _build_web_search_tool(self, settings=None) -> Optional[dict]:
        """
        Build the OpenRouter web search server tool spec if enabled.
        
        Args:
            settings: Result of ``effective()`` for a group; None = client values

        Returns:
            The tool dict ready to be put into ``tools=[...]``, or None if
            web search is disabled.
        """
        s = settings if settings is not None else self
        if not s.web_search_enabled:
            return None
        max_results = s.web_search_max_results
        if s.web_search_engine == "perplexity":
            max_results = min(max_results, self._PERPLEXITY_MAX_RESULTS)
        return {
            "type": "openrouter:web_search",
            "parameters": {
                "engine": s.web_search_engine,
                "max_results": max_results,
                "max_total_results": s.web_search_max_total_results,
                "search_context_size": s.web_search_context_size,
            },
        }

    def _current_date_hint(self) -> str:
        """
        Return a short system-prompt suffix telling the model the current date.
        
        This is important when the web search tool is attached because Exa
        (and keyword-based engines in general) may surface outdated pages.
        Without a date anchor, the model faithfully parrots the dates it
        sees in the search snippets and confidently reports e.g. "today is
        22 May 2024" while actually answering in 2026. The hint uses the
        client's configured timezone so "today" matches the user's locale.
        """
        try:
            now_utc = datetime.utcnow().replace(tzinfo=None)
            # ``convert_to_timezone`` handles None timezone → UTC and unknown
            # identifiers → UTC with a warning, so we never raise here.
            localized = convert_to_timezone(now_utc, self.timezone)
            today = localized.strftime("%Y-%m-%d")
            tz_label = self.timezone or "UTC"
        except Exception as e:
            logger.warning(f"Failed to compute current date hint: {e}")
            today = datetime.utcnow().strftime("%Y-%m-%d")
            tz_label = "UTC"
        
        return (
            "\n\nСЕГОДНЯШНЯЯ ДАТА: "
            f"{today} ({tz_label}). "
            "Если найденные в веб-поиске материалы датированы более ранним "
            "периодом, явно оговаривай это и указывай, что данные могут быть "
            "устаревшими. Не выдавай устаревшие факты за сегодняшние."
        )

    @staticmethod
    def _extract_annotations(response) -> list:
        """
        Extract web search URL citations from the assistant message.
        
        OpenRouter puts them in ``choices[0].message.annotations`` as a list
        of ``{"type": "url_citation", "url_citation": {...}}``. Some providers
        also tuck them into ``reasoning_details``. We pick them up from both.
        """
        citations = []
        try:
            dump = response.model_dump() if hasattr(response, "model_dump") else {}
            choices = dump.get("choices") or []
            if not choices:
                return citations
            msg = choices[0].get("message") or {}
            
            for ann in msg.get("annotations") or []:
                if not isinstance(ann, dict):
                    continue
                if ann.get("type") == "url_citation":
                    cit = ann.get("url_citation") or {}
                    url = cit.get("url")
                    if url:
                        citations.append({
                            "url": url,
                            "title": cit.get("title") or "",
                        })
        except Exception as e:
            logger.warning(f"Failed to extract web search annotations: {e}")
        return citations

    # Marker that prefixes the "sources" footer appended to web-search
    # answers. Used both when formatting (see _format_sources_block) and
    # when deciding whether to disable Telegram's link preview on the
    # outgoing message.
    SOURCES_BLOCK_MARKER = "Источники:"

    @staticmethod
    def _format_sources_block(citations: list, max_items: int = 3) -> str:
        """
        Render a short Markdown "Источники" footer from url_citation entries.
        
        Deduplicates by URL, truncates to ``max_items`` and escapes markdown
        characters in titles via MessageFormatter's username-safe rules.
        Returns an empty string if there are no citations.
        """
        if not citations:
            return ""
        
        seen = set()
        unique = []
        for c in citations:
            url = c.get("url")
            if not url or url in seen:
                continue
            seen.add(url)
            unique.append(c)
            if len(unique) >= max_items:
                break
        
        if not unique:
            return ""
        
        lines = ["", OpenAIClient.SOURCES_BLOCK_MARKER]
        for i, c in enumerate(unique, start=1):
            title = (c.get("title") or c["url"]).strip()
            # Keep titles short — Telegram lines get unwieldy otherwise.
            if len(title) > 80:
                title = title[:77] + "..."
            # Escape markdown link syntax inside title text.
            title = title.replace("[", "(").replace("]", ")")
            lines.append(f"{i}. [{title}]({c['url']})")
        return "\n".join(lines)

    @staticmethod
    def _log_web_search_usage(method: str, response) -> None:
        """Log web search request count from usage.server_tool_use if present."""
        try:
            usage = getattr(response, "usage", None)
            if usage is None:
                return
            # Try attribute style first, then dict/dump.
            stu = getattr(usage, "server_tool_use", None)
            count = None
            if stu is not None:
                count = getattr(stu, "web_search_requests", None)
            if count is None:
                dump = response.model_dump() if hasattr(response, "model_dump") else {}
                count = (
                    (dump.get("usage") or {})
                    .get("server_tool_use", {})
                    .get("web_search_requests")
                )
            if count:
                logger.info(
                    "Web search tool used",
                    extra={"method": method, "web_search_requests": count},
                )
        except Exception as e:
            logger.debug(f"Failed to log web search usage: {e}")

    # ------------------------------------------------------------------ #
    # Main-model completion with a retry on empty / cut-off answers      #
    # ------------------------------------------------------------------ #

    # finish_reason values meaning the answer is missing or cut off:
    # "length" - max_tokens exhausted (reasoning tokens count against it),
    # "content_filter" - provider moderation stopped the output.
    _BAD_FINISH_REASONS = {"length", "content_filter"}

    # A cut-off answer at least this long is still shown to the user;
    # shorter fragments (a few characters) are treated as no answer.
    MIN_TRUNCATED_ANSWER_CHARS = 200

    @staticmethod
    def _response_diagnostics(response) -> str:
        """
        One-line summary of a completion for logs.

        Values go into the message text itself because the log format
        does not print ``extra`` fields.
        """
        try:
            dump = response.model_dump() if hasattr(response, "model_dump") else {}
            if not isinstance(dump, dict):
                dump = {}
            choices = dump.get("choices") or [{}]
            choice = choices[0] or {}
            msg = choice.get("message") or {}
            usage = dump.get("usage") or {}
            details = usage.get("completion_tokens_details") or {}
            content = msg.get("content") or ""
            reasoning = msg.get("reasoning") or ""
            return (
                f"model={dump.get('model')} provider={dump.get('provider')} "
                f"finish_reason={choice.get('finish_reason')} "
                f"native_finish_reason={choice.get('native_finish_reason')} "
                f"refusal={bool(msg.get('refusal'))} "
                f"content_len={len(content)} reasoning_len={len(reasoning)} "
                f"prompt_tokens={usage.get('prompt_tokens')} "
                f"completion_tokens={usage.get('completion_tokens')} "
                f"reasoning_tokens={details.get('reasoning_tokens')} "
                f"error={dump.get('error')}"
            )
        except Exception as e:
            return f"(diagnostics unavailable: {e})"

    @classmethod
    def _answer_status(cls, response) -> tuple:
        """Return (content, finish_reason, is_bad) for the first choice."""
        choice = response.choices[0] if response.choices else None
        message = getattr(choice, "message", None) if choice is not None else None
        content = getattr(message, "content", None) if message is not None else None
        if not isinstance(content, str):
            content = None
        finish_reason = getattr(choice, "finish_reason", None) if choice is not None else None
        is_bad = not (content and content.strip()) or finish_reason in cls._BAD_FINISH_REASONS
        return content, finish_reason, is_bad

    @classmethod
    def _usable_after_failure(cls, content: Optional[str], finish_reason) -> Optional[str]:
        """Keep a long answer cut by max_tokens; drop empty, filtered or tiny ones."""
        if (
            content
            and finish_reason == "length"
            and len(content.strip()) >= cls.MIN_TRUNCATED_ANSWER_CHARS
        ):
            return content
        return None

    async def _create_main_completion(
        self,
        method: str,
        request_kwargs: dict,
        reasoning_effort: Optional[str],
        client=None,
    ) -> tuple:
        """
        Call the main model and retry once with reasoning disabled when the
        answer is empty or cut off (finish_reason "length" / "content_filter").

        Reasoning text is never used as an answer: it is the model's draft
        and must not reach the chat.

        ``reasoning_effort`` is the effort the request was built with; when it
        is already "none" a retry would be identical and is skipped.

        ``client`` is the AsyncOpenAI client of the scope (see ``_client_for``);
        None = ``self.client``.

        Returns:
            (response, content). ``content`` is None when no usable answer
            was produced; ``response`` is the last response received.
        """
        api = client or self.client
        response = await api.chat.completions.create(**request_kwargs)
        content, finish_reason, is_bad = self._answer_status(response)
        logger.info(f"{method} response: {self._response_diagnostics(response)}")
        if not is_bad:
            return response, content

        if reasoning_effort == "none":
            # Reasoning is already off, a retry would send the same request.
            logger.error(
                f"{method}: empty or cut-off answer (finish_reason={finish_reason}), "
                "reasoning already disabled, not retrying"
            )
            return response, self._usable_after_failure(content, finish_reason)

        logger.warning(
            f"{method}: empty or cut-off answer (finish_reason={finish_reason}), "
            "retrying with reasoning disabled"
        )
        retry_kwargs = dict(request_kwargs)
        extra_body = dict(retry_kwargs.get("extra_body") or {})
        extra_body["reasoning"] = {"effort": "none"}
        retry_kwargs["extra_body"] = extra_body

        retry = await api.chat.completions.create(**retry_kwargs)
        retry_content, retry_finish, retry_bad = self._answer_status(retry)
        logger.info(f"{method} retry response: {self._response_diagnostics(retry)}")
        if not retry_bad:
            return retry, retry_content

        logger.error(
            f"{method}: retry also returned empty or cut-off answer "
            f"(finish_reason={retry_finish})"
        )
        return retry, self._usable_after_failure(retry_content, retry_finish)
    
    async def analyze_messages(
        self,
        messages: List[MessageModel],
        genders: Optional[Dict[str, str]] = None,
        aliases: Optional[Dict[str, List[str]]] = None,
        reply_authors: Optional[Dict[int, tuple]] = None,
        overrides: Optional[Mapping[str, Any]] = None
    ) -> str:
        """
        Analyze messages using OpenAI API.
        
        Args:
            messages: List of messages to analyze
            genders: Optional mapping "display name -> 'f' | 'm'" of known participants
            aliases: Optional mapping "display name -> names used in the chat"
            reply_authors: Optional {message_id: (user_id, username)} of reply
                targets that are not in ``messages``
            overrides: Optional settings of the analysed group (see ``effective``)

        Returns:
            Analysis result as formatted text
            
        Raises:
            APIError: If OpenAI API returns an error
            RateLimitError: If rate limit is exceeded
            APIConnectionError: If connection to API fails
        """
        if not messages:
            logger.warning("No messages provided for analysis")
            return "Нет сообщений для анализа."
        
        try:
            s = self.effective(overrides)
            messages_text = self._format_messages_for_prompt(messages, reply_authors)
            prompt = build_analysis_user_prompt(
                messages_text,
                build_genders_block(genders),
                build_aliases_block(aliases),
                format_rules=s.analysis_format
            )
            
            logger.info(
                "Sending analysis request to OpenAI",
                extra={
                    "message_count": len(messages),
                    "prompt_length": len(prompt)
                }
            )
            
            response, analysis = await self._create_main_completion("analyze_messages", dict(
                model=s.model,
                messages=[
                    {"role": "system", "content": build_analysis_system_prompt(s.analysis_persona)},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=s.max_tokens,
                temperature=s.temperature,
                **self._extra_body_kwargs(s.reasoning_effort, providers=s.providers)
            ), s.reasoning_effort, client=self._client_for(s))
            
            # Post-process: escape underscores in @username mentions
            if analysis:
                analysis = MessageFormatter.escape_usernames_markdown(analysis)
            
            logger.info(
                "Analysis completed successfully",
                extra={
                    "tokens_used": response.usage.total_tokens,
                    "response_length": len(analysis) if analysis else 0
                }
            )
            
            return analysis or "Не удалось получить анализ."
            
        except RateLimitError as e:
            logger.error("OpenAI rate limit exceeded", exc_info=True)
            raise OpenAIClientError(
                "Превышен лимит запросов к OpenAI API. Попробуй позже."
            ) from e
            
        except APIConnectionError as e:
            logger.error("Failed to connect to OpenAI API", exc_info=True)
            raise OpenAIClientError(
                "Не удалось подключиться к OpenAI API. Проверь соединение."
            ) from e
            
        except OpenAIAPIError as e:
            logger.error("OpenAI API error", exc_info=True)
            raise OpenAIClientError(
                f"Ошибка OpenAI API: {str(e)}"
            ) from e
            
        except Exception as e:
            logger.error("Unexpected error during analysis", exc_info=True)
            raise OpenAIClientError(
                f"Неожиданная ошибка при анализе: {str(e)}"
            ) from e
    
    # Author label of the bot's own saved answers in chat logs
    BOT_AUTHOR_LABEL = "ТЫ (бот)"

    def is_bot_message(self, msg: MessageModel) -> bool:
        """Whether the message is a saved answer of the bot itself."""
        return self.bot_user_id is not None and msg.user_id == self.bot_user_id

    def _author_label(self, msg: MessageModel) -> str:
        return self.BOT_AUTHOR_LABEL if self.is_bot_message(msg) else msg.username

    def _build_reply_suffix(
        self,
        msg: MessageModel,
        by_id: Dict[tuple, MessageModel],
        reply_authors: Optional[Dict[int, tuple]] = None
    ) -> str:
        """
        Return " (в ответ на <автор>)" or " (в ответ боту)" for a reply.

        The author is taken from the selected messages first, then from
        ``reply_authors`` ({message_id: (user_id, username)}) loaded from the DB
        for replies whose target is outside the selection.
        """
        if msg.reply_to_message_id is None:
            return ""
        target = by_id.get((msg.chat_id, msg.reply_to_message_id))
        if target is not None:
            user_id, name = target.user_id, target.username
        elif reply_authors and msg.reply_to_message_id in reply_authors:
            user_id, name = reply_authors[msg.reply_to_message_id]
        else:
            return ""
        if self.bot_user_id is not None and user_id == self.bot_user_id:
            return " (в ответ боту)"
        return f" (в ответ на {name})"

    def _format_messages_for_prompt(
        self,
        messages: List[MessageModel],
        reply_authors: Optional[Dict[int, tuple]] = None
    ) -> str:
        """
        Format messages list into text for prompt.
        
        Args:
            messages: List of messages to format
            reply_authors: Optional {message_id: (user_id, username)} of reply
                targets that are not in ``messages``

        Returns:
            Formatted messages as string
        """
        sorted_messages = sorted(messages, key=lambda m: m.timestamp)
        by_id = {(m.chat_id, m.message_id): m for m in sorted_messages}
        message_lines = []
        for msg in sorted_messages:
            timestamp_str = format_datetime(msg.timestamp, self.timezone)
            reply_str = self._build_reply_suffix(msg, by_id, reply_authors)
            reactions_str = ""
            
            if msg.reactions:
                reactions_list = [f"{emoji}: {count}" for emoji, count in msg.reactions.items()]
                reactions_str = f" [Реакции: {', '.join(reactions_list)}]"
            
            message_lines.append(
                f"[{timestamp_str}] {self._author_label(msg)}{reply_str}: {msg.text}{reactions_str}"
            )
        
        return "\n".join(message_lines)
    
    async def _needs_chat_context(
        self, question: str, has_reply: bool, model: Optional[str] = None, client=None
    ) -> bool:
        """
        Determine if chat context is needed to answer the question.
        
        Args:
            question: User's question
            has_reply: Whether there is a quoted message
            model: Classifier model of the group; None = client's classifier_model
            client: AsyncOpenAI client of the group's connection; None = ``self.client``
            
        Returns:
            True if question is chat-related, False if general question
        """
        if has_reply:
            return True
        
        try:
            response = await (client or self.client).chat.completions.create(
                model=model or self.classifier_model,
                messages=[
                    {"role": "system", "content": QUESTION_CLASSIFIER_SYSTEM_PROMPT},
                    {"role": "user", "content": question}
                ],
                max_tokens=10,
                temperature=0
            )
            
            result = response.choices[0].message.content.strip().upper()
            needs_context = "GENERAL" not in result
            
            logger.debug(
                "Question classification",
                extra={
                    "question": question[:50],
                    "classification": result,
                    "needs_context": needs_context
                }
            )
            
            return needs_context
            
        except Exception as e:
            logger.warning(f"Error classifying question, using context: {e}")
            return True
    
    async def answer_question(
        self,
        question: str,
        messages: List[MessageModel],
        reply_context: Optional[str] = None,
        reply_timestamp: Optional[datetime] = None,
        asking_user: Optional[str] = None,
        image_description: Optional[str] = None,
        genders: Optional[Dict[str, str]] = None,
        aliases: Optional[Dict[str, List[str]]] = None,
        reply_authors: Optional[Dict[int, tuple]] = None,
        overrides: Optional[Mapping[str, Any]] = None,
        summary_loader: Optional[Callable[[], Awaitable[Any]]] = None
    ) -> str:
        """
        Answer user's question based on chat context.
        
        Args:
            question: User's question
            messages: List of messages for context
            reply_context: Optional context from quoted message
            reply_timestamp: Optional timestamp of quoted message for context selection
            asking_user: Optional username of the person asking
            image_description: Optional description of attached image
            genders: Optional mapping "display name -> 'f' | 'm'" of known participants
            aliases: Optional mapping "display name -> names used in the chat"
            reply_authors: Optional {message_id: (user_id, username)} of reply
                targets that are not in ``messages``
            overrides: Optional settings of the group (see ``effective``)
            summary_loader: Optional coroutine function returning the chat
                summary (SummaryModel or None); called only when the question
                needs the chat context, so general questions do not pay for
                summary updates. Without a quote the context is then every
                message of ``messages`` after the summary (at least N)

        Returns:
            Answer to the question (max 5 sentences)
            
        Raises:
            APIError: On OpenAI API error
        """
        try:
            s = self.effective(overrides)
            needs_context = await self._needs_chat_context(
                question, reply_context is not None, model=s.classifier_model,
                client=self._client_for(s),
            )
            
            if not needs_context and not image_description:
                logger.info(
                    "Question classified as general, answering without context",
                    extra={"question_length": len(question)}
                )
                asker_genders = (
                    {asking_user: genders[asking_user]}
                    if genders and asking_user in genders else None
                )
                return await self.answer_question_simple(
                    question, genders=asker_genders, overrides=overrides
                )
            
            context_count = s.inline_context_messages
            chat_summary = None
            if summary_loader is not None:
                memory = None
                try:
                    memory = await summary_loader()
                except Exception as e:
                    logger.warning(f"Failed to load the chat summary: {e}")
                if memory is not None:
                    chat_summary = memory.summary
                if reply_timestamp is None:
                    # Chat memory: every message after the summary (N to N + batch)
                    until = memory.until_id if memory is not None else 0
                    after = sum(1 for m in messages if (m.id or 0) > until)
                    context_count = max(after, context_count)
            messages_text = self._get_context_messages_text(
                messages, reply_timestamp, reply_authors,
                context_count=context_count
            )
            prompt = build_question_user_prompt(
                question, messages_text, reply_context, asking_user, image_description,
                genders_block=build_genders_block(genders),
                aliases_block=build_aliases_block(aliases),
                chat_summary=chat_summary,
                recent_openings=self._recent_bot_openings(messages),
                name_opening=self._name_opening_allowed(
                    messages, aliases, s.name_opening_every, asking_user
                )
            )
            
            logger.info(
                "Sending question request to OpenAI",
                extra={
                    "question_length": len(question),
                    "message_count": len(messages),
                    "has_reply_context": reply_context is not None,
                    "has_reply_timestamp": reply_timestamp is not None,
                    "has_image": image_description is not None
                }
            )
            
            response, answer = await self._create_main_completion("answer_question", dict(
                model=s.model,
                messages=[
                    {"role": "system", "content": build_question_with_context_system_prompt(
                        s.persona, s.answer_rules)},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=s.inline_max_tokens,
                temperature=s.inline_temperature,
                **self._extra_body_kwargs(s.inline_reasoning_effort, providers=s.providers)
            ), s.inline_reasoning_effort, client=self._client_for(s))
            
            # Post-process: escape underscores in @username mentions
            if answer:
                answer = MessageFormatter.escape_usernames_markdown(answer)
            
            logger.info(
                "Question answer received",
                extra={
                    "tokens_used": response.usage.total_tokens,
                    "response_length": len(answer) if answer else 0,
                    "finish_reason": response.choices[0].finish_reason,
                    "model_used": getattr(response, "model", self.model),
                }
            )
            
            return answer or "Что-то пошло не так! Господи помилуй."
            
        except RateLimitError as e:
            logger.error("OpenAI rate limit exceeded", exc_info=True)
            raise OpenAIClientError("Превышен лимит запросов. Попробуй позже.") from e
            
        except APIConnectionError as e:
            logger.error("OpenAI API connection error", exc_info=True)
            raise OpenAIClientError("Не удалось подключиться к API.") from e
            
        except OpenAIAPIError as e:
            logger.error("OpenAI API error", exc_info=True)
            raise OpenAIClientError(f"Ошибка API: {str(e)}") from e
            
        except Exception as e:
            logger.error("Unexpected error while answering question", exc_info=True)
            raise OpenAIClientError(f"Ошибка: {str(e)}") from e
    
    # How many of the bot's last answers and their first words go to the prompt
    RECENT_OPENINGS_COUNT = 6
    RECENT_OPENING_WORDS = 5

    def _recent_bot_openings(self, messages: List[MessageModel]) -> List[str]:
        """First words of the bot's last answers in ``messages`` (oldest first)."""
        bot_id = self.bot_user_id
        if not isinstance(bot_id, int):
            return []
        own = sorted(
            (m for m in messages if m.user_id == bot_id and (m.text or "").strip()),
            key=lambda m: m.timestamp,
        )[-self.RECENT_OPENINGS_COUNT:]
        openings = []
        for msg in own:
            words = msg.text.split()
            opening = " ".join(words[:self.RECENT_OPENING_WORDS])
            openings.append(opening + (" …" if len(words) > self.RECENT_OPENING_WORDS else ""))
        return openings

    # Separators after the first word of an answer ("Покер, ...", "Зови — ...")
    _FIRST_WORD_END = re.compile(r"[\s,—–:;!?.…()\"«»]+")

    @classmethod
    def _starts_with_name(cls, text: str, names: set) -> bool:
        """Whether ``text`` starts with one of ``names`` (lower case, without @)."""
        head = (text or "").strip().lstrip("«\"'„“*_@ ")
        first = cls._FIRST_WORD_END.split(head, 1)[0].lower().lstrip("@").replace("\\_", "_")
        return bool(first) and first in names

    def _name_opening_allowed(
        self,
        messages: List[MessageModel],
        aliases: Optional[Dict[str, List[str]]],
        every,
        asking_user: Optional[str] = None,
    ) -> bool:
        """
        Whether the answer may start with the addressee's name: once in ``every``
        answers, i.e. none of the bot's last ``every - 1`` answers in ``messages``
        started with a participant's name or nickname. 0 = never.
        """
        every = every if isinstance(every, int) else 5
        if every <= 0:
            return False
        bot_id = self.bot_user_id
        if every == 1 or not isinstance(bot_id, int):
            return True
        names = set()
        for display, values in (aliases or {}).items():
            names.add(str(display).lower().lstrip("@"))
            names.update(str(v).lower() for v in values or ())
        for msg in messages:
            if msg.user_id != bot_id and msg.username:
                names.add(msg.username.lower().lstrip("@"))
        if asking_user:
            names.add(asking_user.lower().lstrip("@"))
        names.discard("")
        own = sorted(
            (m for m in messages if m.user_id == bot_id and (m.text or "").strip()),
            key=lambda m: m.timestamp,
        )[-(every - 1):]
        return not any(self._starts_with_name(m.text, names) for m in own)

    def _get_context_messages_text(
        self,
        messages: List[MessageModel],
        reply_timestamp: Optional[datetime] = None,
        reply_authors: Optional[Dict[int, tuple]] = None,
        context_count: Optional[int] = None
    ) -> str:
        """
        Get formatted context messages around reply or recent messages.
        
        Args:
            messages: All available messages
            reply_timestamp: Optional timestamp to center context around
            context_count: N messages before/after the quote (or the last N);
                None = client's inline_context_messages
            
        Returns:
            Formatted messages text
        """
        n = context_count or self.inline_context_messages
        sorted_messages = sorted(messages, key=lambda m: m.timestamp)
        
        if reply_timestamp and sorted_messages:
            # DB timestamps are naive local time (datetime.fromtimestamp), so an aware
            # reply timestamp must be converted to local time, not just stripped.
            reply_ts_naive = (
                reply_timestamp.astimezone().replace(tzinfo=None)
                if reply_timestamp.tzinfo else reply_timestamp
            )
            target_idx = 0
            for i, msg in enumerate(sorted_messages):
                msg_ts_naive = msg.timestamp.replace(tzinfo=None) if msg.timestamp.tzinfo else msg.timestamp
                if msg_ts_naive <= reply_ts_naive:
                    target_idx = i
                else:
                    break
            
            start_idx = max(0, target_idx - n)
            end_idx = min(len(sorted_messages), target_idx + n + 1)
            recent_messages = sorted_messages[start_idx:end_idx]
            
            logger.debug(
                "Context around quoted message",
                extra={
                    "target_idx": target_idx,
                    "start_idx": start_idx,
                    "end_idx": end_idx,
                    "context_size": len(recent_messages)
                }
            )
        else:
            recent_messages = sorted_messages[-n:]
        
        by_id = {(m.chat_id, m.message_id): m for m in sorted_messages}
        message_lines = []
        for msg in recent_messages:
            timestamp_str = format_datetime(msg.timestamp, self.timezone)
            reply_str = self._build_reply_suffix(msg, by_id, reply_authors)
            message_lines.append(
                f"[{timestamp_str}] {self._author_label(msg)}{reply_str}: {msg.text}"
            )
        
        return "\n".join(message_lines) if message_lines else "Нет сообщений в контексте"
    
    async def answer_question_simple(
        self,
        question: str,
        genders: Optional[Dict[str, str]] = None,
        overrides: Optional[Mapping[str, Any]] = None
    ) -> str:
        """
        Answer question without chat context (private messages, general questions).
        
        Args:
            question: User's question
            genders: Optional mapping "display name -> 'f' | 'm'"
            overrides: Optional settings of the group (see ``effective``)
            
        Returns:
            Answer to the question (max 5 sentences)
            
        Raises:
            APIError: On OpenAI API error
        """
        try:
            s = self.effective(overrides)
            logger.info(
                "Sending simple question to OpenAI",
                extra={
                    "question_length": len(question),
                    "web_search_enabled": s.web_search_enabled,
                },
            )
            
            # Prepare optional OpenRouter web search server tool.
            # We only pass it via OpenAI SDK's ``extra_body`` because the tool
            # schema here is OpenRouter-specific (``type`` is a literal
            # "openrouter:web_search"), and the SDK would reject it in its
            # strict ``tools`` typing otherwise.
            system_content = build_simple_question_system_prompt(s.simple_persona, s.simple_rules)
            genders_block = build_genders_block(genders)
            if genders_block:
                system_content += "\n\n" + genders_block
            if s.web_search_enabled:
                # When web search is on, both the date anchor and the
                # "use the tool" rule become relevant. We append them as
                # a single block so the system prompt stays compact when
                # search is off (no unused rule for a missing tool).
                system_content += WEB_SEARCH_RULE_SUFFIX
                system_content += self._current_date_hint()
            
            request_kwargs = {
                "model": s.model,
                "messages": [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": question}
                ],
                "max_tokens": s.inline_max_tokens,
                "temperature": s.inline_temperature,
            }
            request_kwargs.update(
                self._extra_body_kwargs(
                    s.inline_reasoning_effort, self._build_web_search_tool(s),
                    providers=s.providers,
                )
            )
            
            response, answer = await self._create_main_completion(
                "answer_question_simple", request_kwargs, s.inline_reasoning_effort,
                client=self._client_for(s),
            )
            
            logger.info(
                "Simple question answer received",
                extra={
                    "tokens_used": response.usage.total_tokens,
                    "response_length": len(answer) if answer else 0,
                    "finish_reason": response.choices[0].finish_reason,
                    "model_used": getattr(response, "model", self.model),
                }
            )
            
            # Append "Источники" block if web search produced citations.
            if s.web_search_enabled and answer:
                self._log_web_search_usage("answer_question_simple", response)
                sources_block = self._format_sources_block(
                    self._extract_annotations(response)
                )
                if sources_block:
                    answer = f"{answer}\n{sources_block}"
            
            return answer or "Что-то пошло не так! Господи помилуй."
            
        except RateLimitError as e:
            logger.error("OpenAI rate limit exceeded", exc_info=True)
            raise OpenAIClientError("Превышен лимит запросов. Попробуй позже.") from e
            
        except APIConnectionError as e:
            logger.error("OpenAI API connection error", exc_info=True)
            raise OpenAIClientError("Не удалось подключиться к API.") from e
            
        except OpenAIAPIError as e:
            logger.error("OpenAI API error", exc_info=True)
            raise OpenAIClientError(f"Ошибка API: {str(e)}") from e
            
        except Exception as e:
            logger.error("Unexpected error while answering simple question", exc_info=True)
            raise OpenAIClientError(f"Ошибка: {str(e)}") from e

    async def answer_in_thread(
        self,
        history: List[Dict[str, str]],
        overrides: Optional[Mapping[str, Any]] = None,
        summary: Optional[str] = None,
    ) -> tuple:
        """
        Answer the last turn of a thread dialog.

        Args:
            history: Dialog turns {"role": "user" | "assistant", "content": str},
                oldest first; the last one is the new user message.
            overrides: Settings of the threads profile (see ``effective``)
            summary: Summary of the older part of the dialog (not in ``history``)

        Returns:
            (answer, total_tokens). ``answer`` is None when the model gave no usable text.

        Raises:
            OpenAIClientError: On API errors
        """
        try:
            s = self.effective(overrides)
            system_content = build_thread_system_prompt(s.persona, s.thread_rules)
            if s.web_search_enabled:
                system_content += WEB_SEARCH_RULE_SUFFIX
                system_content += self._current_date_hint()
            if summary:
                system_content += build_thread_summary_block(summary)
            request_kwargs = {
                "model": s.model,
                "messages": [{"role": "system", "content": system_content}, *history],
                "max_tokens": s.inline_max_tokens,
                "temperature": s.inline_temperature,
            }
            request_kwargs.update(
                self._extra_body_kwargs(
                    s.inline_reasoning_effort, self._build_web_search_tool(s),
                    providers=s.providers,
                )
            )
            logger.info(
                "Sending thread dialog to OpenAI",
                extra={"turns": len(history), "model": s.model,
                       "web_search_enabled": s.web_search_enabled},
            )
            response, answer = await self._create_main_completion(
                "answer_in_thread", request_kwargs, s.inline_reasoning_effort,
                client=self._client_for(s),
            )
            usage = getattr(response, "usage", None)
            tokens = getattr(usage, "total_tokens", 0) or 0
            if not isinstance(tokens, int):
                tokens = 0
            if s.web_search_enabled and answer:
                self._log_web_search_usage("answer_in_thread", response)
                sources_block = self._format_sources_block(self._extract_annotations(response))
                if sources_block:
                    answer = f"{answer}\n{sources_block}"
            return answer, tokens

        except RateLimitError as e:
            logger.error("OpenAI rate limit exceeded", exc_info=True)
            raise OpenAIClientError("Превышен лимит запросов. Попробуй позже.") from e
        except APIConnectionError as e:
            logger.error("OpenAI API connection error", exc_info=True)
            raise OpenAIClientError("Не удалось подключиться к API.") from e
        except OpenAIAPIError as e:
            logger.error("OpenAI API error", exc_info=True)
            raise OpenAIClientError(f"Ошибка API: {str(e)}") from e
        except Exception as e:
            logger.error("Unexpected error while answering in thread", exc_info=True)
            raise OpenAIClientError(f"Ошибка: {str(e)}") from e

    # ------------------------------------------------------------------ #
    # Initiative: messages the bot writes into a group on its own        #
    # ------------------------------------------------------------------ #

    # Longest text the bot posts on its own (a Telegram message is max 4096)
    MAX_INITIATIVE_LENGTH = 3500

    def _format_numbered_messages(
        self,
        messages: List[MessageModel],
        reply_authors: Optional[Dict[int, tuple]] = None,
    ) -> str:
        """Chat log lines "#<message_id> [time] author (в ответ на X): text"."""
        ordered = sorted(messages, key=lambda m: (m.timestamp, m.id or 0))
        by_id = {(m.chat_id, m.message_id): m for m in ordered}
        lines = []
        for msg in ordered:
            stamp = format_datetime(msg.timestamp, self.timezone)
            reply = self._build_reply_suffix(msg, by_id, reply_authors)
            lines.append(f"#{msg.message_id} [{stamp}] {self._author_label(msg)}{reply}: {msg.text}")
        return "\n".join(lines)

    @staticmethod
    def parse_initiative_answer(content: Optional[str]) -> Optional[Dict[str, Any]]:
        """
        Decision of the model: {"action": "reply" | "post" | "skip",
        "reply_to": int | None, "text": str, "score": float 0-10 | None,
        "reason": str}; None when nothing usable came back.

        Models sometimes ignore the JSON format: a plain text answer is taken
        as a post, a bare "skip" as skip.
        """
        import json

        text = (content or "").strip()
        if not text:
            return None
        fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL | re.IGNORECASE)
        if fenced:
            text = fenced.group(1).strip()
        if text.strip("\"'. ").lower() in (INITIATIVE_SKIP, "пропуск", "молчу"):
            return {"action": INITIATIVE_SKIP, "reply_to": None, "text": "",
                    "score": None, "reason": ""}
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            return {"action": INITIATIVE_POST, "reply_to": None, "text": text,
                    "score": None, "reason": ""}
        try:
            data = json.loads(text[start:end + 1])
        except ValueError:
            logger.warning("Initiative answer is not valid JSON", extra={"answer": text[:200]})
            return None
        if not isinstance(data, dict):
            return None
        action = str(data.get("action") or "").strip().lower()
        emoji = data.get("emoji")
        # Telegram reaction emoji are without the variation selector ("❤", not "❤️")
        emoji = emoji.strip().replace("\ufe0f", "") if isinstance(emoji, str) else ""
        if action not in (INITIATIVE_REPLY, INITIATIVE_POST, INITIATIVE_SKIP, INITIATIVE_REACT):
            action = INITIATIVE_REPLY if data.get("reply_to") else INITIATIVE_POST
        reply_to = None
        match = re.search(r"\d+", str(data.get("reply_to") or ""))
        if match:
            reply_to = int(match.group(0))
        message = data.get("text")
        message = message.strip() if isinstance(message, str) else ""
        if action == INITIATIVE_REACT:
            if emoji not in INITIATIVE_ALLOWED_REACTIONS or reply_to is None:
                return None
            message = ""
        elif action != INITIATIVE_SKIP and not message:
            return None
        score = None
        match = re.search(r"\d+(?:[.,]\d+)?", str(data.get("score") if data.get("score") is not None else ""))
        if match:
            score = max(0.0, min(10.0, float(match.group(0).replace(",", "."))))
        reason = data.get("reason")
        reason = reason.strip()[:300] if isinstance(reason, str) else ""
        return {"action": action, "reply_to": reply_to, "text": message,
                "score": score, "reason": reason, "emoji": emoji if action == INITIATIVE_REACT else ""}

    async def write_initiative(
        self,
        messages: List[MessageModel],
        action: str,
        allow_skip: bool = True,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        timezone: Optional[str] = None,
        chat_summary: Optional[str] = None,
        genders: Optional[Dict[str, str]] = None,
        aliases: Optional[Dict[str, List[str]]] = None,
        reply_authors: Optional[Dict[int, tuple]] = None,
        overrides: Optional[Mapping[str, Any]] = None,
        allow_reply: bool = True,
        recent_own: Optional[List[str]] = None,
        blocked: Optional[List[str]] = None,
        silence_hours: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Ask the model for a message the bot writes into the chat on its own.
        ``allow_reply`` = False: the prompt offers only separate messages.
        ``action`` = INITIATIVE_REACT asks for an emoji reaction instead.
        ``recent_own``: the bot's last own messages (against repeats);
        ``blocked``: lines about people to leave alone.

        Args:
            messages: Last messages of the chat (the log the model sees)
            action: Wanted kind of message: INITIATIVE_REPLY or INITIATIVE_POST
            allow_skip: Whether the model may choose to stay silent
            model: Model of the bot's own messages; empty = the main model
            max_tokens / temperature: None = as in answers (inline_*)
            timezone: Time zone of "now" in the prompt; None = the client's
            chat_summary: Summary of the earlier chat (chat memory), if any
            overrides: Settings of the group (see ``effective``)

        Returns:
            Decision from ``parse_initiative_answer`` plus "tokens"; None when
            the model gave nothing usable.

        Raises:
            OpenAIClientError: On API errors
        """
        try:
            s = self.effective(overrides)
            now = format_datetime(datetime.now().astimezone(), timezone or self.timezone,
                                  "%Y-%m-%d %H:%M")
            prompt = build_initiative_user_prompt(
                self._format_numbered_messages(messages, reply_authors),
                action, now, allow_skip=allow_skip, chat_summary=chat_summary,
                genders_block=build_genders_block(genders),
                aliases_block=build_aliases_block(aliases),
                allow_reply=allow_reply,
                recent_own=recent_own, blocked=blocked, silence_hours=silence_hours,
            )
            request_kwargs = {
                "model": model or s.model,
                "messages": [
                    {"role": "system",
                     "content": build_initiative_system_prompt(
                         s.initiative_persona, allow_skip, allow_reply,
                         allow_react=action == INITIATIVE_REACT,
                         rules=s.initiative_rules)},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": int(max_tokens or s.inline_max_tokens),
                "temperature": s.inline_temperature if temperature is None else float(temperature),
            }
            # Provider routing belongs to the main model only
            request_kwargs.update(self._extra_body_kwargs(
                s.inline_reasoning_effort, providers=[] if model else s.providers,
            ))
            logger.info(
                "Sending initiative request to OpenAI",
                extra={"messages": len(messages), "action": action,
                       "model": request_kwargs["model"], "allow_skip": allow_skip},
            )
            response, content = await self._create_main_completion(
                "write_initiative", request_kwargs, s.inline_reasoning_effort,
                client=self._client_for(s),
            )
            decision = self.parse_initiative_answer(content)
            if decision is None:
                return None
            text = decision["text"]
            if text:
                text = MessageFormatter.escape_usernames_markdown(text)
                if len(text) > self.MAX_INITIATIVE_LENGTH:
                    text = text[:self.MAX_INITIATIVE_LENGTH].rstrip() + "…"
            usage = getattr(response, "usage", None)
            tokens = getattr(usage, "total_tokens", 0) or 0
            return {**decision, "text": text, "tokens": tokens if isinstance(tokens, int) else 0}

        except RateLimitError as e:
            logger.error("OpenAI rate limit exceeded", exc_info=True)
            raise OpenAIClientError("Превышен лимит запросов. Попробуй позже.") from e
        except APIConnectionError as e:
            logger.error("OpenAI API connection error", exc_info=True)
            raise OpenAIClientError("Не удалось подключиться к API.") from e
        except OpenAIAPIError as e:
            logger.error("OpenAI API error", exc_info=True)
            raise OpenAIClientError(f"Ошибка API: {str(e)}") from e
        except Exception as e:
            logger.error("Unexpected error while writing an initiative message", exc_info=True)
            raise OpenAIClientError(f"Ошибка: {str(e)}") from e

    # ------------------------------------------------------------------ #
    # Summaries ("memory" of threads and group chats)                    #
    # ------------------------------------------------------------------ #

    async def summarize_thread(
        self,
        previous: Optional[str],
        dialog_text: str,
        skipped: bool = False,
        **options,
    ) -> tuple:
        """Fold the next part of a thread dialog into its summary (see ``_summarize``)."""
        return await self._summarize(
            "summarize_thread", THREAD_SUMMARY_SYSTEM_PROMPT, previous, dialog_text, skipped, **options
        )

    async def summarize_chat(
        self,
        previous: Optional[str],
        messages: List[MessageModel],
        skipped: bool = False,
        **options,
    ) -> tuple:
        """
        Fold the next part of a group chat into its summary (see ``_summarize``).

        The bot's own answers are cut to ``SUMMARY_BOT_TEXT_LIMIT`` characters:
        they are long and would otherwise fill the summary with the bot's jokes.
        Optional ``aliases`` / ``genders`` / ``reply_authors`` (as for answers)
        tell the model the participants' real names and reply targets.
        """
        aliases = options.pop("aliases", None)
        genders = options.pop("genders", None)
        reply_authors = options.pop("reply_authors", None)
        limit = self.SUMMARY_BOT_TEXT_LIMIT
        shown = [
            replace(m, text=m.text[:limit].rstrip() + "…")
            if self.is_bot_message(m) and m.text and len(m.text) > limit else m
            for m in messages
        ]
        people = "\n\n".join(
            block for block in (build_aliases_block(aliases), build_genders_block(genders)) if block
        )
        template = self.effective(options.get("overrides")).chat_summary_prompt
        return await self._summarize(
            "summarize_chat", template, previous,
            self._format_messages_for_prompt(shown, reply_authors), skipped,
            people=people, **options
        )

    # The bot's answers are cut to this many characters in a chat summary request
    SUMMARY_BOT_TEXT_LIMIT = 250
    # A summary longer than target * this gets a second, compressing pass
    SUMMARY_OVERSIZE_RATIO = 1.5

    async def _summarize(
        self,
        method: str,
        system_template: str,
        previous: Optional[str],
        text: str,
        skipped: bool,
        model: Optional[str] = None,
        reasoning_effort: Optional[str] = "none",
        max_tokens: int = 1500,
        overrides: Optional[Mapping[str, Any]] = None,
        people: str = "",
    ) -> tuple:
        """
        Ask the model for an updated summary.

        A summary cut by the output limit is never saved: the request is
        repeated once with a smaller target, and if that is cut too the
        result is None (the old summary stays). A summary much longer than
        the target (``SUMMARY_OVERSIZE_RATIO``) gets a compressing pass.

        Args:
            model: Summary model; empty = the main model (with ``overrides``)
            reasoning_effort: "default" / None = not sent, otherwise the effort
            max_tokens: Target size of the summary; the request allows twice
                as much so the summary is not cut off
            overrides: Settings of the group or the threads profile
            people: Optional block with participants' names for the user prompt

        Returns:
            (summary or None, total tokens). Never raises: a failed summary
            must not break the answer, the old summary is kept.
        """
        try:
            s = self.effective(overrides)
            effort = None if reasoning_effort in (None, "", "default") else reasoning_effort
            words = max(50, int(max_tokens) // 3)
            body: dict = {}
            if effort:
                body["reasoning"] = {"effort": effort}
            if not model:
                # Provider routing belongs to the main model only
                body.update(self._provider_body(s.providers))
            client = self._client_for(s)

            async def ask(method_name: str, system: str, user: str) -> tuple:
                """(text or None, tokens, cut off by the limit)."""
                request_kwargs = {
                    "model": model or s.model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "max_tokens": int(max_tokens) * 2,
                    "temperature": 0.3,
                }
                if body:
                    request_kwargs["extra_body"] = dict(body)
                response, content = await self._create_main_completion(
                    method_name, request_kwargs, effort, client=client
                )
                usage = getattr(response, "usage", None)
                used = getattr(usage, "total_tokens", 0) or 0
                _, finish_reason, _ = self._answer_status(response)
                return (content or "").strip() or None, used if isinstance(used, int) else 0, \
                    finish_reason == "length"

            text_out, tokens, cut = await ask(
                method, system_template.replace("{words}", str(words)),
                build_summary_user_prompt(previous, text, skipped, people=people),
            )
            if cut:
                # Never keep a cut summary: the newest part would be lost
                shorter = max(50, words * 3 // 5)
                logger.warning(f"{method}: summary hit the length limit, retrying with {shorter} words")
                text_out, used, cut = await ask(
                    method, system_template.replace("{words}", str(shorter)),
                    build_summary_user_prompt(previous, text, skipped, people=people,
                                              note=SUMMARY_SHORTER_NOTE.format(words=shorter)),
                )
                tokens += used
                if cut:
                    logger.error(f"{method}: summary cut off twice, keeping the old one")
                    return None, tokens
            current = len(text_out.split()) if text_out else 0
            if current > words * self.SUMMARY_OVERSIZE_RATIO:
                logger.info(f"{method}: summary has {current} words (target {words}), compressing")
                system = SUMMARY_COMPRESS_SYSTEM_PROMPT.format(
                    current=current, words=words,
                    facts=max(4, words * 2 // 5 // 20), topics=max(3, words * 3 // 5 // 30),
                )
                short, used, cut = await ask(f"{method} compress", system, text_out)
                tokens += used
                if short and not cut and len(short.split()) < current:
                    logger.info(f"{method}: compressed to {len(short.split())} words")
                    text_out = short
            return text_out, tokens
        except Exception as e:
            logger.error(f"{method} failed: {e}", exc_info=True)
            return None, 0

    async def generate_thread_title(self, question: str, answer: str) -> Optional[str]:
        """
        Short title for a thread from its first exchange (classifier model).

        Returns None on any error: the topic just keeps its name.
        """
        try:
            response = await self.client.chat.completions.create(
                model=self.classifier_model,
                messages=[
                    {"role": "system", "content": THREAD_TITLE_SYSTEM_PROMPT},
                    {"role": "user", "content": f"Собеседник: {question[:1000]}\n\nОтвет: {answer[:1000]}"},
                ],
                max_tokens=40,
                temperature=0.3,
            )
            title = (response.choices[0].message.content or "").strip()
        except Exception as e:
            logger.warning(f"Failed to generate thread title: {e}")
            return None
        title = title.splitlines()[0].strip().strip("«»\"'*").rstrip(".").strip() if title else ""
        # Telegram limit for topic names
        return title[:128] or None

    async def describe_image(
        self,
        image_data: bytes,
        system_prompt: Optional[str] = None,
        mime_type: str = "image/jpeg",
        overrides: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """
        Describe image content using vision model.
        
        Args:
            image_data: Raw image bytes
            system_prompt: Override for the default image description prompt
            mime_type: MIME type of image_data (e.g. image/webp for stickers)
            overrides: Optional settings of the group (see ``effective``)
            
        Returns:
            Text description of the image
            
        Raises:
            OpenAIClientError: If API call fails or vision is disabled
        """
        s = self.effective(overrides)
        if not s.vision_enabled:
            raise OpenAIClientError("Распознавание изображений отключено.")
        
        try:
            b64_image = base64.b64encode(image_data).decode("utf-8")
            
            logger.info(
                "Sending image to vision model",
                extra={
                    "vision_model": s.vision_model,
                    "image_size_bytes": len(image_data)
                }
            )
            
            response = await self._client_for(s).chat.completions.create(
                model=s.vision_model,
                messages=[
                    {"role": "system", "content": system_prompt or IMAGE_DESCRIPTION_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime_type};base64,{b64_image}"
                                }
                            }
                        ]
                    }
                ],
                max_tokens=s.vision_max_tokens,
                temperature=0.3
            )
            
            description = response.choices[0].message.content
            
            logger.info(
                "Image described successfully",
                extra={
                    "tokens_used": response.usage.total_tokens,
                    "description_length": len(description) if description else 0
                }
            )
            
            return description or "Не удалось описать изображение."
            
        except RateLimitError as e:
            logger.error("Vision API rate limit exceeded", exc_info=True)
            raise OpenAIClientError("Превышен лимит запросов к API. Попробуй позже.") from e
            
        except APIConnectionError as e:
            logger.error("Vision API connection error", exc_info=True)
            raise OpenAIClientError("Не удалось подключиться к API.") from e
            
        except OpenAIAPIError as e:
            logger.error("Vision API error", exc_info=True)
            raise OpenAIClientError(f"Ошибка API: {str(e)}") from e
            
        except Exception as e:
            logger.error("Unexpected error describing image", exc_info=True)
            raise OpenAIClientError(f"Ошибка при распознавании изображения: {str(e)}") from e
