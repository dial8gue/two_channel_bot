"""Tests of threads: repositories, ThreadService, the thread router and the admin API."""
from datetime import datetime, timedelta
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram_dialog.test_tools.keyboard import InlineButtonTextLocator
from aiohttp.test_utils import TestClient, TestServer

from bot.routers import thread_router as tr_mod
from bot.routers.thread_router import extract_quote, handle_thread_message, send_answer
from database.broadcast_repository import PrivateUserRepository
from database.connection import DatabaseConnection
from database.thread_repository import ThreadRepository, ThreadUserRepository
from openai_client.client import OpenAIClient
from services.settings_service import (
    GUEST_SCOPE, SETTINGS, SETTINGS_BY_KEY, THREADS_SCOPE, SettingsService, guest_sections,
    guest_specs, thread_sections, thread_specs,
)
from services.thread_service import (
    ACCESS_BLOCKED, ACCESS_DENIED, ACCESS_DISABLED, ACCESS_OK, ACCESS_PENDING, ALLOWED, BLOCKED,
    PENDING, ThreadService, build_user_content,
)
from tests.unit.test_group_settings import FakeGroupRepo
from tests.unit.test_panel import all_buttons, click_on, env, open_panel  # noqa: F401
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from tests.unit.test_webapp import BOT_TOKEN, auth
from webapp import server

ADMIN = 1
USER = 500
BOT_ID = 999
TOPIC = 42


