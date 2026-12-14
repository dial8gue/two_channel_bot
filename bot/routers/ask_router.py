"""Router for handling inline questions to the bot."""

import asyncio
import logging
import re
from collections import OrderedDict
from aiogram import Router, Bot, F
from aiogram.types import Message, ReactionTypeEmoji
from aiogram.filters import Command
from aiogram.enums import ChatType
from aiogram.dispatcher.event.bases import SkipHandler

from services.analysis_service import AnalysisService, FlameLimitError
from openai_client.client import OpenAIClient, OpenAIClientError
from openai_client.prompts import STICKER_DESCRIPTION_SYSTEM_PROMPT
from utils.message_formatter import MessageFormatter
from utils.telegram_sender import safe_reply, typing_loop
from utils.user_display import get_user_display_name
from config.settings import Config


logger = logging.getLogger(__name__)

DEFAULT_IMAGE_QUESTION = "Что на этом изображении?"

# Reaction instead of an answer when the flame limit is reached
FLAME_LIMIT_REACTION = "🥱"

# Global variable to store bot username
_bot_username: str = ""


async def _get_bot_username(bot: Bot) -> str:
    """Get and cache bot username."""
    global _bot_username
    if not _bot_username:
        bot_info = await bot.get_me()
        _bot_username = bot_info.username or ""
    return _bot_username


def _check_bot_mention(text: str, bot_username: str) -> tuple[bool, str]:
    """
    Check if message contains bot mention.
    
    Returns:
        Tuple (has_mention, text_without_mention)
    """
    if not bot_username or not text:
        return False, ""
    
    # Search for mention anywhere in text
    mention_pattern = rf'@{re.escape(bot_username)}\b'
    match = re.search(mention_pattern, text, re.IGNORECASE)
    
    if match:
        # Remove mention from text
        question = (text[:match.start()] + text[match.end():]).strip()
        return True, question
    
    return False, ""


# LRU cache of sticker/GIF descriptions: (file_unique_id, vision_model) -> text.
# Kept in memory only: the key contains the model, so switching it invalidates entries.
_MEDIA_CACHE_SIZE = 500
_media_description_cache: "OrderedDict[tuple[str, str], str]" = OrderedDict()

_FAILED_DESCRIPTION = "Не удалось описать изображение."


