"""Memory of threads and group chats: summaries of the older part of a dialog."""
import asyncio
import os
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.routers.thread_router import handle_thread_message
from config.settings import Config
from database.connection import DatabaseConnection
from database.models import MessageModel, SummaryModel
from database.repository import MessageRepository
from database.summary_repository import ChatSummaryRepository
from database.thread_repository import ThreadRepository, ThreadUserRepository
from openai_client.client import OpenAIClient
from services.analysis_service import AnalysisService
from services.chat_summary_service import ChatSummaryService
from services.settings_service import SETTINGS_BY_KEY, SettingsService, coerce, display_value
from services.thread_service import ThreadService
from tests.unit.test_empty_answer_retry import _response
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from tests.unit.test_threads import ADMIN, TOPIC, USER, _bot, _client, _config, _message, _settings

GROUP = -100777


@pytest.fixture
async def db(tmp_path):
    connection = DatabaseConnection(str(tmp_path / "bot.db"))
    await connection.init_db()
    try:
        yield connection
    finally:
        await connection.close()


def _summarizer(text="резюме", tokens=30):
    calls = []

    async def summarize(previous, dialog_text, skipped):
        calls.append((previous, dialog_text, skipped))
        return text, tokens
    summarize.calls = calls
    return summarize


async def _fill(service, count, chat_id=USER, thread_id=TOPIC, start=1):
    """``count`` exchanges (2 messages each) in a thread."""
    await service.register_thread(chat_id, thread_id, chat_id)
    for i in range(start, start + count):
        await service.save_exchange(chat_id, thread_id, f"q{i}", [i * 10], f"a{i}", [i * 10 + 1])


