"""
Threads: dialogs with the LLM in topics of private chats with the bot.

Every topic is a separate dialog with its own history (no group context).
Topics are created and deleted in the Telegram interface; the bot adds:
- /clear: forget the history of the topic, keep the topic;
- /delete: delete the topic together with its history.

A message outside topics (the main chat) starts a new topic. If Telegram
refuses to create one (topics are off for the bot), the main chat itself
is one dialog.

Access: the admin always; others depend on the threads settings (only the
admin, an allowlist with requests to the admin, or everyone) and on limits.
Bot replies to users stay Russian; messages to the admin follow the
interface language.
"""
import asyncio
import html
import logging
from typing import List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, ReplyParameters, User,
)

from bot.routers.ask_router import DEFAULT_IMAGE_QUESTION, _extract_image_description
from config.settings import Config
from openai_client.client import OpenAIClient, OpenAIClientError
from services.settings_service import THREADS_SCOPE
from services.thread_service import (
    ACCESS_BLOCKED, ACCESS_DENIED, ACCESS_DISABLED, ACCESS_OK, ACCESS_PENDING, ALLOWED, BLOCKED,
    ThreadService, build_user_content,
)
from utils.i18n import resolve_lang, tr, ui_language_setting
from utils.message_formatter import MessageFormatter
from utils.telegram_sender import typing_loop


logger = logging.getLogger(__name__)

# Thread key of the main chat (outside topics)
MAIN_CHAT = 0
# Answers are split below the Telegram limit: HTML fallback makes them longer
CHUNK_LENGTH = 3800
NEW_TOPIC_NAME = "Новый диалог"
TOPIC_NAME_LENGTH = 40
CALLBACK_PREFIX = "thr:"

TEXT_DISABLED = "🔕 Треды сейчас выключены."
TEXT_BLOCKED = "⛔ Доступ к боту закрыт."
TEXT_PENDING = "⏳ Запрос на доступ уже у администратора. Я напишу, когда он ответит."
TEXT_REQUESTED = "📨 Отправил администратору запрос на доступ. Я напишу, когда он ответит."
TEXT_PRIVATE = "🔒 Бот доступен только по приглашению."
TEXT_WELCOME = (
    "👋 Здесь можно общаться со мной в отдельных темах: у каждой темы своя история.\n\n"
    "Создай новую тему или просто напиши вопрос — я заведу тему сам.\n"
    "В теме: /clear — забыть историю, /delete — удалить тему."
)
TEXT_GRANTED = "✅ Доступ открыт. Создай тему или просто напиши вопрос."
TEXT_BUSY = "⏳ Я ещё отвечаю на прошлое сообщение. Подожди немного."
TEXT_DEBOUNCE = "⏳ Не так быстро: следующее сообщение можно через {seconds} сек."
TEXT_REQUESTS = "🛑 На сегодня лимит запросов исчерпан ({limit}). Приходи завтра."
TEXT_TOKENS = "🛑 На сегодня лимит токенов исчерпан. Приходи завтра."
TEXT_EMPTY = "🤷 Модель не дала ответа. Попробуй переформулировать."
TEXT_ERROR = "❌ Не получилось ответить: {error}"
TEXT_NEW_TOPIC = "🧵 Ответил в новой теме: {link}"
TEXT_CLEARED = "🧹 История темы забыта. Начинаем с чистого листа."
TEXT_DELETE_FAILED = "❌ Не удалось удалить тему, но её история забыта."
TEXT_MAIN_CLEARED = "🧹 История забыта."


def _thread_id(message: Message) -> Optional[int]:
    return message.message_thread_id


def _is_private_user_message(message: Message) -> bool:
    return (
        message.chat.type == ChatType.PRIVATE
        and message.from_user is not None
        and not message.from_user.is_bot
    )


def _is_question(message: Message) -> bool:
    """Text, caption or image that is not a command."""
    if not _is_private_user_message(message):
        return False
    text = message.text or ""
    if text.startswith("/"):
        return False
    return bool(text.strip() or message.caption or message.photo or message.sticker or message.animation)


def _display_name(user: User) -> str:
    name = " ".join(part for part in (user.first_name, user.last_name) if part) or str(user.id)
    if user.username:
        name += f" (@{user.username})"
    return name


def _admin_lang(settings_service) -> str:
    return resolve_lang(ui_language_setting(settings_service))


def _real_reply(message: Message) -> Optional[Message]:
    """
    Message the user really replied to.

    In topics Telegram may fill reply_to_message with the service message that
    created the topic; that is not a quote.
    """
    reply = message.reply_to_message
    if reply is None:
        return None
    if reply.forum_topic_created is not None:
        return None
    if message.message_thread_id is not None and reply.message_id == message.message_thread_id:
        return None
    return reply


