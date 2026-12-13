"""
Handlers of the Wikipedia plugin.

Replies to users stay Russian like the rest of the bot's chat answers.
When the plugin is off in a chat its filters do not match, so the update
goes on to the other routers as if the plugin were not installed.
"""
import logging
import math
import re
import time
import uuid
from html import escape
from typing import Any, Dict, Optional, Tuple

from aiogram import F, Router
from aiogram.enums import ChatAction, ChatType, ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InputTextMessageContent,
    LinkPreviewOptions,
    Message,
    User,
)

from plugins.base import PluginContext, PluginStorage
from plugins.wikipedia import (
    DEFAULT_LANGUAGE, GROUP_COOLDOWN_KEY, GROUP_KEY, GUEST_COOLDOWN_KEY, GUEST_KEY, LANGUAGE_KEY,
    LANGUAGE_NAMES, LANGUAGES, MAX_COOLDOWN_SECONDS, PRIVATE_COOLDOWN_KEY, PRIVATE_KEY,
)
from plugins.wikipedia.service import WikipediaArticle, WikipediaService


logger = logging.getLogger(__name__)

CALLBACK_MORE = "wiki:more"
CALLBACK_LANGUAGES = "wiki:langs"
CALLBACK_LANGUAGE = "wiki:lang:"
LANGUAGE_STORAGE_KEY = "language"
GROUP_TYPES = (ChatType.GROUP, ChatType.SUPERGROUP)
MAX_EXTRACT_LENGTH = 3000
# Forget anti-spam marks once there are this many (old ones have expired anyway)
MAX_COOLDOWN_ENTRIES = 10_000

TEXT_FETCH_ERROR = "❌ Не удалось получить статью, попробуй позже."
TEXT_RATE_LIMITED = "⏳ Википедия просит подождать: попробуй через {seconds} сек."
TEXT_PICK_LANGUAGE = "🌍 Выбери язык статей Википедии.\nСейчас: {language}"
TEXT_LANGUAGE_SET = "✅ Язык статей: {language}"
TEXT_UNKNOWN_LANGUAGE = "❌ Неизвестный язык. Доступные: {codes}"
TEXT_GROUP_LANGUAGE = (
    "Язык статей в группе задаёт администратор бота. "
    "Статья на другом языке: /wiki и код языка, например /wiki en."
)
TEXT_COOLDOWN = "⏳ Подожди {seconds} сек."
# Under a group article: who asked for it (a "More" press is anonymous otherwise)
TEXT_REQUESTED_BY = "🙋 По запросу {name}"
# Guest query text (the bot's mention already removed): "/wiki", "/wiki en"
GUEST_COMMAND = re.compile(r"^/wiki(?:@\w+)?(?:\s+(.*))?$", re.DOTALL | re.IGNORECASE)
# Name Telegram gives a private topic opened by /wiki
COMMAND_TOPIC_NAME = re.compile(r"^/wiki(?:@\w+)?(?:\s|$)", re.IGNORECASE)
TOPIC_TITLE = "📖 Википедия"
BUTTON_MORE = "🎲 Ещё"
BUTTON_ARTICLE = "🎲 Статья"
BUTTON_LANGUAGE = "🌍 Язык"
BUTTON_READ = "Читать полностью"


def is_enabled(chat: Chat, settings_service) -> bool:
    """Whether the plugin works in this chat: private chats and groups are separate."""
    if settings_service is None:
        return False
    if chat.type == ChatType.PRIVATE:
        return bool(settings_service.get(PRIVATE_KEY))
    if chat.type in GROUP_TYPES:
        return bool(settings_service.get(GROUP_KEY, chat.id))
    return False


def _normalize(code: Optional[str]) -> str:
    return (code or "").strip().lower().split("-")[0]


async def user_language(storage: PluginStorage, user: User) -> str:
    """The user's choice; before one, the Telegram app language if offered, else Russian."""
    saved = await storage.get(user.id, LANGUAGE_STORAGE_KEY)
    if saved in LANGUAGE_NAMES:
        return saved
    code = _normalize(user.language_code)
    return code if code in LANGUAGE_NAMES else DEFAULT_LANGUAGE


async def chat_language(chat: Chat, user: Optional[User], settings_service,
                        storage: PluginStorage) -> str:
    """Article language: the user's own in a private chat, the group's setting in a group."""
    if chat.type == ChatType.PRIVATE and user is not None:
        return await user_language(storage, user)
    language = settings_service.get(LANGUAGE_KEY, chat.id)
    return language if language in LANGUAGE_NAMES else DEFAULT_LANGUAGE