# ---------------------------------------------------------------------- #
# Threads                                                                #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestThreadMemory:
    @pytest.fixture
    def config(self):
        return _config(threads_history_messages=4, threads_summary_enabled=True,
                       threads_summary_batch=4, threads_summary_max_messages=100)

    @pytest.fixture
    def service(self, db, config):
        return ThreadService(ThreadRepository(db), ThreadUserRepository(db), config)

    async def test_off_by_default_keeps_last_n(self, db):
        service = ThreadService(ThreadRepository(db), ThreadUserRepository(db),
                                _config(threads_history_messages=4))
        await _fill(service, 10)
        assert [m.content for m in await service.history(USER, TOPIC)] == ["q9", "a9", "q10", "a10"]
        summarize = _summarizer()
        assert await service.compact(USER, TOPIC, summarize) == 0
        assert summarize.calls == [] and await service.summary(USER, TOPIC) is None
        assert service.schedule_compaction(USER, TOPIC, USER, summarize) is None

    async def test_window_grows_until_compaction(self, service):
        await _fill(service, 3)  # 6 messages: below history (4) + batch (4)
        assert await service.compact(USER, TOPIC, _summarizer()) == 0
        assert len(await service.history(USER, TOPIC)) == 6

        await _fill(service, 1, start=4)  # 8 messages: compaction
        summarize = _summarizer("Факты: собеседник спрашивал q1-q2")
        assert await service.compact(USER, TOPIC, summarize) == 30
        previous, text, skipped = summarize.calls[0]
        assert previous is None and not skipped
        assert text == "Собеседник: q1\n\nТы: a1\n\nСобеседник: q2\n\nТы: a2"
        assert await service.summary(USER, TOPIC) == "Факты: собеседник спрашивал q1-q2"
        assert [m.content for m in await service.history(USER, TOPIC)] == ["q3", "a3", "q4", "a4"]

        # The window grows again; the previous summary is passed to the next one
        await _fill(service, 2, start=5)
        assert len(await service.history(USER, TOPIC)) == 8
        summarize = _summarizer("новое")
        await service.compact(USER, TOPIC, summarize)
        assert summarize.calls[0][0] == "Факты: собеседник спрашивал q1-q2"
        assert [m.content for m in await service.history(USER, TOPIC)] == ["q5", "a5", "q6", "a6"]

    async def test_window_starts_with_a_question(self, service, config):
        config.threads_history_messages = 3
        await _fill(service, 4)  # 8 messages >= 3 + 4
        summarize = _summarizer()
        await service.compact(USER, TOPIC, summarize)
        # Keeping 3 would start with "a3": the answer goes into the summary too
        assert summarize.calls[0][1].endswith("Ты: a3")
        assert [m.content for m in await service.history(USER, TOPIC)] == ["q4", "a4"]

    async def test_long_history_skips_the_oldest(self, service, config):
        config.threads_summary_max_messages = 10
        await _fill(service, 20)  # 40 messages, keep 4, fold at most 10
        summarize = _summarizer()
        await service.compact(USER, TOPIC, summarize)
        previous, text, skipped = summarize.calls[0]
        assert skipped and text.startswith("Собеседник: q14") and text.endswith("Ты: a18")
        assert [m.content for m in await service.history(USER, TOPIC)] == ["q19", "a19", "q20", "a20"]

    async def test_failed_summary_keeps_the_window(self, service):
        await _fill(service, 4)
        assert await service.compact(USER, TOPIC, _summarizer(text=None, tokens=7)) == 7
        assert await service.summary(USER, TOPIC) is None
        assert len(await service.history(USER, TOPIC)) == 8

    async def test_quote_context_uses_the_window_after_summary(self, service, config):
        config.threads_quote_context = 1
        await _fill(service, 4)
        await service.compact(USER, TOPIC, _summarizer())
        # q1 is folded into the summary but still stored: quotes of it work
        context = await service.quote_context(USER, TOPIC, 10)
        assert "Собеседник (← на это сообщение отвечает собеседник): q1" in context
        assert await service.quote_context(USER, TOPIC, 40) is None  # q4 is in the window

    async def test_clear_and_forget_drop_the_summary(self, service, db):
        await _fill(service, 4)
        await service.compact(USER, TOPIC, _summarizer())
        await service.clear_thread(USER, TOPIC)
        assert await service.summary(USER, TOPIC) is None

        await _fill(service, 4)
        await service.compact(USER, TOPIC, _summarizer())
        await service.forget_thread(USER, TOPIC)
        repo = ThreadRepository(db)
        assert await repo.get_summary(USER, TOPIC) is None
        # A late compaction of a forgotten thread is not stored
        assert await repo.save_summary(USER, TOPIC, "поздно", 5) is False
        assert await repo.get_summary(USER, TOPIC) is None

    async def test_inactive_threads_lose_their_summary(self, service, db, config):
        await _fill(service, 4)
        await service.compact(USER, TOPIC, _summarizer())
        removed = await ThreadRepository(db).delete_inactive(datetime.now() + timedelta(days=1))
        assert removed == 1 and await ThreadRepository(db).get_summary(USER, TOPIC) is None

    async def test_background_compaction_counts_tokens_not_requests(self, service):
        await _fill(service, 4)
        task = service.schedule_compaction(USER, TOPIC, USER, _summarizer(tokens=55))
        await task
        card = await service.user_card(USER)
        assert card["tokens_today"] == 55 and card["requests_today"] == 0
        assert await service.summary(USER, TOPIC) == "резюме"

    async def test_router_sends_summary_and_schedules_compaction(self, service, config):
        await _fill(service, 4)
        await service.compact(USER, TOPIC, _summarizer("что было раньше"))
        await service.set_user_status(USER, "allowed")
        bot, client = _bot(), _client()
        client.summarize_thread = AsyncMock(return_value=("новое резюме", 40))
        config.threads_summary_model = "cheap/model"
        message = _message(bot, "и что дальше?")
        await handle_thread_message(message, "и что дальше?", service, client, _settings(), config)

        kwargs = client.answer_in_thread.call_args.kwargs
        assert kwargs["summary"] == "что было раньше"
        dialog = client.answer_in_thread.call_args.args[0]
        assert [t["content"] for t in dialog] == ["q3", "a3", "q4", "a4", "и что дальше?"]
        # 6 messages after the summary: below 4 + 4, nothing to compact yet
        await asyncio.gather(*service._tasks)
        client.summarize_thread.assert_not_called()

        await handle_thread_message(_message(bot, "ещё"), "ещё", service, client, _settings(), config)
        await asyncio.gather(*service._tasks)
        call = client.summarize_thread.await_args
        assert call.args[0] == "что было раньше"
        assert call.kwargs["model"] == "cheap/model" and call.kwargs["reasoning_effort"] == "none"
        assert call.kwargs["max_tokens"] == 1500
        assert await service.summary(USER, TOPIC) == "новое резюме"