async def extract_quote(
    message: Message, thread_service: ThreadService, chat_id: int, thread_key: int
) -> Tuple[Optional[str], bool]:
    """
    (quote text, it is the bot's answer) for the prompt.

    Priority: the fragment the user selected, then the whole replied message.
    For the bot's own answer split into several messages the stored full
    answer is used.
    """
    reply = _real_reply(message)
    quote = message.quote.text if message.quote and message.quote.text else None
    is_bot = bool(reply and reply.from_user and reply.from_user.id == message.bot.id)
    if quote:
        return quote, is_bot
    if reply is None:
        return None, False
    if is_bot:
        entry = await thread_service.find_message(chat_id, thread_key, reply.message_id)
        if entry is not None:
            return entry.content, True
    return (reply.text or reply.caption or None), is_bot


def _is_thread_gone(error: Exception) -> bool:
    text = str(error).lower()
    return "thread not found" in text or "topic_deleted" in text or "topic deleted" in text


async def _send_chunk(bot: Bot, chat_id: int, thread_id: Optional[int], text: str,
                      reply_to: Optional[int]) -> Message:
    """One part of an answer: Markdown, then HTML, then plain text."""
    kwargs = {}
    if thread_id is not None:
        kwargs["message_thread_id"] = thread_id
    if reply_to is not None:
        kwargs["reply_parameters"] = ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
    try:
        return await bot.send_message(chat_id, text, parse_mode=ParseMode.MARKDOWN, **kwargs)
    except TelegramBadRequest as e:
        if _is_thread_gone(e):
            raise
        logger.warning(f"Markdown parsing error in thread answer, trying HTML: {e}")
    try:
        return await bot.send_message(
            chat_id, MessageFormatter.convert_to_html(text), parse_mode=ParseMode.HTML, **kwargs
        )
    except TelegramBadRequest as e:
        if _is_thread_gone(e):
            raise
        logger.warning(f"HTML parsing error in thread answer, sending plain text: {e}")
    return await bot.send_message(chat_id, MessageFormatter.strip_formatting(text), parse_mode=None, **kwargs)


async def send_answer(bot: Bot, chat_id: int, thread_id: Optional[int], answer: str,
                      reply_to: Optional[int]) -> List[int]:
    """Send an answer (split if long), the first part as a reply. Returns message ids."""
    ids = []
    for index, chunk in enumerate(MessageFormatter.split_long_message(answer, CHUNK_LENGTH)):
        sent = await _send_chunk(bot, chat_id, thread_id, chunk, reply_to if index == 0 else None)
        ids.append(sent.message_id)
    return ids


async def _reply(message: Message, text: str) -> None:
    try:
        kwargs = {"message_thread_id": message.message_thread_id} if message.message_thread_id else {}
        await message.bot.send_message(message.chat.id, text, parse_mode=None, **kwargs)
    except Exception as e:
        logger.warning(f"Failed to reply in thread chat {message.chat.id}: {e}")


def access_request_keyboard(user_id: int, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=tr("✅ Разрешить", lang), callback_data=f"{CALLBACK_PREFIX}allow:{user_id}",
                             style="success"),
        InlineKeyboardButton(text=tr("⛔ Заблокировать", lang), callback_data=f"{CALLBACK_PREFIX}block:{user_id}",
                             style="danger"),
    ]])


async def notify_admin_about_request(bot: Bot, config: Config, settings_service, user: User) -> None:
    lang = _admin_lang(settings_service)
    name = html.escape(" ".join(p for p in (user.first_name, user.last_name) if p) or str(user.id))
    text = tr("🙋 <a href=\"tg://user?id={user_id}\">{name}</a> просит доступ к тредам.", lang,
              user_id=user.id, name=name)
    if user.username:
        text += f" @{html.escape(user.username)}"
    text += f"\nID: <code>{user.id}</code>"
    try:
        await bot.send_message(
            config.admin_id, text, parse_mode=ParseMode.HTML,
            reply_markup=access_request_keyboard(user.id, lang),
        )
    except Exception as e:
        logger.warning(f"Failed to send thread access request to the admin: {e}")