def article_text(article: WikipediaArticle, requester: str = "") -> str:
    """Article in HTML; ``requester`` (groups) goes right above the link."""
    extract = article.extract
    if len(extract) > MAX_EXTRACT_LENGTH:
        extract = extract[:MAX_EXTRACT_LENGTH].rsplit(" ", 1)[0] + "…"
    parts = [f"<b>{escape(article.title)}</b>"]
    if extract:
        parts.append(escape(extract))
    link = f'<a href="{escape(article.url, quote=True)}">{BUTTON_READ}</a>'
    if requester:
        link = TEXT_REQUESTED_BY.format(name=escape(requester)) + "\n" + link
    parts.append(link)
    return "\n\n".join(parts)


def more_callback(language: Optional[str] = None) -> str:
    """"More" button data; with a language it keeps the one asked for in /wiki <code>."""
    return f"{CALLBACK_MORE}:{language}" if language else CALLBACK_MORE


def parse_more(data: Optional[str]) -> Tuple[bool, Optional[str]]:
    """(is a "More" button, language fixed in it or None)."""
    if data == CALLBACK_MORE:
        return True, None
    prefix = f"{CALLBACK_MORE}:"
    if data and data.startswith(prefix):
        code = data[len(prefix):]
        return True, code if code in LANGUAGE_NAMES else None
    return False, None


def article_keyboard(private: bool, language: Optional[str] = None) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text=BUTTON_MORE, callback_data=more_callback(language))]
    if private:
        row.append(InlineKeyboardButton(text=BUTTON_LANGUAGE, callback_data=CALLBACK_LANGUAGES))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def languages_keyboard(current: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            text=f"✅ {name}" if code == current else name,
            callback_data=f"{CALLBACK_LANGUAGE}{code}",
        )
        for code, name in LANGUAGES
    ]
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _answer_guest(message: Message, text: str, html: bool = False,
                        preview_url: Optional[str] = None) -> None:
    """The single reply to a guest query (Guest Mode answers are inline results)."""
    await message.answer_guest_query(result=InlineQueryResultArticle(
        id=uuid.uuid4().hex,
        title="Wikipedia",
        input_message_content=InputTextMessageContent(
            message_text=text,
            parse_mode=ParseMode.HTML if html else None,
            link_preview_options=LinkPreviewOptions(
                is_disabled=preview_url is None, url=preview_url,
            ),
        ),
    ))


class Cooldowns:
    """In-memory anti-spam: one article per key (chat or user) in N seconds."""

    def __init__(self):
        self._last: Dict[Tuple[str, int], float] = {}

    def hit(self, key: Tuple[str, int], seconds: Any) -> int:
        """Seconds left to wait (nothing recorded), or 0 after recording this article."""
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
            return 0
        now = time.monotonic()
        last = self._last.get(key)
        if last is not None and now - last < seconds:
            return max(1, math.ceil(seconds - (now - last)))
        if len(self._last) >= MAX_COOLDOWN_ENTRIES:
            self._last = {k: v for k, v in self._last.items() if now - v < MAX_COOLDOWN_SECONDS}
        self._last[key] = now
        return 0


