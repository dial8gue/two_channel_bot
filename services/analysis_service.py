"""
Analysis service for analyzing messages using OpenAI.
"""
import logging
import hashlib
import json
import time
from collections import deque
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from database.models import MessageModel
from database.repository import MessageRepository, UserAliasRepository, UserGenderRepository
from openai_client.client import OpenAIClient
from utils.cache_manager import CacheManager
from utils.debounce_manager import DebounceManager


logger = logging.getLogger(__name__)


class FlameLimitError(Exception):
    """The bot already answered this user too often in the flame window."""


class AnalysisService:
    """Service for analyzing messages with caching and debounce support."""
    
    # Operation name for debounce
    ANALYSIS_OPERATION = "analyze_messages"
    INLINE_OPERATION = "inline_question"
    
    def __init__(
        self,
        message_repository: MessageRepository,
        openai_client: OpenAIClient,
        cache_manager: CacheManager,
        debounce_manager: DebounceManager,
        debounce_interval_seconds: int,
        cache_ttl_minutes: int,
        analysis_period_hours: int,
        inline_debounce_seconds: int = 3600,
        user_gender_repository: Optional[UserGenderRepository] = None,
        user_alias_repository: Optional[UserAliasRepository] = None,
        inline_flame_limit: int = 0,
        inline_flame_window_minutes: int = 10
    ):
        """
        Initialize analysis service.
        
        Args:
            message_repository: Repository for message operations
            openai_client: Client for OpenAI API
            cache_manager: Manager for caching results
            debounce_manager: Manager for debouncing operations
            debounce_interval_seconds: Minimum interval between analysis requests
            cache_ttl_minutes: Time to live for cached results
            analysis_period_hours: Default analysis period in hours
            inline_debounce_seconds: Minimum interval between inline questions for users
            user_gender_repository: Optional repository of user genders for prompts
            user_alias_repository: Optional repository of user names/nicknames for prompts
            inline_flame_limit: Max answers to one user in a chat per flame window
                (0 = no limit)
            inline_flame_window_minutes: Flame window in minutes
        """
        self.message_repository = message_repository
        self.openai_client = openai_client
        self.cache_manager = cache_manager
        self.debounce_manager = debounce_manager
        self.debounce_interval_seconds = debounce_interval_seconds
        self.cache_ttl_minutes = cache_ttl_minutes
        self.analysis_period_hours = analysis_period_hours
        self.inline_debounce_seconds = inline_debounce_seconds
        self.user_gender_repository = user_gender_repository
        self.user_alias_repository = user_alias_repository
        self.inline_flame_limit = inline_flame_limit
        self.inline_flame_window_minutes = inline_flame_window_minutes
        # Answer times per (chat_id, user_id) for the flame limit (in memory)
        self._flame_answers: Dict[tuple, deque] = {}
        # Per-group settings: callable chat_id -> {setting key: value}.
        # Set in bot/main.py to SettingsService.group_overrides.
        self.group_overrides_provider: Optional[Callable[[int], Dict[str, Any]]] = None
        # Chat memory for answers (services/chat_summary_service.py), set in bot/main.py
        self.chat_summary_service = None

    def group_overrides(self, chat_id: Optional[int]) -> Dict[str, Any]:
        """
        Settings overridden for the group (empty for "all chats" and private chats).

        Never raises: a failure here must not break analysis or answers.
        """
        provider = self.group_overrides_provider
        if provider is None or not chat_id:
            return {}
        try:
            values = provider(chat_id)
        except Exception as e:
            logger.warning(f"Failed to read group settings for {chat_id}: {e}")
            return {}
        return dict(values) if isinstance(values, dict) else {}

    def default_period_hours(self, chat_id: Optional[int] = None) -> int:
        """Default /analyze period of the group (or the global one)."""
        value = self.group_overrides(chat_id).get("analysis_period_hours")
        return value if isinstance(value, int) else self.analysis_period_hours
    
    async def _collect_genders(
        self,
        messages: List[MessageModel],
        extra_users: Optional[Dict[int, str]] = None
    ) -> Dict[str, str]:
        """
        Build mapping "display name -> 'f' | 'm'" for users with a known gender.
        
        Never raises: a failure here must not break analysis or answers.
        """
        if self.user_gender_repository is None:
            return {}
        try:
            pairs = {(m.user_id, m.username) for m in messages}
            if extra_users:
                pairs.update(extra_users.items())
            genders = await self.user_gender_repository.get_many(uid for uid, _ in pairs)
            return {name: genders[uid] for uid, name in pairs if uid in genders and name}
        except Exception as e:
            logger.warning(f"Failed to load user genders: {e}")
            return {}

    def _bot_user_id(self) -> Optional[int]:
        """Telegram id of the bot (None until set in bot/main.py)."""
        bot_id = getattr(self.openai_client, "bot_user_id", None)
        return bot_id if isinstance(bot_id, int) else None

    def _is_bot_message(self, msg: MessageModel) -> bool:
        bot_id = self._bot_user_id()
        return bot_id is not None and msg.user_id == bot_id

    async def _collect_aliases(
        self,
        messages: List[MessageModel],
        extra_users: Optional[Dict[int, str]] = None
    ) -> Dict[str, List[str]]:
        """
        Build mapping "display name -> names used in the chat" for users with aliases.

        Never raises: a failure here must not break analysis or answers.
        """
        if self.user_alias_repository is None:
            return {}
        try:
            pairs = {
                (m.user_id, m.username) for m in messages
                if not self._is_bot_message(m)
            }
            if extra_users:
                pairs.update(extra_users.items())
            aliases = await self.user_alias_repository.get_many(uid for uid, _ in pairs)
            return {name: aliases[uid] for uid, name in pairs if uid in aliases and name}
        except Exception as e:
            logger.warning(f"Failed to load user aliases: {e}")
            return {}

    async def _collect_reply_authors(
        self,
        messages: List[MessageModel],
        chat_id: int
    ) -> Dict[int, tuple]:
        """
        Load authors of replied messages that are not among ``messages``.

        Returns {message_id: (user_id, username)}. Never raises.
        """
        present = {m.message_id for m in messages}
        missing = {
            m.reply_to_message_id for m in messages
            if m.reply_to_message_id is not None and m.reply_to_message_id not in present
        }
        if not missing:
            return {}
        try:
            return await self.message_repository.get_authors(chat_id, missing)
        except Exception as e:
            logger.warning(f"Failed to load reply authors: {e}")
            return {}

    async def prompt_people(self, messages: List[MessageModel], chat_id: int) -> Dict[str, Any]:
        """
        Genders, aliases and reply authors of the people in ``messages``, as
        keyword arguments of the client's prompt builders (empty ones left out).

        Never raises: the helpers swallow their errors.
        """
        values = (
            ("genders", await self._collect_genders(messages)),
            ("aliases", await self._collect_aliases(messages)),
            ("reply_authors", await self._collect_reply_authors(messages, chat_id)),
        )
        return {key: value for key, value in values if value}

    async def save_bot_answer(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        timestamp: datetime,
        reply_to_message_id: Optional[int] = None,
        bot_username: Optional[str] = None
    ) -> None:
        """
        Store the bot's answer in the chat log so later context shows the
        whole conversation and replies to the bot get "(в ответ боту)".

        Never raises: a failure here must not affect the sent answer.
        """
        bot_id = self._bot_user_id()
        if bot_id is None or not text:
            return
        try:
            await self.message_repository.create(MessageModel(
                message_id=message_id,
                chat_id=chat_id,
                user_id=bot_id,
                username=f"@{bot_username}" if bot_username else "bot",
                text=text,
                timestamp=timestamp,
                reactions={},
                reply_to_message_id=reply_to_message_id
            ))
        except Exception as e:
            logger.warning(f"Failed to save bot answer: {e}")
    
    async def analyze_messages_with_debounce(
        self,
        hours: int,
        chat_id: int,
        user_id: int,
        operation_type: str,
        bypass_debounce: bool = False,
        bypass_cache: bool = False
    ) -> tuple[str, bool]:
        """
        Analyze messages with chat-level debounce protection.
        
        This method wraps analyze_messages with chat-level debounce tracking.
        The debounce is applied per chat and operation type, allowing different
        chats to have independent rate limiting.
        
        Args:
            hours: Analysis period in hours
            chat_id: Chat ID for analysis and debounce tracking
            user_id: User ID for logging purposes
            operation_type: Operation identifier (e.g., "anal", "deep_anal")
            bypass_debounce: If True, skip debounce check (for admin users)
            bypass_cache: If True, skip cache check and don't cache result (for private admin commands)
            
        Returns:
            Tuple of (analysis_result, from_cache) where:
                - analysis_result: The analysis text
                - from_cache: True if result was from cache, False if new analysis
                
        Raises:
            ValueError: If debounced, with remaining time in seconds in the message
            Exception: If analysis fails
        """
        try:
            # Format operation key as "{operation_type}:{chat_id}"
            operation_key = f"{operation_type}:{chat_id}"
            
            logger.info(
                "Starting chat-level debounced analysis",
                extra={
                    "operation_key": operation_key,
                    "user_id": user_id,
                    "chat_id": chat_id,
                    "hours": hours,
                    "bypass_debounce": bypass_debounce,
                    "bypass_cache": bypass_cache
                }
            )
            
            # First, check if we have a cached result
            # We need to get messages to generate cache key
            start_time = datetime.now() - timedelta(hours=hours)
            messages = await self.message_repository.get_by_period(
                start_time=start_time,
                chat_id=chat_id
            )
            
            # The bot's own answers are not part of the chat summary; replies to
            # them are still labelled "(в ответ боту)" via reply_authors
            messages = [m for m in messages if not self._is_bot_message(m)]

            if not messages:
                logger.warning("No messages found for analysis period")
                return "Нет сообщений для анализа за указанный период.", False

            # Generate cache key and check cache (unless bypassing)
            genders = await self._collect_genders(messages)
            aliases = await self._collect_aliases(messages)
            overrides = self.group_overrides(chat_id)
            cache_key = self._generate_cache_key(messages, genders, aliases, overrides)
            
            if not bypass_cache:
                cached_result = await self.cache_manager.get(cache_key)
                
                if cached_result:
                    # Return cached result without debounce check/set
                    logger.info("Returning cached analysis result (no debounce applied)")
                    return cached_result, True
            else:
                logger.debug("Bypassing cache check for private admin command")
            
            # No cache hit - check and set debounce before making API call
            if not bypass_debounce:
                can_execute, remaining = await self.debounce_manager.can_execute(
                    operation=operation_key,
                    interval_seconds=self.debounce_interval_seconds
                )
                
                if not can_execute:
                    logger.warning(
                        f"Analysis blocked by chat-level debounce",
                        extra={
                            "operation_key": operation_key,
                            "user_id": user_id,
                            "remaining_seconds": remaining
                        }
                    )
                    raise ValueError(f"{remaining}")
                
                # Mark operation as executed IMMEDIATELY after check passes
                # This prevents concurrent requests from bypassing debounce
                await self.debounce_manager.mark_executed(operation_key)
                logger.debug(
                    f"Marked operation as executed for debounce (before API call)",
                    extra={"operation_key": operation_key}
                )
            else:
                logger.debug(
                    "Bypassing debounce check",
                    extra={"user_id": user_id, "operation_key": operation_key}
                )
            
            # Perform new analysis with OpenAI
            logger.info("Performing new analysis with OpenAI")
            reply_authors = await self._collect_reply_authors(messages, chat_id)
            analyze_kwargs = {
                k: v for k, v in (
                    ("genders", genders),
                    ("aliases", aliases),
                    ("reply_authors", reply_authors),
                    ("overrides", overrides),
                ) if v
            }
            analysis_result = await self.openai_client.analyze_messages(messages, **analyze_kwargs)
            
            # Cache the result (unless bypassing)
            if not bypass_cache:
                await self.cache_manager.set(
                    key=cache_key,
                    value=analysis_result,
                    ttl_minutes=self.cache_ttl_minutes
                )
            else:
                logger.debug("Skipping cache set for private admin command")
            
            from_cache = False
            
            logger.info(
                "Chat-level debounced analysis completed",
                extra={
                    "operation_key": operation_key,
                    "user_id": user_id,
                    "from_cache": from_cache,
                    "message_count": len(messages)
                }
            )
            
            return analysis_result, from_cache
            
        except ValueError:
            # Re-raise debounce errors
            raise
        except Exception as e:
            logger.error(
                f"Failed to analyze messages with debounce: {e}",
                extra={
                    "operation_type": operation_type,
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "hours": hours
                },
                exc_info=True
            )
            raise
    
    async def analyze_messages(
        self,
        hours: Optional[int] = None,
        chat_id: Optional[int] = None
    ) -> tuple[str, bool]:
        """
        Analyze messages from the specified period.
        
        Legacy method for backward compatibility with tests.
        Delegates to analyze_messages_with_debounce with default operation type.
        
        Args:
            hours: Number of hours to analyze (uses default if not specified)
            chat_id: Optional chat ID to filter by
            
        Returns:
            Tuple of (analysis_result, from_cache) where:
                - analysis_result: The analysis text
                - from_cache: True if result was from cache, False if new analysis
                
        Raises:
            ValueError: If debounce check fails
            Exception: If analysis fails
        """
        period_hours = hours or self.analysis_period_hours
        effective_chat_id = chat_id or 0  # Use 0 as default for legacy behavior
        
        return await self.analyze_messages_with_debounce(
            hours=period_hours,
            chat_id=effective_chat_id,
            user_id=0,  # Legacy method doesn't track user
            operation_type=self.ANALYSIS_OPERATION,
            bypass_debounce=False
        )
    
    async def answer_question_with_debounce(
        self,
        question: str,
        chat_id: int,
        user_id: int,
        reply_context: Optional[str] = None,
        reply_timestamp: Optional[datetime] = None,
        bypass_debounce: bool = False,
        asking_user: Optional[str] = None,
        image_description: Optional[str] = None,
        extra_users: Optional[Dict[int, str]] = None
    ) -> str:
        """
        Answer user question with spam protection (debounce).
        
        Args:
            question: User question
            chat_id: Chat ID for context retrieval
            user_id: User ID for debounce
            reply_context: Optional context from quoted message
            reply_timestamp: Optional timestamp of quoted message for context selection
            bypass_debounce: Skip debounce check (for admin)
            asking_user: Optional username of the person asking
            image_description: Optional description of attached image
            extra_users: Optional {user_id: display name} of users outside the context
                messages (asker, author of the quoted message) whose gender should be used
            
        Returns:
            Answer to the question
            
        Raises:
            ValueError: If debounced, with remaining time in seconds
            Exception: If answer generation fails
        """
        try:
            # Format operation key for debounce (per user per chat)
            operation_key = f"{self.INLINE_OPERATION}:{user_id}:{chat_id}"
            
            logger.info(
                "Starting inline question processing",
                extra={
                    "operation_key": operation_key,
                    "user_id": user_id,
                    "chat_id": chat_id,
                    "question_length": len(question),
                    "has_reply_context": reply_context is not None,
                    "has_reply_timestamp": reply_timestamp is not None,
                    "bypass_debounce": bypass_debounce
                }
            )
            
            overrides = self.group_overrides(chat_id)

            # Flame limit (if not admin): checked before debounce so a skipped
            # question does not start the debounce pause
            if not bypass_debounce and self._flame_limited(chat_id, user_id, overrides):
                logger.info(
                    "Inline question skipped by flame limit",
                    extra={"user_id": user_id, "chat_id": chat_id}
                )
                raise FlameLimitError()

            # Check debounce (if not admin)
            if not bypass_debounce:
                can_execute, remaining = await self.debounce_manager.can_execute(
                    operation=operation_key,
                    interval_seconds=overrides.get(
                        "inline_debounce_seconds", self.inline_debounce_seconds
                    )
                )
                
                if not can_execute:
                    logger.warning(
                        "Inline question blocked by debounce",
                        extra={
                            "operation_key": operation_key,
                            "user_id": user_id,
                            "remaining_seconds": remaining
                        }
                    )
                    raise ValueError(f"{remaining}")
                
                # Mark operation as executed immediately after check
                await self.debounce_manager.mark_executed(operation_key)
                logger.debug(
                    "Operation marked as executed for debounce",
                    extra={"operation_key": operation_key}
                )
            else:
                logger.debug(
                    "Bypassing debounce check for admin",
                    extra={"user_id": user_id, "operation_key": operation_key}
                )
            
            # Get message context: N messages around the quote (or the last N)
            context_count = (
                overrides.get("inline_context_messages")
                or self.openai_client.get_inline_context_messages()
            )
            summaries = self.chat_summary_service
            memory_on = summaries is not None and summaries.enabled(overrides)
            # With the chat memory the window grows from N to N + batch messages
            # (everything after the summary); the client cuts it after the update
            fetch_count = (
                summaries.max_window(context_count, overrides)
                if memory_on and reply_timestamp is None else context_count
            )
            messages = await self.message_repository.get_context_messages(
                chat_id=chat_id,
                around=reply_timestamp,
                count=fetch_count
            )
            
            # Generate answer via OpenAI
            logger.info("Generating answer via OpenAI")
            genders = await self._collect_genders(messages, extra_users)
            aliases = await self._collect_aliases(messages, extra_users)
            reply_authors = await self._collect_reply_authors(messages, chat_id)
            answer_kwargs = {
                k: v for k, v in (
                    ("genders", genders),
                    ("aliases", aliases),
                    ("reply_authors", reply_authors),
                    ("overrides", overrides),
                ) if v
            }
            if memory_on:
                # Called by the client only when the question needs the chat context
                async def load_summary():
                    return await summaries.get_summary(chat_id, context_count, overrides)
                answer_kwargs["summary_loader"] = load_summary
            answer = await self.openai_client.answer_question(
                question=question,
                messages=messages,
                reply_context=reply_context,
                reply_timestamp=reply_timestamp,
                asking_user=asking_user,
                image_description=image_description,
                **answer_kwargs
            )
            self._record_flame_answer(chat_id, user_id)
            
            logger.info(
                "Question answer generated",
                extra={
                    "user_id": user_id,
                    "chat_id": chat_id,
                    "answer_length": len(answer),
                    "context_messages": len(messages)
                }
            )
            
            return answer
            
        except (ValueError, FlameLimitError):
            # Re-raise debounce and flame limit errors
            raise
        except Exception as e:
            logger.error(
                f"Error answering question: {e}",
                extra={
                    "user_id": user_id,
                    "chat_id": chat_id,
                    "question": question[:100]
                },
                exc_info=True
            )
            raise

    def _flame_settings(self, overrides: Dict[str, Any]) -> tuple:
        """Effective (limit, window seconds) of the flame limit."""
        limit = overrides.get("inline_flame_limit", self.inline_flame_limit)
        minutes = overrides.get("inline_flame_window_minutes", self.inline_flame_window_minutes)
        limit = limit if isinstance(limit, int) else 0
        minutes = minutes if isinstance(minutes, int) and minutes > 0 else 10
        return limit, minutes * 60

    def _flame_limited(self, chat_id: int, user_id: int, overrides: Dict[str, Any]) -> bool:
        """True when the bot already gave ``limit`` answers to the user within the window."""
        limit, window = self._flame_settings(overrides)
        if limit <= 0:
            return False
        times = self._flame_answers.get((chat_id, user_id))
        if not times:
            return False
        cutoff = time.monotonic() - window
        while times and times[0] < cutoff:
            times.popleft()
        return len(times) >= limit

    def _record_flame_answer(self, chat_id: int, user_id: int) -> None:
        """Remember an answer to the user for the flame limit."""
        key = (chat_id, user_id)
        times = self._flame_answers.get(key)
        if times is None:
            if len(self._flame_answers) > 1000:
                # Drop stale users so the map does not grow forever
                cutoff = time.monotonic() - 24 * 3600
                self._flame_answers = {
                    k: v for k, v in self._flame_answers.items() if v and v[-1] >= cutoff
                }
            times = self._flame_answers[key] = deque(maxlen=200)
        times.append(time.monotonic())


    # Group settings that change the analysis result: part of the cache key
    ANALYSIS_SETTING_KEYS = ("openai_model", "max_tokens", "temperature", "reasoning_effort",
                             "analysis_persona", "analysis_format")

    def _generate_cache_key(
        self,
        messages: List[MessageModel],
        genders: Optional[Dict[str, str]] = None,
        aliases: Optional[Dict[str, List[str]]] = None,
        overrides: Optional[Dict[str, Any]] = None
    ) -> str:
        """
        Generate a cache key based on message content hash.
        
        The cache key is generated from:
        - Message IDs
        - Message texts
        - Reaction counts
        - Known genders of participants (so changing a gender invalidates the cache)
        - Known aliases of participants (same reason)
        - Group overrides of the model, limits and persona (same reason)
        
        This ensures that identical message sets return the same cache key,
        while any changes (new messages, updated reactions) generate a new key.
        
        Args:
            messages: List of messages to generate key for
            genders: Optional mapping "display name -> gender" used in the prompt
            aliases: Optional mapping "display name -> aliases" used in the prompt
            
        Returns:
            SHA256 hash string to use as cache key
        """
        try:
            # Sort messages by ID for consistent ordering
            sorted_messages = sorted(messages, key=lambda m: (m.chat_id, m.message_id))
            
            # Build a string representation of all messages
            message_data = []
            for msg in sorted_messages:
                # Include message ID, text, and reaction summary
                reaction_summary = json.dumps(msg.reactions, sort_keys=True)
                message_data.append(
                    f"{msg.chat_id}:{msg.message_id}:{msg.text}:{reaction_summary}"
                )
            
            # Create hash of the combined data
            combined = "|".join(message_data)
            if genders:
                combined += "|genders:" + json.dumps(genders, sort_keys=True, ensure_ascii=False)
            if aliases:
                combined += "|aliases:" + json.dumps(aliases, sort_keys=True, ensure_ascii=False)
            # Group overrides of the model/persona: changing them invalidates the cache
            settings = {
                key: (overrides or {})[key] for key in self.ANALYSIS_SETTING_KEYS
                if key in (overrides or {})
            }
            if settings:
                combined += "|settings:" + json.dumps(
                    settings, sort_keys=True, ensure_ascii=False, default=str
                )
            cache_key = hashlib.sha256(combined.encode('utf-8')).hexdigest()
            
            logger.debug(
                f"Generated cache key for {len(messages)} messages",
                extra={
                    "cache_key": cache_key[:16] + "...",
                    "message_count": len(messages)
                }
            )
            
            return cache_key
            
        except Exception as e:
            logger.error(f"Error generating cache key: {e}", exc_info=True)
            # Return a timestamp-based key as fallback (won't cache effectively)
            return f"fallback_{datetime.now().isoformat()}"