def _detect_mime(data: bytes) -> str:
    """Detect image MIME type by magic bytes (Telegram previews are JPEG or WebP)."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/jpeg"


def clear_media_description_cache() -> int:
    """Drop all cached sticker/GIF descriptions. Returns the number of removed entries."""
    count = len(_media_description_cache)
    _media_description_cache.clear()
    return count


def _cache_get(key: tuple[str, str]) -> str | None:
    value = _media_description_cache.get(key)
    if value is not None:
        _media_description_cache.move_to_end(key)
    return value


def _cache_put(key: tuple[str, str], value: str) -> None:
    _media_description_cache[key] = value
    _media_description_cache.move_to_end(key)
    while len(_media_description_cache) > _MEDIA_CACHE_SIZE:
        _media_description_cache.popitem(last=False)


def _pick_media(message: Message):
    """
    Find an image-like attachment in the message, then in the replied message.

    Returns:
        Tuple (kind, source_message, file) where kind is "photo", "sticker" or "animation"
        and file is the Telegram object to download, or None if nothing suitable.
    """
    for msg in (message, message.reply_to_message):
        if not msg:
            continue
        if msg.photo:
            return "photo", msg, msg.photo[-1]
        if msg.sticker:
            sticker = msg.sticker
            if sticker.is_animated or sticker.is_video:
                # .tgs / .webm cannot be sent to a vision model: use the static preview
                if sticker.thumbnail:
                    return "sticker", msg, sticker.thumbnail
                continue
            return "sticker", msg, sticker
        if msg.animation and msg.animation.thumbnail:
            return "animation", msg, msg.animation.thumbnail
    return None


async def _extract_image_description(
    message: Message,
    openai_client: OpenAIClient,
    overrides: dict | None = None,
) -> str | None:
    """
    Extract and describe an image attachment from the message or its reply.

    Supports photos, stickers and GIFs. Animated/video stickers and GIFs are
    described by their static preview. Sticker/GIF descriptions are cached in memory.

    Args:
        message: Telegram message (may contain media or reply to media)
        openai_client: OpenAI client with vision support
        overrides: Settings of the group (vision model and limits), if any

    Returns:
        Image description string or None if no image found or description failed
    """
    picked = _pick_media(message)
    if not picked:
        return None

    kind, source, media = picked
    is_photo = kind == "photo"
    vision_model = (overrides or {}).get("vision_model") or openai_client.vision_model
    cache_key = (media.file_unique_id, vision_model)
    # Keep the call identical to the global one when the group has no overrides
    extra = {"overrides": overrides} if overrides else {}

    if not is_photo:
        cached = _cache_get(cache_key)
        if cached:
            return cached

    try:
        from io import BytesIO

        logger.info(
            "Downloading image for vision",
            extra={
                "kind": kind,
                "file_id": media.file_id,
                "width": getattr(media, "width", None),
                "height": getattr(media, "height", None),
                "file_size": media.file_size
            }
        )

        buf = BytesIO()
        await message.bot.download(media, destination=buf)
        image_data = buf.getvalue()

        if is_photo:
            description = await openai_client.describe_image(image_data, **extra)
            logger.info(
                "Image described successfully",
                extra={"description_length": len(description)}
            )
            return description

        description = await openai_client.describe_image(
            image_data,
            system_prompt=STICKER_DESCRIPTION_SYSTEM_PROMPT,
            mime_type=_detect_mime(image_data),
            **extra,
        )
        description = (description or "").strip()
        if not description or description == _FAILED_DESCRIPTION:
            return None

        if kind == "sticker":
            prefix = "Стикер"
        else:
            prefix = "GIF (виден только один кадр)"
        result = f"{prefix}. Предположительное описание: {description}"

        # Do not cache uncertain descriptions: they would be reused forever
        if "не уверен" not in description.lower():
            _cache_put(cache_key, result)

        logger.info(
            "Sticker/GIF described successfully",
            extra={"kind": kind, "description_length": len(result)}
        )
        return result

    except OpenAIClientError as e:
        logger.warning(f"Failed to describe image: {e}")
        return None
    except Exception as e:
        logger.error(f"Error extracting image: {e}", exc_info=True)
        return None


async def _handle_question(
    message: Message,
    question: str,
    analysis_service: AnalysisService,
    config: Config,
    is_admin: bool
) -> None:
    """
    Common question handling logic.
    
    Args:
        message: User message
        question: Question text
        analysis_service: Analysis service
        config: Bot configuration
        is_admin: Whether user is admin
    """
    from datetime import datetime, timezone
    
    # Get username of the person asking
    asking_user = get_user_display_name(message.from_user, default="") or None
    
    # Get context from quoted message (if any)
    reply_context = None
    reply_timestamp = None
    
    # Users whose gender may be needed in the prompt: {user_id: display name}
    extra_users = {}
    if message.from_user and asking_user:
        extra_users[message.from_user.id] = asking_user
    
    if message.reply_to_message:
        reply_msg = message.reply_to_message
        reply_username = get_user_display_name(reply_msg.from_user)
        reply_text = reply_msg.text or reply_msg.caption or ""
        if reply_text:
            if reply_msg.from_user and reply_msg.from_user.id == message.bot.id:
                # Quoted message is the bot's own previous answer: don't let it be repeated
                reply_context = f"[ТВОЙ ПРЕДЫДУЩИЙ ОТВЕТ, не повторяй его] {reply_text}"
            else:
                reply_context = f"{reply_username}: {reply_text}"
                if reply_msg.from_user:
                    extra_users[reply_msg.from_user.id] = reply_username
            # Get timestamp of quoted message
            if reply_msg.date:
                reply_timestamp = reply_msg.date.replace(tzinfo=timezone.utc)
            logger.debug(
                "Found reply context",
                extra={
                    "reply_user": reply_username,
                    "reply_text_length": len(reply_text),
                    "reply_timestamp": reply_timestamp.isoformat() if reply_timestamp else None
                }
            )
    
    # Start typing indicator
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(typing_loop(message.chat.id, message.bot, stop_typing))
    
    try:
        # Try to extract and describe image if vision is enabled
        image_description = None
        openai_client = analysis_service.openai_client
        overrides = analysis_service.group_overrides(message.chat.id)
        if not isinstance(overrides, dict):
            overrides = {}
        
        if overrides.get("vision_enabled", openai_client.vision_enabled):
            image_description = await _extract_image_description(
                message, openai_client, overrides
            )
        
        # The default "what is in this image?" question makes no sense when we
        # have no image description (sticker, GIF, vision off or failed): the
        # model would invent or mention a picture it never saw.
        if question == DEFAULT_IMAGE_QUESTION and not image_description:
            question = (
                "Пользователь прислал стикер, GIF или картинку, которую ты не видишь. "
                "Коротко отреагируй в своём стиле, не выдумывая содержимое."
            )
        
        # Call service with debounce protection
        answer = await analysis_service.answer_question_with_debounce(
            question=question,
            chat_id=message.chat.id,
            user_id=message.from_user.id,
            reply_context=reply_context,
            reply_timestamp=reply_timestamp,
            bypass_debounce=is_admin,
            asking_user=asking_user,
            image_description=image_description,
            extra_users=extra_users
        )
        
        # Stop typing indicator
        stop_typing.set()
        typing_task.cancel()
        
        # Send reply with fallback on parsing error
        try:
            sent = await safe_reply(message, answer, parse_mode="Markdown")
        except Exception as parse_error:
            logger.warning(f"Markdown parsing error, trying HTML: {parse_error}")
            try:
                html_answer = MessageFormatter.convert_to_html(answer)
                sent = await safe_reply(message, html_answer, parse_mode="HTML")
            except Exception as html_error:
                logger.warning(f"HTML parsing error, sending plain text: {html_error}")
                plain_answer = MessageFormatter.strip_formatting(answer)
                sent = await safe_reply(message, plain_answer)

        # Keep the answer in the chat log (when collection is on) so later
        # context shows the conversation and replies to it get "(в ответ боту)"
        if config.collection_enabled and sent is not None:
            try:
                await analysis_service.save_bot_answer(
                    chat_id=message.chat.id,
                    message_id=sent.message_id,
                    text=MessageFormatter.strip_formatting(answer),
                    timestamp=datetime.fromtimestamp(sent.date.timestamp()),
                    reply_to_message_id=(
                        sent.reply_to_message.message_id if sent.reply_to_message else None
                    ),
                    bot_username=await _get_bot_username(message.bot)
                )
            except Exception as e:
                logger.warning(f"Failed to store bot answer: {e}")

        logger.info(
            "Question processed successfully",
            extra={
                "user_id": message.from_user.id,
                "chat_id": message.chat.id,
                "answer_length": len(answer)
            }
        )
        
    except FlameLimitError:
        # Flame limit: no answer, only a "bored" reaction on the message
        stop_typing.set()
        typing_task.cancel()
        try:
            await message.react([ReactionTypeEmoji(emoji=FLAME_LIMIT_REACTION)])
        except Exception as e:
            logger.debug(f"Failed to set flame limit reaction: {e}")
    except ValueError as e:
        # Stop typing indicator
        stop_typing.set()
        typing_task.cancel()
        
        # Handle debounce
        error_msg = str(e)
        try:
            remaining_seconds = float(error_msg)
            warning_msg = MessageFormatter.format_debounce_warning("задавал вопрос", remaining_seconds)
            await message.answer(warning_msg, parse_mode="Markdown")
        except Exception:
            await message.answer(f"⚠️ {error_msg}")
        
        logger.debug(
            "Question blocked by debounce",
            extra={
                "user_id": message.from_user.id,
                "chat_id": message.chat.id
            }
        )
    except Exception:
        # Stop typing indicator on any error
        stop_typing.set()
        typing_task.cancel()
        raise


async def _handle_private_question(
    message: Message,
    question: str,
    openai_client: OpenAIClient
) -> None:
    """
    Common logic for answering questions in admin's private chat (without group context).
    Supports image recognition via vision when photo is attached.
    
    Args:
        message: User message
        question: Question text
        openai_client: OpenAI client
    """
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(typing_loop(message.chat.id, message.bot, stop_typing))
    
    try:
        # Try to extract and describe image if vision is enabled
        image_description = None
        if openai_client.vision_enabled:
            image_description = await _extract_image_description(message, openai_client)
        
        # Build full question with image context
        if image_description:
            full_question = f"{question}\n\n[Изображение: {image_description}]"
        else:
            full_question = question
        
        answer = await openai_client.answer_question_simple(full_question)
        
        stop_typing.set()
        typing_task.cancel()
        
        try:
            await safe_reply(message, answer, parse_mode="Markdown")
        except Exception as parse_error:
            logger.warning(f"Markdown parsing error, trying HTML: {parse_error}")
            try:
                html_answer = MessageFormatter.convert_to_html(answer)
                await safe_reply(message, html_answer, parse_mode="HTML")
            except Exception as html_error:
                logger.warning(f"HTML parsing error, sending plain text: {html_error}")
                plain_answer = MessageFormatter.strip_formatting(answer)
                await safe_reply(message, plain_answer)
        
        logger.info(
            "Private question answered",
            extra={
                "user_id": message.from_user.id,
                "answer_length": len(answer)
            }
        )
        
    except Exception:
        stop_typing.set()
        typing_task.cancel()
        raise


def create_ask_router(config: Config) -> Router:
    """
    Create and configure router for /ask command and bot mentions.
    
    Args:
        config: Bot configuration
        
    Returns:
        Configured router instance
    """
    router = Router(name="ask_router")
    
    @router.message(
        Command("ask"),
        lambda message: message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]
    )
    async def cmd_ask(
        message: Message,
        analysis_service: AnalysisService,
        config: Config
    ):
        """
        Handle /ask command for answering questions.
        
        Usage:
            /ask <question> - ask bot a question
            Reply to message with /ask <question> - question with reply context
            Send photo with caption /ask <question> - question with image context
            
        Args:
            message: Command message
            analysis_service: Analysis service
            config: Bot configuration
        """
        try:
            # Check if user is admin
            is_admin = message.from_user.id == config.admin_id
            
            # Extract question from message (text or caption for photos)
            command_text = message.text or message.caption or ""
            # Remove /ask command from beginning
            question = command_text.split(maxsplit=1)[1] if len(command_text.split()) > 1 else ""
            
            # If no question text but there's a photo, sticker, or GIF, use default prompt
            if not question.strip() and (message.photo or message.sticker or message.animation):
                question = DEFAULT_IMAGE_QUESTION
            
            if not question.strip():
                await message.answer(
                    "❓ Укажи вопрос после команды.\n"
                    "Использование: `/ask твой вопрос`",
                    parse_mode="Markdown"
                )
                return
            
            logger.info(
                "Received /ask command",
                extra={
                    "user_id": message.from_user.id,
                    "chat_id": message.chat.id,
                    "is_admin": is_admin,
                    "question_length": len(question)
                }
            )
            
            await _handle_question(message, question, analysis_service, config, is_admin)
                
        except Exception as e:
            logger.error(
                f"Error in /ask command: {e}",
                extra={
                    "user_id": message.from_user.id if message.from_user else None,
                    "chat_id": message.chat.id if message.chat else None
                },
                exc_info=True
            )
            try:
                await message.answer("❌ Произошла ошибка при обработке вопроса.")
            except Exception:
                pass
    
    @router.message(
        F.reply_to_message,
        lambda message: message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP],
        lambda message: message.text or (message.photo and message.caption) or message.sticker or message.animation
    )
    async def handle_reply_to_bot(
        message: Message,
        bot: Bot,
        analysis_service: AnalysisService,
        config: Config
    ):
        """
        Handle reply to bot message.
        
        Usage:
            Reply to bot message with question text
            Reply to bot message with photo + caption
            Reply to bot message with sticker
            
        Args:
            message: Reply message
            bot: Bot instance
            analysis_service: Analysis service
            config: Bot configuration
        """
        try:
            text = message.text or message.caption or ""
            
            # Ignore commands (starting with /)
            if text.startswith('/'):
                raise SkipHandler()
            
            # Check that this is reply to bot message
            reply_msg = message.reply_to_message
            bot_info = await bot.get_me()
            
            if not reply_msg.from_user or reply_msg.from_user.id != bot_info.id:
                # This is not reply to bot message - skip
                raise SkipHandler()
            
            # Check if there's bot mention (to avoid duplication with handle_mention)
            bot_username = await _get_bot_username(bot)
            if bot_username:
                has_mention, _ = _check_bot_mention(text, bot_username)
                if has_mention:
                    # Has mention - let handle_mention process it
                    raise SkipHandler()
            
            question = text.strip()
            
            # If photo, sticker, or GIF without text, use default question
            if not question and (message.photo or message.sticker or message.animation):
                question = DEFAULT_IMAGE_QUESTION
            
            if not question:
                raise SkipHandler()
            
            # Check if user is admin
            is_admin = message.from_user.id == config.admin_id
            
            logger.info(
                "Received reply to bot message",
                extra={
                    "user_id": message.from_user.id,
                    "chat_id": message.chat.id,
                    "is_admin": is_admin,
                    "question_length": len(question)
                }
            )
            
            await _handle_question(message, question, analysis_service, config, is_admin)
        
        except SkipHandler:
            raise
                
        except Exception as e:
            logger.error(
                f"Error handling reply to bot message: {e}",
                extra={
                    "user_id": message.from_user.id if message.from_user else None,
                    "chat_id": message.chat.id if message.chat else None
                },
                exc_info=True
            )
    
    @router.message(
        lambda message: message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP],
        lambda message: message.text or (message.photo and message.caption) or message.sticker or message.animation
    )
    async def handle_mention(
        message: Message,
        bot: Bot,
        analysis_service: AnalysisService,
        config: Config
    ):
        """
        Handle bot mention via @username.
        
        Usage:
            @botname question - ask bot a question
            Reply to message with @botname question - question with reply context
            Send photo with caption @botname question - question with image context
            Send sticker as reply to @botname - question with sticker context
            
        Args:
            message: Message with mention
            bot: Bot instance
            analysis_service: Analysis service
            config: Bot configuration
        """
        try:
            text = message.text or message.caption or ""
            
            # Ignore commands (starting with /)
            if text.startswith('/'):
                raise SkipHandler()
            
            # Get bot username
            bot_username = await _get_bot_username(bot)
            
            if not bot_username:
                raise SkipHandler()
            
            # Check bot mention
            has_mention, question = _check_bot_mention(text, bot_username)
            
            if not has_mention:
                # Not our message - skip to other handlers
                raise SkipHandler()
            
            if not question and (message.photo or message.sticker or message.animation):
                question = DEFAULT_IMAGE_QUESTION
            
            if not question:
                await message.answer(
                    "❓ Укажи вопрос после упоминания.\n"
                    f"Использование: `@{bot_username} твой вопрос`",
                    parse_mode="Markdown"
                )
                return
            
            # Check if user is admin
            is_admin = message.from_user.id == config.admin_id
            
            logger.info(
                "Received bot mention",
                extra={
                    "user_id": message.from_user.id,
                    "chat_id": message.chat.id,
                    "is_admin": is_admin,
                    "question_length": len(question)
                }
            )
            
            await _handle_question(message, question, analysis_service, config, is_admin)
        
        except SkipHandler:
            # Normal behavior - message not for us, skip without logging
            raise
                
        except Exception as e:
            logger.error(
                f"Error handling mention: {e}",
                extra={
                    "user_id": message.from_user.id if message.from_user else None,
                    "chat_id": message.chat.id if message.chat else None
                },
                exc_info=True
            )
    
    @router.message(
        Command("ask"),
        lambda message: message.chat.type == ChatType.PRIVATE,
        lambda message: message.from_user.id == config.admin_id
    )
    async def cmd_ask_private(
        message: Message,
        openai_client: OpenAIClient,
        config: Config
    ):
        """
        Handle /ask command in admin's private chat (without context).
        
        Args:
            message: Command message
            openai_client: OpenAI client
            config: Bot configuration
        """
        try:
            command_text = message.text or ""
            question = command_text.split(maxsplit=1)[1] if len(command_text.split()) > 1 else ""
            
            if not question.strip():
                await message.answer(
                    "❓ Укажи вопрос после команды.\n"
                    "Использование: `/ask твой вопрос`",
                    parse_mode="Markdown"
                )
                return
            
            logger.info(
                "Received /ask command in private chat",
                extra={
                    "user_id": message.from_user.id,
                    "question_length": len(question)
                }
            )
            
            await _handle_private_question(message, question, openai_client)
                
        except Exception as e:
            logger.error(
                f"Error in /ask command (private chat): {e}",
                extra={"user_id": message.from_user.id if message.from_user else None},
                exc_info=True
            )
            try:
                await message.answer("❌ Произошла ошибка при обработке вопроса.")
            except Exception:
                pass

    @router.message(
        lambda message: message.chat.type == ChatType.PRIVATE,
        lambda message: message.from_user and message.from_user.id == config.admin_id,
        lambda message: (message.text and not message.text.startswith('/')) or message.photo or message.sticker or message.animation
    )
    async def handle_private_text(
        message: Message,
        openai_client: OpenAIClient,
        config: Config
    ):
        """
        Handle plain text or photo messages in admin's private chat as questions.
        
        Args:
            message: Text or photo message from admin
            openai_client: OpenAI client
            config: Bot configuration
        """
        try:
            question = (message.text or message.caption or "").strip()
            
            # If photo/sticker/GIF without text, use default prompt
            if not question and (message.photo or message.sticker or message.animation):
                question = DEFAULT_IMAGE_QUESTION
            
            if not question:
                return
            
            logger.info(
                "Received message in private chat",
                extra={
                    "user_id": message.from_user.id,
                    "question_length": len(question),
                    "has_photo": bool(message.photo)
                }
            )
            
            await _handle_private_question(message, question, openai_client)
                
        except Exception as e:
            logger.error(
                f"Error handling private text: {e}",
                extra={"user_id": message.from_user.id if message.from_user else None},
                exc_info=True
            )
            try:
                await message.answer("❌ Произошла ошибка при обработке вопроса.")
            except Exception:
                pass

    return router