# ---------------------------------------------------------------------- #
# Group chats                                                            #
# ---------------------------------------------------------------------- #

BASE = datetime(2024, 1, 1, 10, 0, 0)


async def _messages(db, count, chat_id=GROUP, start=0):
    repo = MessageRepository(db)
    for i in range(start, start + count):
        await repo.create(MessageModel(
            message_id=i, chat_id=chat_id, user_id=1, username="@ivan",
            text=f"m{i}", timestamp=BASE + timedelta(minutes=i),
        ))
    return repo


def _chat_service(db, **config):
    values = dict(chat_summary_enabled=True, chat_summary_batch=5, chat_summary_max_messages=100)
    values.update(config)
    client = MagicMock()
    client.summarize_chat = AsyncMock(return_value=("резюме чата", 100))
    return ChatSummaryService(ChatSummaryRepository(db), client, SimpleNamespace(**values))


@pytest.mark.unit
class TestChatMemory:
    async def test_off_by_default(self, db):
        await _messages(db, 30)
        service = _chat_service(db, chat_summary_enabled=False)
        assert await service.get_summary(GROUP, 10) is None
        service.openai_client.summarize_chat.assert_not_called()
        # The class default is off as well
        assert not ChatSummaryService(None, None, SimpleNamespace()).enabled()

    async def test_window_grows_until_update(self, db):
        await _messages(db, 14)
        service = _chat_service(db)
        # N 10 + batch 5 + slack 5 (messages written during a background update)
        assert service.max_window(10) == 20
        # 14 messages < window 10 + batch 5: nothing to fold, the answer sees all of them
        assert await service.get_summary(GROUP, 10) is None
        await _messages(db, 1, start=14)
        # 15 messages: the update starts in the background, the answer does not wait
        assert await service.get_summary(GROUP, 10) is None
        await service.wait_background()
        memory = await service.get_summary(GROUP, 10)
        assert memory.summary == "резюме чата"
        previous, messages, skipped = service.openai_client.summarize_chat.await_args.args
        assert previous is None and not skipped
        # Everything except the last 10 is folded: no gap before the window
        assert [m.text for m in messages] == ["m0", "m1", "m2", "m3", "m4"]
        assert memory.until_id == messages[-1].id
        kwargs = service.openai_client.summarize_chat.await_args.kwargs
        assert kwargs["model"] is None and kwargs["reasoning_effort"] == "none"

        # 13 messages after the summary: no call, the stored summary is returned
        await _messages(db, 3, start=15)
        assert (await service.get_summary(GROUP, 10)).summary == "резюме чата"
        await service.wait_background()
        assert service.openai_client.summarize_chat.await_count == 1

        await _messages(db, 2, start=18)  # 15 after the summary
        service.openai_client.summarize_chat.return_value = ("второе", 50)
        assert (await service.get_summary(GROUP, 10)).summary == "резюме чата"
        await service.wait_background()
        assert (await service.get_summary(GROUP, 10)).summary == "второе"
        previous, messages, _ = service.openai_client.summarize_chat.await_args.args
        assert previous == "резюме чата" and [m.text for m in messages] == [f"m{i}" for i in range(5, 10)]

    async def test_waits_only_when_the_answer_would_miss_messages(self, db):
        await _messages(db, 21)  # more than N + batch + slack = 20
        service = _chat_service(db)
        assert (await service.get_summary(GROUP, 10)).summary == "резюме чата"
        assert service.openai_client.summarize_chat.await_count == 1

    async def test_one_background_update_per_chat(self, db):
        await _messages(db, 16)
        service = _chat_service(db)
        gate = asyncio.Event()

        async def slow(*args, **kwargs):
            await gate.wait()
            return "резюме чата", 1
        service.openai_client.summarize_chat.side_effect = slow
        await service.get_summary(GROUP, 10)
        await service.get_summary(GROUP, 10)
        gate.set()
        await service.wait_background()
        assert service.openai_client.summarize_chat.await_count == 1

    async def test_participants_are_passed(self, db):
        await _messages(db, 25)
        people = AsyncMock(return_value={"aliases": {"@ivan": ["Ваня"]}})
        service = _chat_service(db)
        service.people_loader = people
        await service.get_summary(GROUP, 10)
        assert service.openai_client.summarize_chat.await_args.kwargs["aliases"] == {"@ivan": ["Ваня"]}
        assert people.await_args.args[1] == GROUP

    async def test_rebuild_folds_everything_in_parts(self, db):
        await _messages(db, 35)
        service = _chat_service(db, chat_summary_enabled=False, chat_summary_max_messages=10)
        await ChatSummaryRepository(db).save(GROUP, "старое", 3)
        replies = iter(["r1", "r2", "r3"])
        service.openai_client.summarize_chat.side_effect = lambda *a, **k: (next(replies), 1)
        memory = await service.rebuild(GROUP, 10)
        calls = service.openai_client.summarize_chat.await_args_list
        # 25 messages to fold (all but the last 10) in parts of 10, from scratch
        assert [len(c.args[1]) for c in calls] == [10, 10, 5]
        assert [c.args[0] for c in calls] == [None, "r1", "r2"]
        assert calls[0].args[1][0].text == "m0" and calls[-1].args[1][-1].text == "m24"
        assert memory.summary == "r3"
        stored = await ChatSummaryRepository(db).get(GROUP)
        assert stored.summary == "r3" and stored.until_id == memory.until_id

    async def test_rebuild_failure_keeps_the_old_summary(self, db):
        await _messages(db, 35)
        service = _chat_service(db, chat_summary_max_messages=10)
        await ChatSummaryRepository(db).save(GROUP, "старое", 3)
        service.openai_client.summarize_chat.side_effect = [("r1", 1), (None, 0)]
        assert await service.rebuild(GROUP, 10) is None
        assert (await ChatSummaryRepository(db).get(GROUP)).summary == "старое"
        # Dry run returns the summary without saving
        service.openai_client.summarize_chat.side_effect = None
        assert (await service.rebuild(GROUP, 10, save=False)).summary == "резюме чата"
        assert (await ChatSummaryRepository(db).get(GROUP)).summary == "старое"

    async def test_cap_skips_the_oldest(self, db):
        await _messages(db, 60)
        service = _chat_service(db, chat_summary_max_messages=20)
        await service.get_summary(GROUP, 10)
        _, messages, skipped = service.openai_client.summarize_chat.await_args.args
        assert skipped and messages[0].text == "m30" and messages[-1].text == "m49"

    async def test_group_overrides(self, db):
        await _messages(db, 30)
        service = _chat_service(db, chat_summary_enabled=False)
        overrides = {"chat_summary_enabled": True, "chat_summary_model": "cheap/model",
                     "chat_summary_reasoning": "default", "chat_summary_batch": 7,
                     "openai_model": "group-model"}
        assert service.max_window(10, overrides) == 22
        assert (await service.get_summary(GROUP, 10, overrides)).summary == "резюме чата"
        kwargs = service.openai_client.summarize_chat.await_args.kwargs
        assert kwargs["model"] == "cheap/model" and kwargs["reasoning_effort"] == "default"
        assert kwargs["overrides"] == overrides

    async def test_failure_keeps_the_old_summary(self, db):
        await _messages(db, 25)
        service = _chat_service(db)
        await service.get_summary(GROUP, 10)  # 25 > 20: updated before the answer
        await _messages(db, 15, start=25)  # 25 after the summary
        service.openai_client.summarize_chat.return_value = (None, 0)
        assert (await service.get_summary(GROUP, 10)).summary == "резюме чата"
        service.openai_client.summarize_chat.side_effect = RuntimeError("boom")
        assert await service.get_summary(GROUP, 10) is None

    async def test_summary_follows_the_messages(self, db):
        repo = await _messages(db, 20)
        summaries = ChatSummaryRepository(db)
        await summaries.save(GROUP, "s", 5)
        await repo.move_to_chat(GROUP, GROUP - 1)
        assert await summaries.get(GROUP) is None and (await summaries.get(GROUP - 1)).summary == "s"
        await repo.delete_by_chat_id(GROUP - 1)
        assert await summaries.get(GROUP - 1) is None
        await summaries.save(GROUP, "s", 5)
        await repo.clear_all()
        assert await summaries.get(GROUP) is None
        await summaries.save(GROUP, "s", 5)
        await repo.delete_older_than(datetime.now() - timedelta(hours=1))
        assert await summaries.get(GROUP) is not None  # refreshed recently
        await repo.delete_older_than(datetime.now() + timedelta(hours=1))
        assert await summaries.get(GROUP) is None


