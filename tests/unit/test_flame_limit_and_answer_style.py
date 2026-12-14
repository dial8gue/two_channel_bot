"""Flame limit of answers and the length/opening rules of answer prompts."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.routers import ask_router
from database.models import MessageModel
from openai_client.client import OpenAIClient
from openai_client.prompts import (
    build_initiative_system_prompt,
    build_question_user_prompt,
    build_question_with_context_system_prompt,
    build_simple_question_system_prompt,
)
from services import analysis_service as analysis_module
from services.analysis_service import AnalysisService, FlameLimitError
from services.settings_service import SETTINGS_BY_KEY

GROUP = -100
BOT_ID = 999


def _service(limit=2, window=10, overrides=None):
    openai_client = MagicMock()
    openai_client.bot_user_id = None
    openai_client.get_inline_context_messages.return_value = 10
    openai_client.answer_question = AsyncMock(return_value="ответ")
    repo = MagicMock()
    repo.get_context_messages = AsyncMock(return_value=[])
    repo.get_authors = AsyncMock(return_value={})
    debounce = MagicMock()
    debounce.can_execute = AsyncMock(return_value=(True, 0))
    debounce.mark_executed = AsyncMock()
    service = AnalysisService(
        message_repository=repo, openai_client=openai_client, cache_manager=MagicMock(),
        debounce_manager=debounce, debounce_interval_seconds=300, cache_ttl_minutes=60,
        analysis_period_hours=24, inline_debounce_seconds=1,
        inline_flame_limit=limit, inline_flame_window_minutes=window,
    )
    service.group_overrides_provider = lambda chat_id: (overrides or {}).get(chat_id, {})
    return service


async def _ask(service, user_id=7, admin=False):
    return await service.answer_question_with_debounce(
        question="q", chat_id=GROUP, user_id=user_id, bypass_debounce=admin
    )


@pytest.mark.unit
class TestFlameLimit:
    async def test_limit_blocks_after_n_answers_and_skips_debounce(self):
        service = _service(limit=2)
        await _ask(service)
        await _ask(service)
        marks = service.debounce_manager.mark_executed.await_count
        with pytest.raises(FlameLimitError):
            await _ask(service)
        assert service.openai_client.answer_question.await_count == 2
        # A skipped question does not start the debounce pause
        assert service.debounce_manager.mark_executed.await_count == marks
        # Other users are not affected
        await _ask(service, user_id=8)

    async def test_window_expires(self):
        service = _service(limit=1, window=10)
        now = [1000.0]
        with patch.object(analysis_module.time, "monotonic", lambda: now[0]):
            await _ask(service)
            with pytest.raises(FlameLimitError):
                await _ask(service)
            now[0] += 10 * 60 + 1
            await _ask(service)

    async def test_zero_means_no_limit_and_admin_is_exempt(self):
        service = _service(limit=0)
        for _ in range(5):
            await _ask(service)
        service = _service(limit=1)
        for _ in range(3):
            await _ask(service, admin=True)

    async def test_group_override(self):
        service = _service(limit=0, overrides={GROUP: {"inline_flame_limit": 1,
                                                       "inline_flame_window_minutes": 5}})
        await _ask(service)
        with pytest.raises(FlameLimitError):
            await _ask(service)

    def test_settings_are_per_group_in_ask_section(self):
        for key in ("inline_flame_limit", "inline_flame_window_minutes"):
            spec = SETTINGS_BY_KEY[key]
            assert spec.per_group and spec.section == "ask"
        assert SETTINGS_BY_KEY["inline_flame_limit"].min_value == 0


@pytest.mark.unit
class TestFlameLimitInRouter:
    async def test_blocked_question_gets_reaction_instead_of_answer(self):
        message = MagicMock()
        message.reply_to_message = None
        message.from_user = SimpleNamespace(id=7, username="user", first_name="U", last_name=None)
        message.chat.id = GROUP
        message.react = AsyncMock()
        message.answer = AsyncMock()
        service = MagicMock()
        service.openai_client.vision_enabled = False
        service.group_overrides.return_value = {}
        service.answer_question_with_debounce = AsyncMock(side_effect=FlameLimitError())

        async def no_typing(*args):
            return None

        with patch.object(ask_router, "typing_loop", no_typing), \
                patch.object(ask_router, "safe_reply", AsyncMock()) as reply:
            await ask_router._handle_question(
                message, "q", service, SimpleNamespace(collection_enabled=True), False
            )
        reaction = message.react.await_args.args[0][0]
        assert reaction.emoji == ask_router.FLAME_LIMIT_REACTION
        reply.assert_not_awaited()
        message.answer.assert_not_awaited()


def _msg(i, user_id, text):
    return MessageModel(
        message_id=i, chat_id=GROUP, user_id=user_id, username=f"@u{user_id}", text=text,
        timestamp=datetime(2026, 12, 14, 12, 0) + timedelta(minutes=i), id=i,
    )


@pytest.mark.unit
class TestAnswerStylePrompts:
    def test_context_prompt_has_short_length_and_opening_rules(self):
        prompt = build_question_with_context_system_prompt()
        assert "НЕ БОЛЕЕ 5 предложений" not in prompt
        assert "1–2 коротких" in prompt
        assert "одной колкой фразой" in prompt
        assert "НАЧАЛО ОТВЕТА" in prompt and "«ИМЯ В НАЧАЛЕ»" in prompt
        assert "автор «ТЫ (бот)»" in prompt

    def test_simple_and_initiative_prompts_avoid_name_openings(self):
        simple = build_simple_question_system_prompt()
        assert "НЕ БОЛЕЕ 5 предложений" not in simple
        assert "Не начинай ответ с имени" in simple
        assert "не начинай с имени того, кому отвечаешь" in build_initiative_system_prompt()

    def test_user_prompt_lists_recent_openings(self):
        prompt = build_question_user_prompt("q", "лог", recent_openings=["Покер, ты …", "Ну и"])
        assert "ТАК НАЧИНАЛИСЬ ТВОИ ПОСЛЕДНИЕ ОТВЕТЫ" in prompt
        assert "- Покер, ты …" in prompt
        assert "максимум 5 предложений" not in prompt
        assert "ТАК НАЧИНАЛИСЬ" not in build_question_user_prompt("q", "лог")

    def test_user_prompt_name_opening_note(self):
        assert "можно начать ответ с имени" in build_question_user_prompt("q", "лог", name_opening=True)
        assert "НЕ начинай ответ с имени" in build_question_user_prompt("q", "лог", name_opening=False)
        assert "ИМЯ В НАЧАЛЕ" not in build_question_user_prompt("q", "лог")

    def test_name_opening_once_in_n_answers(self):
        client = OpenAIClient(api_key="k")
        client.bot_user_id = BOT_ID
        aliases = {"@ikek1336": ["Покер"]}
        people = [_msg(0, 1, "привет")]
        named = [_msg(1, BOT_ID, "Покер, ты опять")]
        plain = [_msg(i, BOT_ID, "Ну и ладно") for i in range(2, 6)]
        # The last named answer is among the last 4: not now
        assert not client._name_opening_allowed(people + named + plain[:3], aliases, 5)
        # 4 answers without a name after it: allowed again
        assert client._name_opening_allowed(people + named + plain, aliases, 5)
        # Usernames and the asker count as names too
        assert not client._name_opening_allowed([_msg(1, BOT_ID, "@u1 — держи")] + people, {}, 5)
        assert not client._name_opening_allowed([_msg(1, BOT_ID, "«Вася», ну")], {}, 5, "Вася")
        assert client._name_opening_allowed(named, aliases, 1)
        assert not client._name_opening_allowed([], aliases, 0)

    async def test_answer_question_sends_the_note_and_group_override(self):
        client = OpenAIClient(api_key="k")
        client.bot_user_id = BOT_ID
        choice = SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")
        client.client = MagicMock()
        client.client.chat.completions.create = AsyncMock(
            return_value=SimpleNamespace(choices=[choice], usage=SimpleNamespace(total_tokens=1)))
        client._needs_chat_context = AsyncMock(return_value=True)
        history = [_msg(1, 1, "q"), _msg(2, BOT_ID, "Покер, ну")]
        aliases = {"@u1": ["Покер"]}

        def user_prompt():
            return client.client.chat.completions.create.await_args.kwargs["messages"][1]["content"]

        await client.answer_question("q", history, aliases=aliases)
        assert "сейчас НЕ начинай" in user_prompt()
        await client.answer_question("q", history, aliases=aliases,
                                     overrides={"inline_name_opening_every": 1})
        assert "можно начать ответ с имени" in user_prompt()

    def test_name_opening_setting(self):
        spec = SETTINGS_BY_KEY["inline_name_opening_every"]
        assert spec.per_group and spec.section == "ask" and spec.min_value == 0
        client = OpenAIClient(api_key="k")
        assert client.get_name_opening_every() == 5
        with pytest.raises(ValueError):
            client.set_name_opening_every(-1)

    def test_recent_bot_openings(self):
        client = OpenAIClient(api_key="k")
        messages = [_msg(i, BOT_ID if i % 2 else 1, f"слово{i} " * 8) for i in range(20)]
        assert client._recent_bot_openings(messages) == []
        client.bot_user_id = BOT_ID
        openings = client._recent_bot_openings(list(reversed(messages)))
        assert len(openings) == OpenAIClient.RECENT_OPENINGS_COUNT
        assert openings[-1] == "слово19 слово19 слово19 слово19 слово19 …"
        assert openings[0].startswith("слово9 ")
        short = [_msg(1, BOT_ID, "Коротко")]
        assert client._recent_bot_openings(short) == ["Коротко"]