async def _deny(message: Message, access: str, thread_service: ThreadService, config: Config,
                settings_service) -> None:
    if access == ACCESS_DISABLED:
        await _reply(message, TEXT_DISABLED)
    elif access == ACCESS_BLOCKED:
        await _reply(message, TEXT_BLOCKED)
    elif access == ACCESS_PENDING:
        await _reply(message, TEXT_PENDING)
    elif access == ACCESS_DENIED:
        user = message.from_user
        if thread_service.accepts_requests:
            if await thread_service.request_access(user.id, _display_name(user)):
                await notify_admin_about_request(message.bot, config, settings_service, user)
                await _reply(message, TEXT_REQUESTED)
            else:
                await _reply(message, TEXT_PENDING)
        else:
            await _reply(message, TEXT_PRIVATE)


def _limit_text(limit) -> str:
    if limit.reason == "busy":
        return TEXT_BUSY
    if limit.reason == "debounce":
        return TEXT_DEBOUNCE.format(seconds=max(int(limit.retry_after + 0.999), 1))
    if limit.reason == "requests":
        return TEXT_REQUESTS.format(limit=limit.limit)
    return TEXT_TOKENS


async def _topic_link(bot: Bot, thread_id: int) -> Optional[str]:
    try:
        me = await bot.me()
    except Exception:
        return None
    return f"https://t.me/{me.username}/{thread_id}" if me.username else None


async def _open_topic(message: Message, question: str) -> Optional[int]:
    """Create a topic for a message sent outside topics; None if Telegram refuses."""
    name = " ".join(question.split())[:TOPIC_NAME_LENGTH].strip() or NEW_TOPIC_NAME
    try:
        topic = await message.bot.create_forum_topic(chat_id=message.chat.id, name=name)
    except Exception as e:
        logger.info(f"Could not create a topic in private chat {message.chat.id}: {e}")
        return None
    return topic.message_thread_id


async def _maybe_title(bot: Bot, openai_client: OpenAIClient, thread_service: ThreadService,
                       chat_id: int, thread_id: int, question: str, answer: str) -> None:
    """Give the topic a meaningful name after the first answer."""
    try:
        if not await thread_service.needs_title(chat_id, thread_id):
            return
        title = await openai_client.generate_thread_title(question, answer)
        if not title:
            return
        await bot.edit_forum_topic(chat_id=chat_id, message_thread_id=thread_id, name=title)
        await thread_service.set_title(chat_id, thread_id, title, auto=True)
    except Exception as e:
        logger.warning(f"Failed to rename topic {thread_id} in {chat_id}: {e}")


def thread_summarizer(openai_client: OpenAIClient, config: Config, overrides):
    """Summarizer for ThreadService.compact with the thread memory settings."""
    def cfg(attr: str):
        return getattr(config, attr, getattr(Config, attr))

    async def summarize(previous, dialog_text, skipped):
        return await openai_client.summarize_thread(
            previous, dialog_text, skipped,
            model=cfg("threads_summary_model") or None,
            reasoning_effort=cfg("threads_summary_reasoning"),
            max_tokens=int(cfg("threads_summary_max_tokens")),
            overrides=overrides or None,
        )
    return summarize