def _config(**overrides):
    values = dict(
        admin_id=ADMIN, timezone=None, threads_enabled=True, threads_access="allowlist",
        threads_access_requests=True, threads_history_messages=20, threads_quote_context=2,
        threads_auto_title=True,
        threads_retention_days=30, threads_user_debounce_seconds=0,
        threads_user_daily_requests=0, threads_user_daily_tokens=0,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
async def db(tmp_path):
    connection = DatabaseConnection(str(tmp_path / "bot.db"))
    await connection.init_db()
    try:
        yield connection
    finally:
        await connection.close()


@pytest.fixture
def config():
    return _config()


@pytest.fixture
def service(db, config):
    return ThreadService(ThreadRepository(db), ThreadUserRepository(db), config)


# ---------------------------------------------------------------------- #
# Prompt content                                                         #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestUserContent:
    def test_plain_text(self):
        assert build_user_content("  привет ") == "привет"

    def test_quote_of_bot_answer_and_image(self):
        text = build_user_content("а подробнее?", quote="первый пункт", quote_is_bot=True,
                                  image_description="кот")
        assert text == "[Цитата из твоего ответа]\n«первый пункт»\n\n[Изображение: кот]\n\nа подробнее?"

    def test_quote_of_user_message_is_trimmed(self):
        text = build_user_content("что скажешь?", quote="x" * 5000)
        assert text.startswith("[Цитата]\n«")
        assert len(text) < 1600 and "…»" in text


# ---------------------------------------------------------------------- #
# ThreadService                                                          #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestAccess:
    async def test_admin_always_has_access(self, service, config):
        config.threads_enabled = False
        config.threads_access = "admin"
        assert await service.check_access(ADMIN) == ACCESS_OK

    async def test_disabled(self, service, config):
        config.threads_enabled = False
        assert await service.check_access(USER) == ACCESS_DISABLED

    async def test_allowlist_flow(self, service):
        assert await service.check_access(USER) == ACCESS_DENIED
        assert await service.request_access(USER, "Иван") is True
        # A second request does not notify the admin again
        assert await service.request_access(USER, "Иван") is False
        assert await service.check_access(USER) == ACCESS_PENDING
        await service.set_user_status(USER, ALLOWED)
        assert await service.check_access(USER) == ACCESS_OK
        await service.set_user_status(USER, BLOCKED)
        assert await service.check_access(USER) == ACCESS_BLOCKED
        await service.remove_user(USER)
        assert await service.check_access(USER) == ACCESS_DENIED

    async def test_modes(self, service, config):
        await service.set_user_status(USER, ALLOWED)
        config.threads_access = "admin"
        assert await service.check_access(USER) == ACCESS_DENIED
        config.threads_access = "all"
        assert await service.check_access(USER + 1) == ACCESS_OK
        await service.set_user_status(USER + 1, BLOCKED)
        assert await service.check_access(USER + 1) == ACCESS_BLOCKED

    async def test_requests_only_in_allowlist_mode(self, service, config):
        config.threads_access_requests = False
        assert not service.accepts_requests
        assert await service.request_access(USER, "Иван") is False
        config.threads_access_requests = True
        config.threads_access = "admin"
        assert not service.accepts_requests

    async def test_list_users_pending_first(self, service):
        await service.set_user_status(USER, ALLOWED, "Аня")
        await service.set_user_status(USER + 1, BLOCKED, "Боб")
        await service.request_access(USER + 2, "Вера")
        users = (await service.list_users())["users"]
        assert users[0]["status"] == PENDING and users[0]["name"] == "Вера"
        assert {u["status"] for u in users[1:]} == {ALLOWED, BLOCKED}

    async def test_list_has_everyone_who_wrote(self, service, config, db):
        """Mode "all": people without a status are listed too (from private chats and topics)."""
        config.threads_access = "all"
        private = PrivateUserRepository(db)
        await private.touch(USER, "Анна Петрова", "anna_p")
        await private.touch(ADMIN, "Админ", "boss")
        await service.register_thread(USER + 1, TOPIC, USER + 1)
        await service.record_usage(USER, 50)
        await service.set_user_status(USER + 2, BLOCKED, "Боб")

        data = await service.list_users()
        by_id = {u["user_id"]: u for u in data["users"]}
        assert set(by_id) == {USER, USER + 1, USER + 2}  # the admin is not listed
        assert by_id[USER]["name"] == "Анна Петрова" and by_id[USER]["username"] == "anna_p"
        assert by_id[USER]["status"] is None and by_id[USER]["access"] == ACCESS_OK
        assert by_id[USER]["tokens_today"] == 50 and by_id[USER]["last_activity"]
        assert by_id[USER + 1]["threads"] == 1 and by_id[USER + 1]["name"] == str(USER + 1)
        assert by_id[USER + 2]["access"] == ACCESS_BLOCKED
        assert data["counts"] == {"all": 3, PENDING: 0, ALLOWED: 0, BLOCKED: 1}

        blocked = await service.list_users(BLOCKED)
        assert [u["user_id"] for u in blocked["users"]] == [USER + 2]
        # Case-insensitive search by name (Cyrillic), @username and id
        assert [u["user_id"] for u in (await service.list_users(query="анна"))["users"]] == [USER]
        assert [u["user_id"] for u in (await service.list_users(query="@ANNA"))["users"]] == [USER]
        assert [u["user_id"] for u in (await service.list_users(query=str(USER + 1)))["users"]] == [USER + 1]

    async def test_resolve_and_default_choice(self, service, db, config):
        await PrivateUserRepository(db).touch(USER, "Анна", "anna_p")
        assert await service.resolve_user("@Anna_P") == USER
        assert await service.resolve_user("@nobody") is None
        assert await service.resolve_user("777") == 777
        assert await service.resolve_user("0") is None and await service.resolve_user("abc") is None

        await service.set_user_choice(USER, BLOCKED)
        assert (await service.user_card(USER))["access"] == ACCESS_BLOCKED
        await service.set_user_choice(USER, "default")
        card = await service.user_card(USER)
        assert card["status"] is None and card["access"] == ACCESS_DENIED
        config.threads_access = "all"
        assert (await service.user_card(USER))["access"] == ACCESS_OK
        with pytest.raises(ValueError):
            await service.set_user_choice(USER, PENDING)
        # Unknown id typed by the admin
        card = await service.user_card(777)
        assert card["name"] == "777" and card["threads"] == 0 and card["status"] is None


@pytest.mark.unit
class TestLimits:
    async def test_admin_has_no_limits(self, service, config):
        config.threads_user_daily_requests = 1
        await service.record_usage(ADMIN, 10)
        await service.record_usage(ADMIN, 10)
        service.begin_request(ADMIN)
        assert await service.check_limits(ADMIN) is None

    async def test_busy_and_debounce(self, service, config):
        config.threads_user_debounce_seconds = 60
        assert await service.check_limits(USER) is None
        service.begin_request(USER)
        assert (await service.check_limits(USER)).reason == "busy"
        service.end_request(USER)
        limit = await service.check_limits(USER)
        assert limit.reason == "debounce" and 0 < limit.retry_after <= 60

    async def test_daily_requests_and_tokens(self, service, config):
        config.threads_user_daily_requests = 2
        config.threads_user_daily_tokens = 1000
        await service.record_usage(USER, 100)
        assert await service.check_limits(USER) is None
        await service.record_usage(USER, 950)
        assert (await service.check_limits(USER)).reason == "requests"
        config.threads_user_daily_requests = 0
        assert (await service.check_limits(USER)).reason == "tokens"
        config.threads_user_daily_tokens = 0
        assert await service.check_limits(USER) is None


@pytest.mark.unit
class TestHistory:
    async def test_dialog_window_and_order(self, service, config):
        config.threads_history_messages = 3
        await service.register_thread(USER, TOPIC, USER)
        await service.save_exchange(USER, TOPIC, "вопрос 1", [10], "ответ 1", [11])
        await service.save_exchange(USER, TOPIC, "вопрос 2", [12], "ответ 2", [13, 14])
        dialog = await service.build_dialog(USER, TOPIC, "вопрос 3")
        # Window of 3 starts with "ответ 1", which is dropped: a dialog starts with the user
        assert dialog == [
            {"role": "user", "content": "вопрос 2"},
            {"role": "assistant", "content": "ответ 2"},
            {"role": "user", "content": "вопрос 3"},
        ]
        # Other topics are separate dialogs
        assert await service.build_dialog(USER, TOPIC + 1, "x") == [{"role": "user", "content": "x"}]

    async def _long_dialog(self, service, config):
        """10 exchanges: user message ids 100+i, answers 200+i; window of the last 4 messages."""
        config.threads_history_messages = 4
        for i in range(10):
            await service.save_exchange(USER, TOPIC, f"вопрос {i}", [100 + i], f"ответ {i}", [200 + i])

    async def test_quote_context_around_old_message(self, service, config):
        await self._long_dialog(service, config)
        context = await service.quote_context(USER, TOPIC, 203)
        # 2 messages before and 2 after "ответ 3"
        assert context.split("\n")[1] == "Ты: ответ 2"
        assert "Собеседник: вопрос 3" in context
        assert "Ты (← на это сообщение отвечает собеседник): ответ 3" in context
        assert "Собеседник: вопрос 4" in context and "Ты: ответ 4" in context
        assert "вопрос 2" not in context and "вопрос 5" not in context

    async def test_quote_context_does_not_repeat_the_window(self, service, config):
        await self._long_dialog(service, config)
        # "ответ 7" is just before the window (вопрос 8 .. ответ 9): the window is not repeated
        context = await service.quote_context(USER, TOPIC, 207)
        assert "ответ 7" in context and "вопрос 7" in context and "ответ 6" in context
        assert "вопрос 8" not in context

    async def test_no_quote_context(self, service, config):
        await self._long_dialog(service, config)
        assert await service.quote_context(USER, TOPIC, 209) is None   # inside the window
        assert await service.quote_context(USER, TOPIC, 5) is None     # not stored
        config.threads_quote_context = 0
        assert await service.quote_context(USER, TOPIC, 203) is None

    async def test_quote_context_only_in_the_request(self, service, config):
        await self._long_dialog(service, config)
        bot, client = _bot(), _client()
        message = _message(bot, "напомни, о чём это было?", user_id=USER,
                           reply=_reply(BOT_ID, "ответ 3", 203))
        await service.set_user_status(USER, ALLOWED)
        await handle_thread_message(message, "напомни, о чём это было?", service, client,
                                    _settings(), config)
        last = client.answer_in_thread.call_args.args[0][-1]["content"]
        assert last.startswith("[Более ранняя часть вашего диалога вокруг цитаты")
        assert last.endswith("[Цитата из твоего ответа]\n«ответ 3»\n\nнапомни, о чём это было?")
        stored = (await service.history(USER, TOPIC))[-2].content
        assert stored == "[Цитата из твоего ответа]\n«ответ 3»\n\nнапомни, о чём это было?"

    async def test_find_part_of_long_answer(self, service):
        await service.save_exchange(USER, TOPIC, "вопрос", [10], "длинный ответ", [11, 12])
        entry = await service.find_message(USER, TOPIC, 12)
        assert entry.role == "assistant" and entry.content == "длинный ответ"
        assert await service.find_message(USER, TOPIC, 1) is None
        assert await service.find_message(USER, TOPIC + 1, 12) is None

    async def test_clear_forget_and_cleanup(self, service, db):
        await service.register_thread(USER, TOPIC, USER)
        await service.save_exchange(USER, TOPIC, "q", [1], "a", [2])
        assert await service.clear_thread(USER, TOPIC) == 2
        assert await service.get_thread(USER, TOPIC) is not None
        await service.forget_thread(USER, TOPIC)
        assert await service.get_thread(USER, TOPIC) is None

        await service.register_thread(USER, TOPIC, USER)
        await service.register_thread(USER, TOPIC + 1, USER)
        await service.save_exchange(USER, TOPIC, "q", [1], "a", [2])
        conn = await db.get_connection()
        await conn.execute("UPDATE threads SET last_activity_at = ? WHERE thread_id = ?",
                           (datetime.now() - timedelta(days=31), TOPIC))
        await conn.commit()
        assert await service.cleanup(force=True) == 1
        assert await service.get_thread(USER, TOPIC) is None
        assert await service.get_thread(USER, TOPIC + 1) is not None
        # Not more often than once an hour
        assert await service.cleanup() == 0

    async def test_titles(self, service, config):
        await service.register_thread(USER, TOPIC, USER, title="Привет как дела", title_is_implicit=True)
        assert await service.needs_title(USER, TOPIC)
        # Registering again on a new message keeps the flag
        await service.register_thread(USER, TOPIC, USER)
        assert await service.needs_title(USER, TOPIC)
        config.threads_auto_title = False
        assert not await service.needs_title(USER, TOPIC)
        config.threads_auto_title = True
        await service.set_title(USER, TOPIC, "Погода", auto=True)
        assert not await service.needs_title(USER, TOPIC)
        thread = await service.get_thread(USER, TOPIC)
        assert thread.title == "Погода" and thread.auto_titled

    async def test_named_topic_is_not_renamed(self, service):
        await service.register_thread(USER, TOPIC, USER, title="Мой проект", title_is_implicit=False)
        assert not await service.needs_title(USER, TOPIC)

    async def test_forget_user_threads(self, service):
        await service.register_thread(USER, TOPIC, USER)
        await service.register_thread(USER, TOPIC + 1, USER)
        await service.register_thread(USER + 1, TOPIC, USER + 1)
        await service.save_exchange(USER, TOPIC, "q", [1], "a", [2])
        assert await service.forget_user_threads(USER) == 2
        card = await service.user_card(USER)
        assert card["threads"] == 0 and card["messages"] == 0
        assert (await service.user_card(USER + 1))["threads"] == 1


# ---------------------------------------------------------------------- #
# Router                                                                 #
# ---------------------------------------------------------------------- #

_ids = count(1000)


def _bot():
    bot = AsyncMock()
    bot.id = BOT_ID
    bot.send_message.side_effect = lambda *a, **k: SimpleNamespace(message_id=next(_ids))
    bot.create_forum_topic.return_value = SimpleNamespace(message_thread_id=77)
    bot.me.return_value = SimpleNamespace(username="test_bot")
    return bot


def _message(bot, text="вопрос", user_id=USER, thread_id=TOPIC, reply=None, quote=None, message_id=None):
    return SimpleNamespace(
        message_id=message_id or next(_ids),
        message_thread_id=thread_id,
        is_topic_message=thread_id is not None,
        chat=SimpleNamespace(id=user_id, type="private"),
        from_user=SimpleNamespace(id=user_id, is_bot=False, first_name="Иван", last_name=None,
                                  username="ivan"),
        text=text, caption=None, photo=None, sticker=None, animation=None,
        reply_to_message=reply, quote=quote, bot=bot,
    )


def _reply(from_id, text, message_id, topic_created=False):
    return SimpleNamespace(
        message_id=message_id, from_user=SimpleNamespace(id=from_id), text=text, caption=None,
        forum_topic_created=SimpleNamespace(name="t") if topic_created else None,
        photo=None, sticker=None, animation=None,
    )


def _client(answer="ответ", tokens=120, title="Короткое название"):
    client = MagicMock()
    client.effective.return_value = SimpleNamespace(vision_enabled=False)
    client.answer_in_thread = AsyncMock(return_value=(answer, tokens))
    client.generate_thread_title = AsyncMock(return_value=title)
    return client


def _settings(overrides=None):
    settings = MagicMock()
    settings.group_overrides.return_value = overrides or {}
    settings.get.return_value = "ru"
    return settings


def _sent_texts(bot):
    return [c.args[1] for c in bot.send_message.call_args_list]


@pytest.mark.unit
class TestQuotes:
    async def test_topic_service_message_is_not_a_quote(self, service):
        bot = _bot()
        message = _message(bot, reply=_reply(USER, None, TOPIC, topic_created=True))
        assert await extract_quote(message, service, USER, TOPIC) == (None, False)
        # Same when only the id matches the topic
        message = _message(bot, reply=_reply(USER, "текст", TOPIC))
        assert await extract_quote(message, service, USER, TOPIC) == (None, False)

    async def test_selected_fragment_wins(self, service):
        bot = _bot()
        message = _message(bot, reply=_reply(BOT_ID, "весь ответ", 5),
                           quote=SimpleNamespace(text="фрагмент"))
        assert await extract_quote(message, service, USER, TOPIC) == ("фрагмент", True)

    async def test_part_of_long_bot_answer_gives_full_answer(self, service):
        await service.save_exchange(USER, TOPIC, "вопрос", [3], "часть 1 часть 2", [4, 5])
        bot = _bot()
        message = _message(bot, reply=_reply(BOT_ID, "часть 2", 5))
        assert await extract_quote(message, service, USER, TOPIC) == ("часть 1 часть 2", True)

    async def test_reply_to_own_or_old_message_uses_its_text(self, service):
        bot = _bot()
        message = _message(bot, reply=_reply(USER, "моё старое сообщение", 3))
        assert await extract_quote(message, service, USER, TOPIC) == ("моё старое сообщение", False)
        # A bot message missing from the history (out of the window, cleared)
        message = _message(bot, reply=_reply(BOT_ID, "давний ответ", 4))
        assert await extract_quote(message, service, USER, TOPIC) == ("давний ответ", True)


@pytest.mark.unit
class TestHandleMessage:
    async def test_answer_in_topic_with_history_and_quote(self, service, config):
        await service.set_user_status(USER, ALLOWED)
        await service.save_exchange(USER, TOPIC, "вопрос 1", [3], "ответ 1", [4])
        bot, client = _bot(), _client()
        message = _message(bot, "а почему?", reply=_reply(BOT_ID, "ответ 1", 4))
        await handle_thread_message(message, "а почему?", service, client, _settings(), config)

        dialog = client.answer_in_thread.call_args.args[0]
        assert dialog[:2] == [{"role": "user", "content": "вопрос 1"},
                              {"role": "assistant", "content": "ответ 1"}]
        assert dialog[-1] == {"role": "user",
                              "content": "[Цитата из твоего ответа]\n«ответ 1»\n\nа почему?"}
        call = bot.send_message.call_args
        assert call.args[:2] == (USER, "ответ")
        assert call.kwargs["message_thread_id"] == TOPIC
        # Nothing was written after the question: a plain message, no reply
        assert "reply_parameters" not in call.kwargs
        history = await service.history(USER, TOPIC)
        assert [h.content for h in history][-2:] == [dialog[-1]["content"], "ответ"]
        assert (await service.user_card(USER))["tokens_today"] == 120
        # The topic was not named by Telegram: no rename
        bot.edit_forum_topic.assert_not_called()

    async def test_reply_when_user_wrote_after_the_question(self, service, config):
        bot = _bot()
        message = _message(bot, user_id=ADMIN)
        client = _client()

        async def answer_while_user_writes(*args, **kwargs):
            # The next message arrives while the question is being answered
            service.note_incoming(ADMIN, TOPIC, message.message_id + 1)
            return "ответ", 10

        client.answer_in_thread = AsyncMock(side_effect=answer_while_user_writes)
        await handle_thread_message(message, "q", service, client, _settings(), config)
        answer = bot.send_message.call_args
        assert answer.kwargs["reply_parameters"].message_id == message.message_id
        # Other threads are not affected
        assert service.is_latest_incoming(ADMIN, TOPIC + 1, 1)

    async def test_profile_overrides_are_passed(self, service, config):
        bot, client = _bot(), _client()
        overrides = {"openai_model": "thread-model"}
        settings = _settings(overrides)
        await handle_thread_message(_message(bot, user_id=ADMIN), "q", service, client, settings, config)
        settings.group_overrides.assert_called_with(THREADS_SCOPE)
        assert client.answer_in_thread.call_args.kwargs["overrides"] == overrides

    async def test_implicit_topic_is_renamed(self, service, config):
        await service.register_thread(ADMIN, TOPIC, ADMIN, title="как сварить борщ", title_is_implicit=True)
        bot, client = _bot(), _client(title="Рецепт борща")
        await handle_thread_message(_message(bot, user_id=ADMIN), "как сварить борщ", service, client,
                                    _settings(), config)
        bot.edit_forum_topic.assert_awaited_once_with(chat_id=ADMIN, message_thread_id=TOPIC,
                                                      name="Рецепт борща")
        assert not await service.needs_title(ADMIN, TOPIC)

    async def test_unknown_user_requests_access(self, service, config):
        bot, client = _bot(), _client()
        await handle_thread_message(_message(bot), "q", service, client, _settings(), config)
        client.answer_in_thread.assert_not_called()
        recipients = [c.args[0] for c in bot.send_message.call_args_list]
        assert recipients == [ADMIN, USER]
        request = bot.send_message.call_args_list[0]
        assert "просит доступ" in request.args[1]
        assert request.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == f"thr:allow:{USER}"
        assert _sent_texts(bot)[1] == tr_mod.TEXT_REQUESTED
        assert (await service.get_user(USER)).status == PENDING

        # Waiting: no second request to the admin
        bot.send_message.reset_mock()
        await handle_thread_message(_message(bot), "q", service, client, _settings(), config)
        assert _sent_texts(bot) == [tr_mod.TEXT_PENDING]

    async def test_limit_message(self, service, config):
        config.threads_user_daily_requests = 1
        await service.set_user_status(USER, ALLOWED)
        await service.record_usage(USER, 5)
        bot, client = _bot(), _client()
        await handle_thread_message(_message(bot), "q", service, client, _settings(), config)
        client.answer_in_thread.assert_not_called()
        assert _sent_texts(bot) == [tr_mod.TEXT_REQUESTS.format(limit=1)]

    async def test_message_outside_topics_opens_a_topic(self, service, config):
        bot, client = _bot(), _client(title="Тема")
        message = _message(bot, "расскажи про Луну", user_id=ADMIN, thread_id=None)
        await handle_thread_message(message, "расскажи про Луну", service, client, _settings(), config)
        bot.create_forum_topic.assert_awaited_once_with(chat_id=ADMIN, name="расскажи про Луну")
        texts = _sent_texts(bot)
        assert texts[0] == tr_mod.TEXT_NEW_TOPIC.format(link="https://t.me/test_bot/77")
        answer = bot.send_message.call_args_list[-1]
        assert answer.kwargs["message_thread_id"] == 77 and "reply_parameters" not in answer.kwargs
        assert len(await service.history(ADMIN, 77)) == 2
        # The topic got a name from the question: renamed after the answer
        bot.edit_forum_topic.assert_awaited_once()

    async def test_main_chat_is_one_dialog_without_topics(self, service, config):
        bot, client = _bot(), _client()
        bot.create_forum_topic.side_effect = TelegramBadRequest(method=MagicMock(), message="not available")
        message = _message(bot, "q", user_id=ADMIN, thread_id=None)
        await handle_thread_message(message, "q", service, client, _settings(), config)
        call = bot.send_message.call_args
        assert "message_thread_id" not in call.kwargs
        assert len(await service.history(ADMIN, tr_mod.MAIN_CHAT)) == 2

    async def test_deleted_topic_is_forgotten(self, service, config):
        await service.register_thread(ADMIN, TOPIC, ADMIN)
        await service.save_exchange(ADMIN, TOPIC, "q", [1], "a", [2])
        bot, client = _bot(), _client()
        bot.send_message.side_effect = TelegramBadRequest(method=MagicMock(),
                                                          message="Bad Request: message thread not found")
        await handle_thread_message(_message(bot, user_id=ADMIN), "q", service, client, _settings(), config)
        assert await service.get_thread(ADMIN, TOPIC) is None
        assert await service.history(ADMIN, TOPIC) == []

    async def test_markdown_error_falls_back_to_html(self):
        bot = _bot()
        calls = []

        async def send(chat_id, text, parse_mode=None, **kwargs):
            calls.append(parse_mode)
            if len(calls) == 1:
                raise TelegramBadRequest(method=MagicMock(), message="can't parse entities")
            return SimpleNamespace(message_id=7)

        bot.send_message.side_effect = send
        assert await send_answer(bot, USER, TOPIC, "*жирный", 3) == [7]
        assert [str(c) for c in calls] == ["Markdown", "HTML"]

    async def test_long_answer_is_split(self):
        bot = _bot()
        answer = "\n\n".join(["абзац " * 200] * 4)
        ids = await send_answer(bot, USER, TOPIC, answer, 3)
        assert len(ids) == len(bot.send_message.call_args_list) > 1
        first, second = bot.send_message.call_args_list[:2]
        assert "reply_parameters" in first.kwargs and "reply_parameters" not in second.kwargs


# ---------------------------------------------------------------------- #
# Settings and admin API                                                 #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestThreadSettings:
    def test_profile_keys_are_applied_by_the_client(self):
        assert {spec.key for spec in thread_specs()} <= set(OpenAIClient.GROUP_OVERRIDE_ATTRS)
        assert [s.id for s in thread_sections()] == [
            "models", "connection", "ask", "vision", "web", "persona",
        ]

    def test_thread_settings_are_global(self):
        threads = [spec for spec in SETTINGS if spec.section == "threads"]
        assert threads and not any(spec.per_group or spec.per_thread for spec in threads)
        assert SETTINGS_BY_KEY["threads_access"].getter(_targets()) == "allowlist"

    async def test_profile_scope(self):
        service = SettingsService(FakeConfigRepo(), _targets(), group_repository=FakeGroupRepo())
        await service.set("openai_model", "thread-model", chat_id=THREADS_SCOPE)
        assert service.group_overrides(THREADS_SCOPE) == {"openai_model": "thread-model"}
        assert service.describe("openai_model", THREADS_SCOPE)["scope"] == "threads"
        with pytest.raises(ValueError, match="профиле тредов"):
            await service.set("max_tokens", 100, chat_id=THREADS_SCOPE)
        with pytest.raises(ValueError):
            await service.set("classifier_model", "x", chat_id=THREADS_SCOPE)

    async def test_profile_is_loaded_and_foreign_keys_ignored(self):
        repo = FakeGroupRepo([(THREADS_SCOPE, "persona", "Тредовая персона"),
                              (THREADS_SCOPE, "max_tokens", "100")])
        service = SettingsService(FakeConfigRepo(), _targets(), group_repository=repo)
        await service.load_all()
        assert service.group_overrides(THREADS_SCOPE) == {"persona": "Тредовая персона"}

    def test_guest_profile_keys_are_applied_by_the_client(self):
        assert {spec.key for spec in guest_specs()} <= set(OpenAIClient.GROUP_OVERRIDE_ATTRS)
        assert [s.id for s in guest_sections()] == [
            "models", "connection", "ask", "vision", "web", "persona",
        ]
        guest = [spec for spec in SETTINGS if spec.section == "guest"]
        assert guest and not any(spec.per_group or spec.per_thread or spec.per_guest
                                 for spec in guest)

    async def test_guest_profile_scope(self):
        repo = FakeGroupRepo([(GUEST_SCOPE, "persona", "Гостевая персона"),
                              (GUEST_SCOPE, "max_tokens", "100")])
        service = SettingsService(FakeConfigRepo(), _targets(), group_repository=repo)
        await service.load_all()
        assert service.group_overrides(GUEST_SCOPE) == {"persona": "Гостевая персона"}
        await service.set("openai_base_url", "https://example.com/v1/", chat_id=GUEST_SCOPE)
        await service.set("openrouter_providers", "deepinfra, together", chat_id=GUEST_SCOPE)
        assert service.group_overrides(GUEST_SCOPE) == {
            "persona": "Гостевая персона",
            "openai_base_url": "https://example.com/v1",
            "openrouter_providers": ["deepinfra", "together"],
        }
        info = service.describe("openai_api_key", GUEST_SCOPE)
        assert info["scope"] == "guest" and info["value"] is None
        assert service.group_overrides(THREADS_SCOPE) == {}
        with pytest.raises(ValueError, match="Guest Mode"):
            await service.set("max_tokens", 100, chat_id=GUEST_SCOPE)
        with pytest.raises(ValueError, match="Guest Mode"):
            await service.set("guest_debounce_seconds", 5, chat_id=GUEST_SCOPE)


@pytest.mark.unit
class TestPanel:
    @pytest.fixture
    def panel(self, env, service):
        env.settings.group_repository = FakeGroupRepo()
        env.dp.workflow_data["thread_service"] = service
        return env

    async def test_threads_section_profile_and_back(self, panel):
        message = await open_panel(panel)
        message = await click_on(panel, message, "🧵 Треды")
        assert "Тем: 0" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert "🎛️ Профиль тредов" in texts and "👤 Пользователи тредов" in texts

        message = await click_on(panel, message, "🎛️ Профиль тредов")
        assert "Профиль тредов" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert any(t.startswith("💬") for t in texts) and not any(t.startswith("📝") for t in texts)

        message = await click_on(panel, message, "💬")
        assert "Профиль тредов" in message.text and "max_tokens" in message.text
        message = await click_on(panel, message, "⬅️ Профиль тредов")
        message = await click_on(panel, message, "⬅️ Треды")
        assert "Тем: 0" in message.text

    async def test_profile_setting_is_saved_for_threads(self, panel):
        message = await open_panel(panel)
        for text in ("🧵 Треды", "🎛️ Профиль тредов", "💬", "max_tokens"):
            message = await click_on(panel, message, text)
        assert "Профиль тредов" in message.text
        message = await click_on(panel, message, "2000")
        assert panel.settings.group_overrides(THREADS_SCOPE) == {"inline_max_tokens": 2000}
        assert panel.settings.get("inline_max_tokens") != 2000

    async def test_guest_profile_connection_and_back(self, panel):
        message = await open_panel(panel)
        message = await click_on(panel, message, "👤 Guest Mode")
        message = await click_on(panel, message, "🎛️ Профиль Guest Mode")
        assert "Профиль Guest Mode" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert any(t.startswith("🔌") for t in texts) and not any(t.startswith("📝") for t in texts)

        message = await click_on(panel, message, "🔌")
        assert "Профиль Guest Mode" in message.text and "Base URL" in message.text
        message = await click_on(panel, message, "Base URL")
        assert "<i>Профиль Guest Mode</i>" in message.text
        # Option labels are shortened to 24 characters
        message = await click_on(panel, message, "https://api.openai")
        assert panel.settings.group_overrides(GUEST_SCOPE) == {
            "openai_base_url": "https://api.openai.com/v1",
        }
        assert panel.settings.group_overrides(THREADS_SCOPE) == {}
        assert panel.settings.get("openai_base_url") != "https://api.openai.com/v1"

        message = await click_on(panel, message, "⬅️ Назад")
        message = await click_on(panel, message, "⬅️ Профиль Guest Mode")
        assert "Своё в Guest Mode" in message.text
        message = await click_on(panel, message, "⬅️ Guest Mode")
        texts = [b.text for b in all_buttons(message)]
        assert "🎛️ Профиль Guest Mode" in texts

    async def test_users_open_by_id_and_set_status(self, panel, service):
        message = await open_panel(panel)
        message = await click_on(panel, message, "🧵 Треды")
        message = await click_on(panel, message, "👤 Пользователи тредов")
        assert "Пока никто не писал боту" in message.text
        panel.mm.reset_history()
        await panel.client.send("777")
        message = panel.mm.last_message()
        # The id opens the card; nothing is changed yet
        assert "777" in message.text and "нет доступа" in message.text
        assert await service.get_user(777) is None
        texts = [b.text for b in all_buttons(message)]
        assert "⚪ По умолчанию" in texts and "➖ Убрать из списка" not in texts
        message = await click_on(panel, message, "✅ Разрешён")
        assert await service.check_access(777) == ACCESS_OK
        message = await click_on(panel, message, "⛔ Заблокирован")
        assert "заблокирован" in message.text
        assert await service.check_access(777) == ACCESS_BLOCKED
        message = await click_on(panel, message, "⚪ По умолчанию")
        assert "Статус сброшен" in message.text
        assert await service.get_user(777) is None

    async def test_users_filter_and_search(self, panel, service, config, db):
        config.threads_access = "all"
        private = PrivateUserRepository(db)
        await private.touch(USER, "Анна", "anna_p")
        await private.touch(USER + 1, "Борис", None)
        await service.set_user_status(USER + 2, PENDING, "Вера")  # left from the "by list" mode
        message = await open_panel(panel)
        message = await click_on(panel, message, "🧵 Треды")
        message = await click_on(panel, message, "👤 Пользователи тредов")
        # Requests waiting for a decision are shown first
        texts = [b.text for b in all_buttons(message)]
        assert "⏳ 1" in texts and any("Вера" in t for t in texts)
        assert not any("Анна" in t for t in texts)
        message = await click_on(panel, message, "Все · 3")
        texts = [b.text for b in all_buttons(message)]
        assert any("Анна" in t for t in texts) and any("Борис" in t for t in texts)

        panel.mm.reset_history()
        await panel.client.send("анн")
        message = panel.mm.last_message()
        assert "найдено 1" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert any("Анна" in t for t in texts) and not any("Борис" in t for t in texts)
        message = await click_regex(panel, message, ".*Анна.*")
        assert "@anna_p" in message.text and "есть доступ" in message.text

        message = await click_regex(panel, message, ".*К списку")
        message = await click_regex(panel, message, ".*Сбросить поиск")
        assert any("Борис" in b.text for b in all_buttons(message))

        panel.mm.reset_history()
        await panel.client.send("@nobody")
        assert "Пользователь не найден" in panel.mm.last_message().text


async def click_regex(env, message, pattern: str):
    """Click the button whose whole text matches the regex (names with emoji around)."""
    env.mm.reset_history()
    await env.client.click(message, InlineButtonTextLocator(pattern))
    return env.mm.last_message()


@pytest.fixture
async def threads_api(service, config):
    targets = _targets()
    targets.config.admin_id = ADMIN
    settings = SettingsService(FakeConfigRepo(), targets, group_repository=FakeGroupRepo())
    bot = _bot()
    app = server.create_webapp({
        "bot": bot, "bot_token": BOT_TOKEN, "config": targets.config,
        "settings_service": settings, "admin_service": AsyncMock(),
        "message_service": AsyncMock(), "analysis_service": AsyncMock(),
        "people_service": MagicMock(), "thread_service": service,
    })
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        yield SimpleNamespace(client=client, settings=settings, bot=bot)
    finally:
        await client.close()


@pytest.mark.unit
class TestThreadsApi:
    async def test_profile_uses_group_settings_api(self, threads_api):
        client = threads_api.client
        response = await client.get("/api/groups/0/settings", headers=auth())
        data = await response.json()
        assert response.status == 200
        assert data["scope"] == "threads" and data["title"] == "Профиль тредов"
        assert [s["id"] for s in data["sections"]] == [
            "models", "connection", "ask", "vision", "web", "persona",
        ]
        response = await client.post("/api/groups/0/settings/inline_max_tokens", json={"value": 3000},
                                     headers=auth())
        assert response.status == 200 and (await response.json())["scope"] == "threads"
        assert threads_api.settings.group_overrides(THREADS_SCOPE) == {"inline_max_tokens": 3000}
        response = await client.post("/api/groups/0/settings/max_tokens", json={"value": 3000},
                                     headers=auth())
        assert response.status == 404

    async def test_guest_profile_uses_group_settings_api(self, threads_api):
        client = threads_api.client
        url = f"/api/groups/{GUEST_SCOPE}/settings"
        data = await (await client.get(url, headers=auth())).json()
        assert data["scope"] == "guest" and data["title"] == "Профиль Guest Mode"
        assert [s["id"] for s in data["sections"]] == [
            "models", "connection", "ask", "vision", "web", "persona",
        ]
        response = await client.post(url + "/openai_api_key", json={"value": "sk-guest-key-123456"},
                                     headers=auth())
        info = await response.json()
        assert response.status == 200 and info["scope"] == "guest" and info["value"] is None
        assert threads_api.settings.group_overrides(GUEST_SCOPE) == {
            "openai_api_key": "sk-guest-key-123456",
        }
        assert threads_api.settings.group_overrides(THREADS_SCOPE) == {}
        response = await client.post(url + "/guest_debounce_seconds", json={"value": 10},
                                     headers=auth())
        assert response.status == 404
        response = await client.post(f"/api/groups/{GUEST_SCOPE}/settings_reset",
                                     json={"confirm": True}, headers=auth())
        assert response.status == 200 and threads_api.settings.group_overrides(GUEST_SCOPE) == {}

    async def test_users_flow(self, threads_api, service):
        client = threads_api.client
        await service.request_access(USER, "Иван")
        data = await (await client.get("/api/threads", headers=auth())).json()
        assert data["stats"]["pending"] == 1 and data["users"][0]["status"] == PENDING

        response = await client.post(f"/api/threads/users/{USER}/status", json={"status": ALLOWED},
                                     headers=auth())
        assert (await response.json())["status"] == ALLOWED
        # The user waited for a decision: they are told
        assert threads_api.bot.send_message.call_args.args[:2] == (USER, tr_mod.TEXT_GRANTED)

        response = await client.post(f"/api/threads/users/{USER}/status", json={"status": "admin"},
                                     headers=auth())
        assert response.status == 400

        await service.register_thread(USER, TOPIC, USER)
        response = await client.post(f"/api/threads/users/{USER}/forget", json={}, headers=auth())
        assert response.status == 400
        response = await client.post(f"/api/threads/users/{USER}/forget", json={"confirm": True},
                                     headers=auth())
        assert (await response.json())["removed"] == 1

        response = await client.post(f"/api/threads/users/{USER}/status", json={"status": "default"},
                                     headers=auth())
        card = await response.json()
        assert card["status"] is None and card["access"] == ACCESS_DENIED
        assert card["access_label"] == "🚫 нет доступа" and "По списку" in card["default_hint"]

    async def test_resolve_by_id_and_username(self, threads_api, service, db):
        client = threads_api.client
        await PrivateUserRepository(db).touch(USER, "Анна", "anna_p")
        response = await client.get("/api/threads/resolve?ref=abc", headers=auth())
        assert response.status == 404
        card = await (await client.get("/api/threads/resolve?ref=%40Anna_P", headers=auth())).json()
        assert card["user_id"] == USER and card["username"] == "anna_p"
        # An id opens the card of someone who never wrote; nothing is changed
        card = await (await client.get("/api/threads/resolve?ref=777", headers=auth())).json()
        assert card["user_id"] == 777 and card["status"] is None
        assert await service.get_user(777) is None

    async def test_list_filters_and_pages(self, threads_api, service, db, config):
        client = threads_api.client
        config.threads_access = "all"
        private = PrivateUserRepository(db)
        for i in range(5):
            await private.touch(USER + i, f"Пользователь {i}", None)
        await service.set_user_status(USER, BLOCKED)

        data = await (await client.get("/api/threads?limit=2", headers=auth())).json()
        assert data["mode"] == "all" and data["total"] == 5 and data["next_offset"] == 2
        assert len(data["users"]) == 2 and data["counts"]["blocked"] == 1
        assert data["users"][0]["access_label"]
        data = await (await client.get("/api/threads?limit=2&offset=4", headers=auth())).json()
        assert len(data["users"]) == 1 and data["next_offset"] is None

        data = await (await client.get("/api/threads?status=blocked", headers=auth())).json()
        assert [u["user_id"] for u in data["users"]] == [USER]
        assert data["users"][0]["access_label"] == "⛔ заблокирован"
        data = await (await client.get("/api/threads", params={"q": "пОльзователь 3"}, headers=auth())).json()
        assert [u["user_id"] for u in data["users"]] == [USER + 3]
        data = await (await client.get("/api/threads", headers=auth())).json()
        assert {u["access_label"] for u in data["users"]} >= {"✅ есть доступ (режим «Все»)"}

        response = await client.get("/api/threads?status=admin", headers=auth())
        assert response.status == 400
        response = await client.get("/api/threads?limit=x", headers=auth())
        assert response.status == 400

    async def test_admin_only(self, threads_api):
        response = await threads_api.client.get("/api/threads", headers=auth(user_id=USER))
        assert response.status == 403


@pytest.mark.unit
class TestTopicsMode:
    async def test_sidebar_is_left_as_set_in_botfather(self):
        bot = MagicMock()
        bot.get_me = AsyncMock(return_value=SimpleNamespace(
            has_topics_enabled=True, allows_users_to_create_topics=True, has_topic_sidebar=False,
        ))
        bot.set_my_settings = AsyncMock()
        await tr_mod.ensure_topics_mode(bot)
        bot.set_my_settings.assert_not_awaited()

    async def test_topics_are_turned_on_without_touching_sidebar(self):
        bot = MagicMock()
        bot.get_me = AsyncMock(return_value=SimpleNamespace(
            has_topics_enabled=False, allows_users_to_create_topics=True, has_topic_sidebar=False,
        ))
        bot.set_my_settings = AsyncMock()
        await tr_mod.ensure_topics_mode(bot)
        bot.set_my_settings.assert_awaited_once_with(has_topics_enabled=True, allows_users_to_create_topics=True)
