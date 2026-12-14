"""Editable prompt texts (rules, analysis format, chat summary prompt) as settings."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from database.models import MessageModel
from openai_client.client import OpenAIClient
from openai_client.prompts import (
    AUTHORSHIP_RULE,
    CHAT_SUMMARY_SYSTEM_PROMPT,
    DEFAULT_ANALYSIS_FORMAT,
    DEFAULT_ANSWER_RULES,
    DEFAULT_INITIATIVE_RULES,
    DEFAULT_PERSONA,
    DEFAULT_SIMPLE_RULES,
    DEFAULT_THREAD_RULES,
    INITIATIVE_REPLY,
    LANGUAGE_RULE,
    MENTIONS_RULE,
    PROMPT_TEXT_DEFAULTS,
    THREAD_FORMAT_RULE,
    WEB_SEARCH_RULE_SUFFIX,
    build_analysis_user_prompt,
    build_initiative_system_prompt,
    build_question_with_context_system_prompt,
    build_simple_question_system_prompt,
    build_thread_system_prompt,
)
from services.settings_service import SETTINGS_BY_KEY, SettingsService
from tests.unit.test_group_settings import FakeGroupRepo
from tests.unit.test_settings_service import FakeConfigRepo, _targets

GROUP = -100


def _response(content):
    choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")
    return SimpleNamespace(choices=[choice], usage=SimpleNamespace(total_tokens=10), model="m")


def _client(content="ответ"):
    client = OpenAIClient(api_key="k")
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=_response(content))
    return client


def _system(client) -> str:
    return client.client.chat.completions.create.await_args.kwargs["messages"][0]["content"]


def _user(client) -> str:
    return client.client.chat.completions.create.await_args.kwargs["messages"][1]["content"]


def _message(i=1, text="привет"):
    return MessageModel(message_id=i, chat_id=GROUP, user_id=5, username="@u", text=text,
                        timestamp=datetime(2026, 12, 14, 12, i), id=i)


@pytest.mark.unit
class TestBuilders:
    def test_defaults_and_fixed_technical_parts(self):
        answer = build_question_with_context_system_prompt()
        assert answer.startswith(DEFAULT_PERSONA)
        assert DEFAULT_ANSWER_RULES in answer
        assert answer.endswith(MENTIONS_RULE + AUTHORSHIP_RULE + LANGUAGE_RULE)
        assert DEFAULT_SIMPLE_RULES in build_simple_question_system_prompt()
        assert build_thread_system_prompt().endswith(THREAD_FORMAT_RULE + LANGUAGE_RULE)
        assert DEFAULT_INITIATIVE_RULES in build_initiative_system_prompt()
        assert DEFAULT_ANALYSIS_FORMAT in build_analysis_user_prompt("лог")

    def test_custom_rules_replace_only_the_editable_part(self):
        answer = build_question_with_context_system_prompt("P", "Мои правила")
        assert answer.startswith("P\n\nМои правила")
        assert "ДЛИНА (СТРОГО)" not in answer
        assert AUTHORSHIP_RULE in answer and LANGUAGE_RULE in answer and MENTIONS_RULE in answer
        thread = build_thread_system_prompt("P", "Правила треда")
        assert "Правила треда" in thread and THREAD_FORMAT_RULE in thread
        simple = build_simple_question_system_prompt("P", "Коротко")
        assert simple == "P\n\nКоротко" + LANGUAGE_RULE
        initiative = build_initiative_system_prompt("P", rules="Пиши стихами {не формат}")
        assert "Пиши стихами {не формат}" in initiative
        assert "ФОРМАТ ОТВЕТА (СТРОГО)" in initiative and MENTIONS_RULE in initiative
        assert "Вайб-чек" not in build_analysis_user_prompt("лог", format_rules="Только список")

    def test_web_search_block_is_not_numbered(self):
        assert WEB_SEARCH_RULE_SUFFIX.startswith("\n\nВЕБ-ПОИСК:")


@pytest.mark.unit
class TestClient:
    def test_set_reset_and_placeholders(self):
        client = OpenAIClient(api_key="k")
        for key, default in PROMPT_TEXT_DEFAULTS.items():
            assert client.get_prompt_text(key) == default
        client.set_prompt_text("answer_rules", "  Свои  ")
        assert client.get_prompt_text("answer_rules") == "Свои"
        client.set_prompt_text("answer_rules", "")
        assert client.get_prompt_text("answer_rules") == DEFAULT_ANSWER_RULES
        with pytest.raises(ValueError):
            client.set_prompt_text("chat_summary_prompt", "без размера")
        with pytest.raises(ValueError):
            client.set_prompt_text("answer_rules", "x" * (OpenAIClient.MAX_PERSONA_LENGTH + 1))

    def test_group_override_and_broken_override(self):
        client = OpenAIClient(api_key="k")
        assert client.effective({"answer_rules": "Группа"}).answer_rules == "Группа"
        assert client.effective({"answer_rules": ""}).answer_rules == DEFAULT_ANSWER_RULES
        # A saved text without the placeholder falls back to the global one
        s = client.effective({"chat_summary_prompt": "сломано"})
        assert s.chat_summary_prompt == CHAT_SUMMARY_SYSTEM_PROMPT

    async def test_answer_question_uses_group_rules(self):
        client = _client()
        client._needs_chat_context = AsyncMock(return_value=True)
        await client.answer_question("q", [_message()], overrides={"answer_rules": "ГРУППОВЫЕ"})
        system = _system(client)
        assert "ГРУППОВЫЕ" in system and "ДЛИНА (СТРОГО)" not in system
        assert AUTHORSHIP_RULE in system

    async def test_simple_thread_and_analysis(self):
        client = _client()
        client.set_prompt_text("simple_rules", "ОБЩИЕ")
        await client.answer_question_simple("q")
        assert "ОБЩИЕ" in _system(client)

        client.set_prompt_text("thread_rules", "ТРЕДОВЫЕ")
        await client.answer_in_thread([{"role": "user", "content": "q"}])
        assert "ТРЕДОВЫЕ" in _system(client)
        await client.answer_in_thread([{"role": "user", "content": "q"}],
                                      overrides={"thread_rules": "ПРОФИЛЬ"})
        assert "ПРОФИЛЬ" in _system(client)

        await client.analyze_messages([_message()], overrides={"analysis_format": "ФОРМАТ ГРУППЫ"})
        assert "ФОРМАТ ГРУППЫ" in _user(client) and "Вайб-чек" not in _user(client)

    async def test_initiative_rules(self):
        client = _client('{"action": "reply", "reply_to": 1, "text": "ok"}')
        await client.write_initiative([_message()], INITIATIVE_REPLY, allow_skip=False,
                                      overrides={"initiative_rules": "САМ ПО СЕБЕ"})
        system = _system(client)
        assert "САМ ПО СЕБЕ" in system and "ФОРМАТ ОТВЕТА" in system

    async def test_chat_summary_prompt_fills_words_safely(self):
        client = _client("резюме")
        template = "Пиши {words} слов, а {это} не трогай"
        summary, _ = await client.summarize_chat(
            None, [_message()], max_tokens=300, overrides={"chat_summary_prompt": template})
        assert summary == "резюме"
        assert _system(client) == "Пиши 100 слов, а {это} не трогай"


@pytest.mark.unit
class TestSettings:
    def _service(self):
        return SettingsService(FakeConfigRepo(), _targets(), group_repository=FakeGroupRepo())

    def test_scopes(self):
        assert SETTINGS_BY_KEY["answer_rules"].per_group
        assert SETTINGS_BY_KEY["simple_rules"].per_group and SETTINGS_BY_KEY["simple_rules"].per_guest
        thread = SETTINGS_BY_KEY["thread_rules"]
        assert thread.per_thread and not thread.per_group
        assert SETTINGS_BY_KEY["initiative_rules"].section == "initiative"
        assert SETTINGS_BY_KEY["chat_summary_prompt"].section == "chat_memory"
        assert SETTINGS_BY_KEY["analysis_format"].section == "persona"

    async def test_describe_has_default_text(self):
        service = self._service()
        info = service.describe("answer_rules")
        assert info["default_text"] == DEFAULT_ANSWER_RULES and not info["is_persona"]
        assert service.describe("persona")["is_persona"]
        assert service.describe("simple_persona")["default_text"] == ""
        assert service.describe("max_tokens")["default_text"] is None

        await service.set("answer_rules", "Глобальные")
        await service.set("answer_rules", "Групповые", chat_id=GROUP)
        assert service.describe("answer_rules")["default_text"] == DEFAULT_ANSWER_RULES
        # For a group the reset brings back the global text
        assert service.describe("answer_rules", GROUP)["default_text"] == "Глобальные"

    async def test_placeholder_is_required(self):
        service = self._service()
        with pytest.raises(ValueError) as error:
            await service.set("chat_summary_prompt", "Без размера")
        assert "{words}" in str(error.value)
        await service.set("chat_summary_prompt", "Не больше {words} слов")
        assert service.get("chat_summary_prompt") == "Не больше {words} слов"