async def handle_thread_message(
    message: Message,
    question: str,
    thread_service: ThreadService,
    openai_client: OpenAIClient,
    settings_service,
    config: Config,
) -> None:
    """Answer a message in a thread (or start a thread for a message outside topics)."""
    user = message.from_user
    chat_id = message.chat.id
    # Before any check: a rejected message ("busy") also makes the earlier answer need a reply
    thread_service.note_incoming(chat_id, _thread_id(message) or MAIN_CHAT, message.message_id)
    access = await thread_service.check_access(user.id)
    if access != ACCESS_OK:
        await _deny(message, access, thread_service, config, settings_service)
        return
    await thread_service.cleanup()

    limit = await thread_service.check_limits(user.id)
    if limit is not None:
        await _reply(message, _limit_text(limit))
        return

    thread_service.begin_request(user.id)
    stop_typing = asyncio.Event()
    typing_task = None
    try:
        thread_id = _thread_id(message)
        if thread_id is None:
            thread_id = await _open_topic(message, question)
            if thread_id is not None:
                # Named after the question for now; renamed after the answer
                await thread_service.register_thread(chat_id, thread_id, user.id,
                                                     title=None, title_is_implicit=True)
                link = await _topic_link(message.bot, thread_id)
                if link:
                    await _reply(message, TEXT_NEW_TOPIC.format(link=link))
        thread_key = thread_id if thread_id is not None else MAIN_CHAT
        await thread_service.register_thread(chat_id, thread_key, user.id)

        async with thread_service.lock(chat_id, thread_key):
            typing_task = asyncio.create_task(
                typing_loop(chat_id, message.bot, stop_typing, message_thread_id=thread_id)
            )
            overrides = settings_service.group_overrides(THREADS_SCOPE) if settings_service else {}
            image_description = None
            if openai_client.effective(overrides).vision_enabled:
                image_description = await _extract_image_description(
                    message, openai_client, overrides or None
                )
            quote, quote_is_bot = await extract_quote(message, thread_service, chat_id, thread_key)
            content = build_user_content(question, quote, quote_is_bot, image_description)
            reply = _real_reply(message)
            quote_context = (
                await thread_service.quote_context(chat_id, thread_key, reply.message_id)
                if reply is not None else None
            )
            dialog = await thread_service.build_dialog(chat_id, thread_key, content, quote_context)
            extra = {"overrides": overrides} if overrides else {}
            summary = await thread_service.summary(chat_id, thread_key)
            if summary:
                extra["summary"] = summary
            try:
                answer, tokens = await openai_client.answer_in_thread(dialog, **extra)
            except OpenAIClientError as e:
                stop_typing.set()
                await _reply(message, TEXT_ERROR.format(error=e))
                return
            stop_typing.set()
            await thread_service.record_usage(user.id, tokens)
            if not answer:
                await _reply(message, TEXT_EMPTY)
                return
            # Reply only when the user wrote something after the question, so it is clear
            # which question is answered. A new topic: the question is in the main chat,
            # no reply across topics.
            reply_to = (
                message.message_id
                if _thread_id(message) == thread_id
                and not thread_service.is_latest_incoming(chat_id, thread_key, message.message_id)
                else None
            )
            try:
                answer_ids = await send_answer(message.bot, chat_id, thread_id, answer, reply_to)
            except TelegramBadRequest as e:
                if _is_thread_gone(e):
                    logger.info(f"Topic {thread_id} in {chat_id} is gone, forgetting it")
                    await thread_service.forget_thread(chat_id, thread_key)
                    return
                raise
            await thread_service.save_exchange(
                chat_id, thread_key, content, [message.message_id], answer, answer_ids
            )
            # After the lock is released: the summary is updated in the background
            thread_service.schedule_compaction(
                chat_id, thread_key, user.id, thread_summarizer(openai_client, config, overrides)
            )
        logger.info(
            "Thread answer sent",
            extra={"user_id": user.id, "thread_id": thread_key, "tokens": tokens,
                   "answer_length": len(answer)},
        )
        if thread_id is not None:
            await _maybe_title(message.bot, openai_client, thread_service, chat_id, thread_id,
                               question, answer)
    finally:
        stop_typing.set()
        if typing_task is not None:
            typing_task.cancel()
        thread_service.end_request(user.id)


async def ensure_topics_mode(bot: Bot) -> None:
    """
    Turn on topics in private chats (users may create and delete them).

    The sidebar (has_topic_sidebar) is only a look of the topic list: it is
    left as set in BotFather.
    """
    try:
        me = await bot.get_me()
        if me.has_topics_enabled and me.allows_users_to_create_topics:
            return
        await bot.set_my_settings(has_topics_enabled=True, allows_users_to_create_topics=True)
        logger.info("Topics in private chats enabled for the bot")
    except Exception as e:
        logger.warning(f"Could not enable topics in private chats: {e}")