def _analysis_service(summary_service=None):
    openai_client = MagicMock()
    openai_client.bot_user_id = None
    openai_client.get_inline_context_messages.return_value = 10
    openai_client.answer_question = AsyncMock(return_value="ответ")
    repo = MagicMock()
    repo.get_context_messages = AsyncMock(return_value=[])
    repo.get_authors = AsyncMock(return_value={})
    service = AnalysisService(
        message_repository=repo, openai_client=openai_client, cache_manager=MagicMock(),
        debounce_manager=MagicMock(), debounce_interval_seconds=300, cache_ttl_minutes=60,
        analysis_period_hours=24,
    )
    service.chat_summary_service = summary_service
    return service


def _chat(count, start_id=1):
    return [
        MessageModel(id=start_id + i, message_id=i, chat_id=GROUP, user_id=1, username="@ivan",
                     text=f"m{i}", timestamp=BASE + timedelta(minutes=i))
        for i in range(count)
    ]


def _prompt(client):
    return client.client.chat.completions.create.await_args.kwargs["messages"][1]["content"]


@pytest.mark.unit
class TestAnswersWithChatMemory:
    async def test_loader_and_window_only_when_enabled(self, db):
        service = _analysis_service(_chat_service(db, chat_summary_enabled=False))
        await service.answer_question_with_debounce("q", GROUP, 7, bypass_debounce=True)
        assert "summary_loader" not in service.openai_client.answer_question.await_args.kwargs
        assert service.message_repository.get_context_messages.await_args.kwargs["count"] == 10

        await _messages(db, 20)
        summaries = _chat_service(db)
        service = _analysis_service(summaries)
        await service.answer_question_with_debounce("q", GROUP, 7, bypass_debounce=True)
        # Without a quote the window may grow up to N + batch + slack
        assert service.message_repository.get_context_messages.await_args.kwargs["count"] == 20
        loader = service.openai_client.answer_question.await_args.kwargs["summary_loader"]
        summaries.openai_client.summarize_chat.assert_not_called()  # lazy
        assert await loader() is None  # the update runs in the background
        await summaries.wait_background()
        assert (await loader()).summary == "резюме чата"

        # With a quote: N around it, as without the memory
        await service.answer_question_with_debounce(
            "q", GROUP, 7, reply_timestamp=BASE, bypass_debounce=True
        )
        assert service.message_repository.get_context_messages.await_args.kwargs["count"] == 10

    def _client(self, *answers):
        client = OpenAIClient(api_key="k", model="main", inline_context_messages=10)
        client.client = MagicMock()
        client.client.chat.completions.create = AsyncMock(
            side_effect=[_response(a) for a in answers]
        )
        return client

    async def test_context_is_everything_after_the_summary(self):
        client = self._client("CHAT", "ответ")
        memory = SummaryModel(summary="Иван переезжает в марте", until_id=12)
        await client.answer_question("когда?", _chat(30), summary_loader=AsyncMock(return_value=memory))
        prompt = _prompt(client)
        assert prompt.index("Иван переезжает в марте") < prompt.index("КОНТЕКСТ ЧАТА")
        # ids 13..30 are after the summary: m12..m29, more than N = 10
        assert ": m12\n" in prompt and ": m11\n" not in prompt and ": m29" in prompt

    async def test_without_summary_the_whole_fetched_window_is_used(self):
        client = self._client("CHAT", "ответ")
        await client.answer_question("что тут?", _chat(15), summary_loader=AsyncMock(return_value=None))
        prompt = _prompt(client)
        assert ": m0\n" in prompt and ": m14" in prompt and "КРАТКОЕ СОДЕРЖАНИЕ" not in prompt

    async def test_at_least_n_messages(self):
        client = self._client("CHAT", "ответ")
        memory = SummaryModel(summary="s", until_id=28)
        await client.answer_question("что тут?", _chat(30), summary_loader=AsyncMock(return_value=memory))
        prompt = _prompt(client)
        assert ": m20\n" in prompt and ": m19\n" not in prompt

    async def test_quote_keeps_n_around_it(self):
        client = self._client("ответ")
        memory = SummaryModel(summary="s", until_id=0)
        await client.answer_question("а это?", _chat(30), reply_context="@ivan: m5",
                                     reply_timestamp=BASE + timedelta(minutes=5),
                                     summary_loader=AsyncMock(return_value=memory))
        prompt = _prompt(client)
        assert ": m0\n" in prompt and ": m15" in prompt and ": m16" not in prompt

    async def test_general_question_does_not_load_the_summary(self):
        client = self._client("GENERAL", "ответ")
        loader = AsyncMock(return_value=None)
        await client.answer_question("сколько будет 2+2?", [], summary_loader=loader)
        loader.assert_not_called()


