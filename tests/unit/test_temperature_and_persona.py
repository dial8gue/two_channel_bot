"""
Unit tests for temperature settings and the configurable bot persona.
"""
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from config.settings import Config
from database.models import MessageModel
from openai_client.client import OpenAIClient
from openai_client.prompts import (
    DEFAULT_ANALYSIS_PERSONA,
    DEFAULT_PERSONA,
    build_analysis_system_prompt,
    build_analysis_user_prompt,
    build_question_with_context_system_prompt,
    build_simple_question_system_prompt,
)
from services.admin_service import AdminService


def _make_client(**kwargs) -> OpenAIClient:
    client = OpenAIClient(api_key="test-key", model="m", **kwargs)
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = "ответ"
    response.usage.total_tokens = 1
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=response)
    return client


def _message() -> MessageModel:
    return MessageModel(
        message_id=1, chat_id=-1, user_id=1, username="u",
        text="привет", timestamp=datetime(2024, 1, 1, 10, 0, 0),
    )


def _call_kwargs(client: OpenAIClient) -> dict:
    return client.client.chat.completions.create.call_args.kwargs


@pytest.mark.unit
class TestPrompts:
    def test_default_persona_is_used_when_none(self):
        for builder in (
            build_analysis_system_prompt,
            build_question_with_context_system_prompt,
            build_simple_question_system_prompt,
        ):
            assert DEFAULT_PERSONA in builder()
            assert DEFAULT_PERSONA in builder(None)

    def test_custom_persona_replaces_default(self):
        for builder in (
            build_analysis_system_prompt,
            build_question_with_context_system_prompt,
            build_simple_question_system_prompt,
        ):
            prompt = builder("Ты - добрый пират")
            assert "Ты - добрый пират" in prompt
            assert DEFAULT_PERSONA not in prompt

    def test_summary_style_lives_in_the_analysis_persona(self):
        assert DEFAULT_ANALYSIS_PERSONA.startswith(DEFAULT_PERSONA)
        assert "едк" in DEFAULT_ANALYSIS_PERSONA[len(DEFAULT_PERSONA):]
        prompt = build_analysis_system_prompt("Ты - вежливый летописец")
        user_prompt = build_analysis_user_prompt("[10:00] u: привет")
        assert "едк" not in prompt.lower() and "едк" not in user_prompt.lower()
        assert "подкол" not in user_prompt.lower()

    def test_default_persona_asks_for_jokes_and_dark_humor(self):
        text = DEFAULT_PERSONA.lower()
        assert "подкол" in text
        assert "чёрный юмор" in text

    def test_format_rules_survive_persona_change(self):
        prompt = build_analysis_system_prompt("x")
        assert "ПРАВИЛА ФОРМАТИРОВАНИЯ" in prompt
        assert "НЕ БОЛЕЕ 5 предложений" in build_simple_question_system_prompt("x")


@pytest.mark.unit
class TestTemperatureClient:
    async def test_defaults_are_sent(self):
        client = _make_client()
        await client.analyze_messages([_message()])
        assert _call_kwargs(client)["temperature"] == 0.7

    async def test_configured_temperature_is_sent_in_analysis(self):
        client = _make_client(temperature=1.2)
        await client.analyze_messages([_message()])
        assert _call_kwargs(client)["temperature"] == 1.2

    async def test_live_change_applies_to_next_request(self):
        client = _make_client()
        client.set_temperature(0.2)
        await client.analyze_messages([_message()])
        assert _call_kwargs(client)["temperature"] == 0.2

    async def test_inline_temperature_is_sent_in_simple_question(self):
        client = _make_client(inline_temperature=1.1)
        await client.answer_question_simple("как дела?")
        assert _call_kwargs(client)["temperature"] == 1.1

    async def test_inline_temperature_is_sent_in_question_with_context(self):
        client = _make_client()
        client.set_inline_temperature(0.5)
        await client.answer_question("что тут?", [_message()])
        assert _call_kwargs(client)["temperature"] == 0.5

    @pytest.mark.parametrize("value", [-0.1, 2.1, "abc", None])
    def test_invalid_values_rejected(self, value):
        client = _make_client()
        with pytest.raises(ValueError):
            client.set_temperature(value)
        with pytest.raises(ValueError):
            client.set_inline_temperature(value)
        assert client.get_temperature() == 0.7
        assert client.get_inline_temperature() == 0.8

    @pytest.mark.parametrize("value", [0, 0.0, 2, 2.0, "1.5"])
    def test_boundary_values_accepted(self, value):
        client = _make_client()
        client.set_temperature(value)
        assert client.get_temperature() == float(value)

    def test_invalid_constructor_value_rejected(self):
        with pytest.raises(ValueError):
            OpenAIClient(api_key="k", temperature=5)