def create_thread_router(config: Config) -> Router:
    """Router of thread dialogs; include after the admin panel and before the ask router."""
    router = Router(name="thread_router")
    private = F.chat.type == ChatType.PRIVATE

    @router.message(private, F.forum_topic_created)
    async def on_topic_created(message: Message, thread_service: ThreadService):
        """Remember the topic and whether Telegram named it from the first message."""
        created = message.forum_topic_created
        if message.message_thread_id is None:
            return
        if message.from_user is not None and message.from_user.id == message.bot.id:
            # Topics the bot opened itself are registered when they are created
            return
        await thread_service.register_thread(
            message.chat.id, message.message_thread_id, message.chat.id,
            title=created.name, title_is_implicit=bool(created.is_name_implicit),
        )

    @router.message(private, F.forum_topic_edited)
    async def on_topic_edited(message: Message, thread_service: ThreadService):
        """The user renamed the topic: never rename it automatically."""
        edited = message.forum_topic_edited
        if message.message_thread_id is None or not edited.name:
            return
        await thread_service.register_thread(message.chat.id, message.message_thread_id, message.chat.id)
        await thread_service.set_title(message.chat.id, message.message_thread_id, edited.name)

    @router.message(CommandStart(), private, F.from_user.id != config.admin_id)
    async def cmd_start(message: Message, thread_service: ThreadService, settings_service, config: Config):
        access = await thread_service.check_access(message.from_user.id)
        if access == ACCESS_OK:
            await _reply(message, TEXT_WELCOME)
        else:
            await _deny(message, access, thread_service, config, settings_service)

    @router.message(Command("clear"), private)
    async def cmd_clear(message: Message, thread_service: ThreadService, settings_service, config: Config):
        access = await thread_service.check_access(message.from_user.id)
        if access != ACCESS_OK:
            await _deny(message, access, thread_service, config, settings_service)
            return
        thread_key = _thread_id(message) or MAIN_CHAT
        await thread_service.clear_thread(message.chat.id, thread_key)
        await _reply(message, TEXT_CLEARED if thread_key != MAIN_CHAT else TEXT_MAIN_CLEARED)

    @router.message(Command("delete"), private)
    async def cmd_delete(message: Message, thread_service: ThreadService, settings_service, config: Config):
        access = await thread_service.check_access(message.from_user.id)
        if access != ACCESS_OK:
            await _deny(message, access, thread_service, config, settings_service)
            return
        thread_id = _thread_id(message)
        if thread_id is None:
            await thread_service.clear_thread(message.chat.id, MAIN_CHAT)
            await _reply(message, TEXT_MAIN_CLEARED)
            return
        await thread_service.forget_thread(message.chat.id, thread_id)
        try:
            await message.bot.delete_forum_topic(chat_id=message.chat.id, message_thread_id=thread_id)
        except Exception as e:
            logger.warning(f"Failed to delete topic {thread_id} in {message.chat.id}: {e}")
            await _reply(message, TEXT_DELETE_FAILED)

    async def _route(message: Message, question: str, thread_service: ThreadService,
                     openai_client: OpenAIClient, settings_service, config: Config) -> None:
        # The admin's messages outside topics keep the one-shot answers when threads are off
        if (message.from_user.id == config.admin_id and _thread_id(message) is None
                and not thread_service.enabled):
            raise SkipHandler()
        await handle_thread_message(message, question, thread_service, openai_client,
                                    settings_service, config)

    @router.message(Command("ask"), private)
    async def cmd_ask(message: Message, thread_service: ThreadService, openai_client: OpenAIClient,
                      settings_service, config: Config):
        parts = (message.text or "").split(maxsplit=1)
        question = parts[1].strip() if len(parts) > 1 else ""
        if not question:
            await _reply(message, "❓ Напиши вопрос после команды: /ask твой вопрос")
            return
        await _route(message, question, thread_service, openai_client, settings_service, config)

    @router.message(_is_question)
    async def on_message(message: Message, thread_service: ThreadService, openai_client: OpenAIClient,
                         settings_service, config: Config):
        question = (message.text or message.caption or "").strip() or DEFAULT_IMAGE_QUESTION
        try:
            await _route(message, question, thread_service, openai_client, settings_service, config)
        except SkipHandler:
            raise
        except Exception as e:
            logger.error(f"Error answering in thread: {e}", exc_info=True)
            await _reply(message, "❌ Произошла ошибка при обработке сообщения.")

    @router.callback_query(F.data.startswith(CALLBACK_PREFIX), F.from_user.id == config.admin_id)
    async def on_access_decision(callback: CallbackQuery, thread_service: ThreadService,
                                 settings_service, config: Config):
        lang = _admin_lang(settings_service)
        try:
            action, raw_id = callback.data[len(CALLBACK_PREFIX):].split(":", 1)
            user_id = int(raw_id)
        except ValueError:
            await callback.answer()
            return
        if action not in ("allow", "block"):
            await callback.answer()
            return
        status = ALLOWED if action == "allow" else BLOCKED
        await thread_service.set_user_status(user_id, status)
        result = tr("✅ Доступ разрешён", lang) if status == ALLOWED else tr("⛔ Пользователь заблокирован", lang)
        await callback.answer(result)
        if callback.message is not None and getattr(callback.message, "html_text", None):
            try:
                await callback.message.edit_text(
                    f"{callback.message.html_text}\n\n<b>{html.escape(result)}</b>",
                    parse_mode=ParseMode.HTML, reply_markup=None,
                )
            except Exception as e:
                logger.debug(f"Could not update the access request message: {e}")
        if status == ALLOWED:
            await notify_user_granted(callback.bot, user_id)

    return router


async def notify_user_granted(bot: Bot, user_id: int) -> None:
    """Tell the user that the admin opened access."""
    try:
        await bot.send_message(user_id, TEXT_GRANTED, parse_mode=None)
    except Exception as e:
        logger.info(f"Could not notify user {user_id} about thread access: {e}")