@pytest.mark.unit
class TestSummaryRequest:
    def _client(self, *responses, **kwargs):
        client = OpenAIClient(api_key="k", model="main", **kwargs)
        client.client = MagicMock()
        client.client.chat.completions.create = AsyncMock(side_effect=list(responses))
        return client

    async def test_defaults_use_main_model_and_providers(self):
        client = self._client(_response(" резюме "), providers=["deepinfra"])
        text, tokens = await client.summarize_thread(None, "Собеседник: привет", max_tokens=600)
        assert (text, tokens) == ("резюме", 1)
        kwargs = client.client.chat.completions.create.await_args.kwargs
        assert kwargs["model"] == "main" and kwargs["max_tokens"] == 1200
        assert kwargs["extra_body"] == {"reasoning": {"effort": "none"},
                                        "provider": {"only": ["deepinfra"]}}
        assert "200 слов" in kwargs["messages"][0]["content"]
        assert "ПРЕЖНЕЕ РЕЗЮМЕ: нет" in kwargs["messages"][1]["content"]

    async def test_own_model_without_providers_and_reasoning(self):
        client = self._client(_response("резюме"), providers=["deepinfra"])
        message = MessageModel(message_id=1, chat_id=GROUP, user_id=1, username="@ivan",
                               text="привет", timestamp=BASE)
        await client.summarize_chat("старое", [message], True, model="cheap/model",
                                    reasoning_effort="default")
        kwargs = client.client.chat.completions.create.await_args.kwargs
        assert kwargs["model"] == "cheap/model" and "extra_body" not in kwargs
        user = kwargs["messages"][1]["content"]
        assert "ПРЕЖНЕЕ РЕЗЮМЕ:\nстарое" in user and "пропущена" in user and "@ivan: привет" in user

    async def test_group_model_is_used_by_default(self):
        client = self._client(_response("резюме"))
        await client.summarize_chat(None, [], overrides={"openai_model": "group-model"})
        assert client.client.chat.completions.create.await_args.kwargs["model"] == "group-model"

    async def test_errors_do_not_raise(self):
        client = self._client(RuntimeError("down"))
        assert await client.summarize_thread(None, "x") == (None, 0)

    async def test_cut_summary_is_retried_shorter(self):
        long_cut = "обрезано " * 100
        client = self._client(_response(long_cut, "length"), _response("короткое"))
        text, tokens = await client.summarize_chat(None, [], max_tokens=600)
        assert text == "короткое" and tokens == 2
        retry = client.client.chat.completions.create.await_args.kwargs["messages"]
        assert "120 слов" in retry[0]["content"] and "не поместилась" in retry[1]["content"]

    async def test_cut_twice_keeps_the_old_summary(self):
        cut = "обрезано " * 100
        client = self._client(_response(cut, "length"), _response(cut, "length"))
        assert (await client.summarize_thread("старое", "x", max_tokens=600))[0] is None

    async def test_oversized_summary_is_compressed(self):
        client = self._client(_response("слово " * 400), _response("сжатое резюме"))
        text, _ = await client.summarize_chat(None, [], max_tokens=600)  # target 200 words
        assert text == "сжатое резюме"
        system = client.client.chat.completions.create.await_args.kwargs["messages"][0]["content"]
        assert "короче" in system and "в нём 400 слов" in system and "не больше 200" in system

    async def test_bot_answers_are_cut_and_names_are_given(self):
        client = self._client(_response("резюме"))
        client.bot_user_id = 99
        messages = [
            MessageModel(message_id=1, chat_id=GROUP, user_id=1, username="@ivan",
                         text="Наташ, скинь кота", timestamp=BASE),
            MessageModel(message_id=2, chat_id=GROUP, user_id=99, username="@bot",
                         text="шутка " * 200, timestamp=BASE + timedelta(minutes=1)),
        ]
        await client.summarize_chat(None, messages, aliases={"@ivan": ["Ваня"]},
                                    genders={"@ivan": "m"})
        user = client.client.chat.completions.create.await_args.kwargs["messages"][1]["content"]
        assert "@ivan: Ваня" in user and "ПОЛ УЧАСТНИКОВ" in user
        bot_line = next(line for line in user.splitlines() if "ТЫ (бот)" in line)
        assert bot_line.endswith("…") and len(bot_line) < 300
        assert messages[1].text == "шутка " * 200  # the original is not changed

    async def test_thread_answer_gets_summary_in_system_prompt(self):
        client = self._client(_response("ответ"))
        await client.answer_in_thread([{"role": "user", "content": "привет"}], summary="ФАКТЫ: кот")
        system = client.client.chat.completions.create.await_args.kwargs["messages"][0]["content"]
        assert system.endswith("ФАКТЫ: кот")