@pytest.mark.unit
class TestPersonaClient:
    def test_default_persona(self):
        client = _make_client()
        assert client.get_persona() == DEFAULT_PERSONA
        assert client.is_default_persona()

    async def test_analysis_uses_its_own_persona(self):
        client = _make_client(persona="Ты - ворчливый дед")
        await client.analyze_messages([_message()])
        system = _call_kwargs(client)["messages"][0]["content"]
        assert DEFAULT_ANALYSIS_PERSONA in system
        assert "Ты - ворчливый дед" not in system

        client.set_analysis_persona("Ты - летописец")
        await client.analyze_messages([_message()])
        system = _call_kwargs(client)["messages"][0]["content"]
        assert "Ты - летописец" in system and DEFAULT_PERSONA not in system
        client.set_analysis_persona("")
        assert client.get_analysis_persona() == DEFAULT_ANALYSIS_PERSONA

    async def test_simple_persona_falls_back_to_main(self):
        client = _make_client(persona="Ты - поэт")
        await client.answer_question_simple("привет")
        assert "Ты - поэт" in _call_kwargs(client)["messages"][0]["content"]
        client.set_simple_persona("Ты - справочник")
        await client.answer_question_simple("привет")
        system = _call_kwargs(client)["messages"][0]["content"]
        assert "Ты - справочник" in system and "Ты - поэт" not in system
        # Questions with chat context keep the main persona
        await client.answer_question("что тут?", [_message()])
        system = _call_kwargs(client)["messages"][0]["content"]
        assert "Ты - поэт" in system and "Ты - справочник" not in system

    async def test_live_persona_change_in_simple_question(self):
        client = _make_client()
        client.set_persona("Ты - вежливый дворецкий")
        await client.answer_question_simple("привет")
        system = _call_kwargs(client)["messages"][0]["content"]
        assert "Ты - вежливый дворецкий" in system

    async def test_live_persona_change_in_question_with_context(self):
        client = _make_client()
        client.set_persona("Ты - поэт")
        await client.answer_question("что тут?", [_message()])
        system = _call_kwargs(client)["messages"][0]["content"]
        assert "Ты - поэт" in system

    @pytest.mark.parametrize("value", [None, "", "   \n "])
    def test_empty_resets_to_default(self, value):
        client = _make_client(persona="Ты - кто-то")
        client.set_persona(value)
        assert client.is_default_persona()

    def test_too_long_persona_rejected_and_old_kept(self):
        client = _make_client(persona="Ты - кто-то")
        with pytest.raises(ValueError):
            client.set_persona("а" * (OpenAIClient.MAX_PERSONA_LENGTH + 1))
        assert client.get_persona() == "Ты - кто-то"

    def test_persona_is_stripped(self):
        client = _make_client()
        client.set_persona("  Ты - тест \n")
        assert client.get_persona() == "Ты - тест"


@pytest.mark.unit
class TestConfigTemperature:
    def test_default_values(self):
        assert Config._get_temperature_env("NO_SUCH_TEMP_VAR", 0.7) == 0.7

    def test_parses_value_with_comma(self, monkeypatch):
        monkeypatch.setenv("TEMPERATURE", "1,2")
        assert Config._get_temperature_env("TEMPERATURE", 0.7) == 1.2

    def test_empty_uses_default(self, monkeypatch):
        monkeypatch.setenv("TEMPERATURE", "  ")
        assert Config._get_temperature_env("TEMPERATURE", 0.7) == 0.7

    @pytest.mark.parametrize("raw", ["abc", "-0.5", "2.5"])
    def test_invalid_rejected(self, monkeypatch, raw):
        monkeypatch.setenv("TEMPERATURE", raw)
        with pytest.raises(ValueError):
            Config._get_temperature_env("TEMPERATURE", 0.7)