class WikipediaHandlers:
    """Handler logic, kept apart from the router to be testable."""

    def __init__(self, service: WikipediaService, storage: PluginStorage,
                 admin_id: Optional[int] = None):
        self.service = service
        self.storage = storage
        self.admin_id = admin_id
        self.cooldowns = Cooldowns()

    def _wait(self, chat: Chat, user: Optional[User], settings_service) -> int:
        """Anti-spam of a chat article: per group, or per user in a private chat."""
        if chat.type in GROUP_TYPES:
            return self.cooldowns.hit(("group", chat.id),
                                      settings_service.get(GROUP_COOLDOWN_KEY, chat.id))
        if user is None or user.id == self.admin_id:
            return 0
        return self.cooldowns.hit(("private", user.id), settings_service.get(PRIVATE_COOLDOWN_KEY))

    async def send_article(self, message: Message, language: str, fixed: bool = False,
                           requester: Optional[User] = None) -> None:
        """
        Fetch a random article and send it to the chat of ``message`` (same topic).

        ``fixed``: the language was asked for explicitly, the "More" button keeps it;
        otherwise "More" takes the chat's language at the moment it is pressed.
        ``requester``: in groups their name is shown under the article (plain text,
        no mention, so nobody gets notified).
        """
        chat = message.chat
        private = chat.type == ChatType.PRIVATE
        keyboard = article_keyboard(private, language if fixed else None)
        name = requester.full_name.strip() if requester is not None and not private else ""
        try:
            await message.bot.send_chat_action(
                chat.id, ChatAction.TYPING,
                message_thread_id=message.message_thread_id if message.is_topic_message else None,
            )
        except Exception as e:
            logger.debug(f"Typing action failed: {e}")
        article = await self.service.get_random_article(language)
        if article is None:
            text = self._failure_text()
            if name:
                text += "\n" + TEXT_REQUESTED_BY.format(name=name)
            await message.answer(text, reply_markup=keyboard, parse_mode=None)
            return
        await message.answer(
            article_text(article, name),
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
            link_preview_options=LinkPreviewOptions(is_disabled=False, url=article.url),
        )
        logger.info("Wikipedia article sent", extra={"chat_id": chat.id, "language": language})

    async def wiki(self, message: Message, settings_service,
                   command: Optional[CommandObject] = None) -> None:
        """/wiki — article in the chat's language; /wiki <code> — in that language, once."""
        argument = _normalize(command.args if command else None)
        if argument:
            if argument not in LANGUAGE_NAMES:
                await message.answer(
                    TEXT_UNKNOWN_LANGUAGE.format(codes=", ".join(LANGUAGE_NAMES)), parse_mode=None,
                )
                return
        seconds = self._wait(message.chat, message.from_user, settings_service)
        if seconds:
            await message.answer(TEXT_COOLDOWN.format(seconds=seconds), parse_mode=None)
            return
        if argument:
            await self.send_article(message, argument, fixed=True, requester=message.from_user)
            return
        language = await chat_language(message.chat, message.from_user, settings_service, self.storage)
        await self.send_article(message, language, requester=message.from_user)

    async def guest(self, message: Message, text: str, settings_service) -> bool:
        """
        Guest Mode: "@bot /wiki [code]" in a chat without the bot. One reply per
        query and no buttons; the language is the user's own or the one asked for.
        """
        match = GUEST_COMMAND.match(text or "")
        if match is None or settings_service is None or not settings_service.get(GUEST_KEY):
            return False
        argument = _normalize(match.group(1))
        if argument and argument not in LANGUAGE_NAMES:
            await _answer_guest(message, TEXT_UNKNOWN_LANGUAGE.format(codes=", ".join(LANGUAGE_NAMES)))
            return True
        user = message.from_user or message.guest_bot_caller_user
        # Replaces the general guest anti-spam, which plugins' queries skip
        if user is not None and user.id != self.admin_id:
            seconds = self.cooldowns.hit(("guest", user.id), settings_service.get(GUEST_COOLDOWN_KEY))
            if seconds:
                await _answer_guest(message, TEXT_COOLDOWN.format(seconds=seconds))
                return True
        if argument:
            language = argument
        elif user is not None:
            language = await user_language(self.storage, user)
        else:
            language = DEFAULT_LANGUAGE
        article = await self.service.get_random_article(language)
        if article is None:
            await _answer_guest(message, self._failure_text())
            return True
        await _answer_guest(message, article_text(article), html=True, preview_url=article.url)
        logger.info("Wikipedia article sent to a guest query", extra={"language": language})
        return True

    async def name_topic(self, message: Message, thread_service=None) -> None:
        """
        In topic mode the Telegram client opens a new topic for /wiki sent
        from the main input and names it after the command ("/wiki"). Such a
        topic gets a readable name instead. Topics the user named, or that the
        bot already renamed, are left alone (ThreadService.needs_title, which
        also honours the "topic titles" setting of threads).
        """
        thread_id = message.message_thread_id
        if thread_service is None or message.chat.type != ChatType.PRIVATE or thread_id is None:
            return
        chat_id = message.chat.id
        try:
            if not await thread_service.needs_title(chat_id, thread_id):
                return
            thread = await thread_service.get_thread(chat_id, thread_id)
            if thread is None or not COMMAND_TOPIC_NAME.match(thread.title or ""):
                return
            await message.bot.edit_forum_topic(
                chat_id=chat_id, message_thread_id=thread_id, name=TOPIC_TITLE,
            )
            await thread_service.set_title(chat_id, thread_id, TOPIC_TITLE, auto=True)
        except Exception as e:
            logger.warning(f"Failed to rename topic {thread_id} in {chat_id}: {e}")

    def _failure_text(self) -> str:
        """Why there is no article: the API's rate limit pause or a generic error."""
        seconds = self.service.retry_after()
        if isinstance(seconds, int) and seconds > 0:
            return TEXT_RATE_LIMITED.format(seconds=seconds)
        return TEXT_FETCH_ERROR

    @staticmethod
    def _article_button() -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=BUTTON_ARTICLE, callback_data=CALLBACK_MORE),
        ]])

    async def more(self, callback: CallbackQuery, settings_service, admin_service=None) -> None:
        message = callback.message
        if not isinstance(message, Message) or not is_enabled(message.chat, settings_service):
            await callback.answer()
            return
        chat = message.chat
        if chat.type in GROUP_TYPES:
            # Callbacks bypass GroupCheckMiddleware: respect disabled and pending groups here
            if admin_service is not None and await admin_service.is_group_enabled(chat.id) is False:
                await callback.answer()
                return
        seconds = self._wait(chat, callback.from_user, settings_service)
        if seconds:
            await callback.answer(TEXT_COOLDOWN.format(seconds=seconds))
            return
        await callback.answer()
        _, fixed_language = parse_more(callback.data)
        # callback.message is the bot's article: the presser is callback.from_user
        if fixed_language:
            await self.send_article(message, fixed_language, fixed=True, requester=callback.from_user)
            return
        language = await chat_language(chat, callback.from_user, settings_service, self.storage)
        await self.send_article(message, language, requester=callback.from_user)

    async def languages(self, callback: CallbackQuery, settings_service) -> None:
        message = callback.message
        if not isinstance(message, Message) or not is_enabled(message.chat, settings_service):
            await callback.answer()
            return
        if message.chat.type != ChatType.PRIVATE:
            await callback.answer(TEXT_GROUP_LANGUAGE, show_alert=True)
            return
        await callback.answer()
        current = await user_language(self.storage, callback.from_user)
        await message.answer(
            TEXT_PICK_LANGUAGE.format(language=LANGUAGE_NAMES[current]),
            reply_markup=languages_keyboard(current), parse_mode=None,
        )

    async def set_language(self, callback: CallbackQuery, settings_service) -> None:
        message = callback.message
        if not isinstance(message, Message) or not is_enabled(message.chat, settings_service):
            await callback.answer()
            return
        if message.chat.type != ChatType.PRIVATE:
            await callback.answer(TEXT_GROUP_LANGUAGE, show_alert=True)
            return
        code = (callback.data or "")[len(CALLBACK_LANGUAGE):]
        if code not in LANGUAGE_NAMES:
            await callback.answer()
            return
        await self.storage.set(callback.from_user.id, LANGUAGE_STORAGE_KEY, code)
        text = TEXT_LANGUAGE_SET.format(language=LANGUAGE_NAMES[code])
        await callback.answer(text)
        try:
            await message.edit_text(text, reply_markup=self._article_button(), parse_mode=None)
        except Exception as e:
            logger.debug(f"Could not edit the language picker: {e}")