# ---------------------------------------------------------------------- #
# Settings and config                                                    #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestSummarySettings:
    def test_model_can_be_empty(self):
        spec = SETTINGS_BY_KEY["threads_summary_model"]
        assert coerce(spec, "-") == "" and coerce(spec, "default") == ""
        assert coerce(spec, "cheap/model") == "cheap/model"
        assert display_value(spec, "") == "как в тредах"
        assert display_value(SETTINGS_BY_KEY["chat_summary_model"], "", "en") == "as the main one"
        with pytest.raises(ValueError):
            coerce(SETTINGS_BY_KEY["openai_model"], "")

    async def test_empty_model_is_saved_and_loaded(self):
        repo = FakeConfigRepo()
        targets = _targets()
        targets.config.threads_summary_model = "x/y"
        service = SettingsService(repo, targets)
        await service.set("threads_summary_model", "-")
        assert targets.config.threads_summary_model == ""
        targets.config.threads_summary_model = "x/y"
        await SettingsService(repo, targets).load_all()
        assert targets.config.threads_summary_model == ""

    async def test_auto_follows_related_settings(self):
        service = SettingsService(FakeConfigRepo(), _targets())
        # Defaults: auto; history 20 -> step 10, max(100, 5 * 10) = 100
        assert service.get("threads_summary_batch") == 0
        assert service.display("threads_summary_batch") == "авто (10 сообщ.)"
        assert service.display("threads_summary_max_messages") == "авто (100 сообщ.)"
        assert service.display("threads_summary_batch", lang="en") == "auto (10 msgs)"
        rec = service.recommendation("threads_summary_batch")
        assert rec["value"] == 0 and rec["current"] and rec["display"] == "авто (10 сообщ.)"
        assert "от 20 до 30" in rec["hint"] and "от 10 до 20" in rec["hint"]
        texts = [o["text"] for o in service.options("threads_summary_batch")]
        assert texts == ["⭐ авто (10 сообщ.)", "10 сообщ.", "20 сообщ.", "40 сообщ."]
        assert service.options("threads_summary_batch")[0]["current"]

        # Auto follows the history window
        service.targets.config.threads_history_messages = 15
        assert service.display("threads_summary_batch") == "авто (8 сообщ.)"
        service.targets.config.threads_history_messages = 60
        assert service.display("threads_summary_max_messages") == "авто (150 сообщ.)"

        # A manual value wins; "auto" brings back the automatic one
        await service.set("threads_summary_batch", 30)
        rec = service.recommendation("threads_summary_batch")
        assert not rec["current"] and "от 60 до 90" in rec["hint"]
        await service.set("threads_summary_max_messages", 20)
        assert "⚠️" in service.recommendation("threads_summary_max_messages")["hint"]
        assert "⚠️" in service.recommendation("threads_summary_max_messages", lang="en")["hint"]
        await service.set("threads_summary_batch", "авто")
        assert service.get("threads_summary_batch") == 0
        assert coerce(SETTINGS_BY_KEY["chat_summary_batch"], "auto") == 0
        with pytest.raises(ValueError):
            coerce(SETTINGS_BY_KEY["threads_summary_batch"], 1)
        assert service.recommendation("openai_model") is None

    async def test_group_auto_uses_group_context(self):
        from tests.unit.test_group_settings import FakeGroupRepo
        service = SettingsService(FakeConfigRepo(), _targets(), group_repository=FakeGroupRepo())
        assert service.display("chat_summary_batch") == "авто (20 сообщ.)"  # context 10
        await service.set("inline_context_messages", 15, chat_id=GROUP)
        assert service.display("chat_summary_batch", GROUP) == "авто (30 сообщ.)"
        info = service.describe("chat_summary_batch", GROUP)
        assert info["default_display"] == "авто (30 сообщ.)"
        assert "от 15 до 45" in info["recommended"]["hint"]
        texts = [o["text"] for o in service.options("chat_summary_batch", GROUP)]
        assert texts == ["⭐ авто (30 сообщ.)", "10 сообщ.", "20 сообщ.", "30 сообщ.", "50 сообщ."]
        # A group's own number wins over auto; limits apply to the automatic value
        await service.set("chat_summary_batch", 2000, chat_id=GROUP)
        assert service.display("chat_summary_max_messages", GROUP) == "авто (5000 сообщ.)"

    async def test_services_resolve_auto(self, db):
        service = ThreadService(ThreadRepository(db), ThreadUserRepository(db),
                                _config(threads_history_messages=4, threads_summary_enabled=True))
        assert service._summary_sizes() == (2, 100)
        chats = ChatSummaryService(None, None, SimpleNamespace())
        assert chats.sizes(10) == (20, 300)
        assert chats.sizes(15, {"chat_summary_batch": 7}) == (7, 300)
        assert chats.max_window(10) == 35

    def test_scopes(self):
        for key in ("chat_summary_enabled", "chat_summary_model", "chat_summary_max_messages"):
            assert SETTINGS_BY_KEY[key].per_group and not SETTINGS_BY_KEY[key].per_thread
        for key in ("threads_summary_enabled", "threads_summary_batch"):
            assert not SETTINGS_BY_KEY[key].per_group and not SETTINGS_BY_KEY[key].per_thread
        assert SETTINGS_BY_KEY["chat_summary_enabled"].getter(_targets()) is False
        assert SETTINGS_BY_KEY["threads_summary_enabled"].getter(_targets()) is False

    def test_env(self):
        env = {"BOT_TOKEN": "t", "ADMIN_ID": "1", "OPENAI_API_KEY": "k",
               "THREADS_SUMMARY_ENABLED": "true", "THREADS_SUMMARY_MODEL": "cheap/model",
               "CHAT_SUMMARY_REASONING": "default", "CHAT_SUMMARY_BATCH": "7",
               "THREADS_SUMMARY_MAX_MESSAGES": "auto"}
        with patch.dict(os.environ, env, clear=True), patch("config.settings.load_dotenv"):
            config = Config.from_env()
        assert config.threads_summary_enabled and config.threads_summary_model == "cheap/model"
        assert config.chat_summary_reasoning == "default" and config.chat_summary_batch == 7
        assert not config.chat_summary_enabled and config.chat_summary_model == ""
        assert config.threads_summary_reasoning == "none"
        # Unset or "auto" = 0, computed from the history / context window
        assert config.threads_summary_batch == 0 and config.threads_summary_max_messages == 0
        assert config.chat_summary_max_messages == 0
        with patch.dict(os.environ, {**env, "CHAT_SUMMARY_BATCH": "много"}, clear=True), \
                patch("config.settings.load_dotenv"):
            with pytest.raises(ValueError):
                Config.from_env()
        with patch.dict(os.environ, {**env, "CHAT_SUMMARY_REASONING": "huge"}, clear=True), \
                patch("config.settings.load_dotenv"):
            with pytest.raises(ValueError):
                Config.from_env()