def create_wikipedia_router(context: PluginContext) -> Router:
    service = WikipediaService()
    context.on_shutdown(service.close)
    handlers = WikipediaHandlers(service, context.storage,
                                 admin_id=getattr(context.config, "admin_id", None))
    context.on_guest(handlers.guest)
    router = Router(name="plugin_wikipedia")

    def enabled(message: Message, settings_service=None) -> bool:
        return is_enabled(message.chat, settings_service)

    @router.message(Command("wiki"), enabled)
    async def on_wiki(message: Message, settings_service, command: CommandObject,
                      thread_service=None):
        await handlers.wiki(message, settings_service, command)
        # After the answer: the topic Telegram opened for the command is registered by now
        await handlers.name_topic(message, thread_service)

    @router.callback_query(lambda callback: parse_more(callback.data)[0])
    async def on_more(callback: CallbackQuery, settings_service, admin_service=None):
        await handlers.more(callback, settings_service, admin_service)

    @router.callback_query(F.data == CALLBACK_LANGUAGES)
    async def on_languages(callback: CallbackQuery, settings_service):
        await handlers.languages(callback, settings_service)

    @router.callback_query(F.data.startswith(CALLBACK_LANGUAGE))
    async def on_set_language(callback: CallbackQuery, settings_service):
        await handlers.set_language(callback, settings_service)

    return router
