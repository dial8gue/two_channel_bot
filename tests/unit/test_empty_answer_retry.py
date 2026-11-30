"""
Unit tests for empty / cut-off answers of the main model:
reasoning is never shown, one retry is made with reasoning disabled.
"""
import logging
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from database.models import MessageModel
from openai_client.client import OpenAIClient

PLACEHOLDER = "Что-то пошло не так! Господи помилуй."


def _response(content, finish_reason="stop", reasoning="черновик рассуждений модели"):
    response = MagicMock()
    choice = MagicMock()
    choice.message.content = content
    choice.message.reasoning = reasoning
    choice.finish_reason = finish_reason
    response.choices = [choice]
    response.usage.total_tokens = 1
    response.model_dump.return_value = {
        "model": "m",
        "provider": "Z.AI",
        "choices": [{
            "finish_reason": finish_reason,
            "native_finish_reason": finish_reason,
            "message": {"content": content, "reasoning": reasoning},
        }],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 4000,
            "completion_tokens_details": {"reasoning_tokens": 3990},
        },
    }
    return response


def _client(*responses, **kwargs) -> OpenAIClient:
    client = OpenAIClient(api_key="test-key", model="m", **kwargs)
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(side_effect=list(responses))
    return client


def _message() -> MessageModel:
    return MessageModel(
        message_id=1, chat_id=-1, user_id=1, username="u",
        text="привет", timestamp=datetime(2024, 1, 1, 10, 0, 0),
    )


async def _ask(client: OpenAIClient) -> str:
    # reply_context set -> classifier is skipped, only the main model is called
    return await client.answer_question("вопрос", [_message()], reply_context="@u: текст")


@pytest.mark.unit
class TestEmptyAnswerRetry:

    async def test_good_answer_no_retry(self):
        client = _client(_response("нормальный ответ"))
        assert await _ask(client) == "нормальный ответ"
        assert client.client.chat.completions.create.await_count == 1

    @pytest.mark.parametrize("content,finish", [
        (None, "stop"),
        ("", "length"),
        ("   ", "stop"),
        ("Ну", "length"),
        ("Ваш", "content_filter"),
    ])
    async def test_bad_answer_retried_without_reasoning(self, content, finish):
        client = _client(_response(content, finish), _response("ответ после повтора"))
        assert await _ask(client) == "ответ после повтора"
        calls = client.client.chat.completions.create.await_args_list
        assert len(calls) == 2
        assert "extra_body" not in calls[0].kwargs
        assert calls[1].kwargs["extra_body"] == {"reasoning": {"effort": "none"}}
        # the rest of the request is unchanged
        for key in ("model", "messages", "max_tokens", "temperature"):
            assert calls[1].kwargs[key] == calls[0].kwargs[key]

    async def test_reasoning_never_returned(self):
        client = _client(_response(None, "length"), _response(None, "length"))
        answer = await _ask(client)
        assert answer == PLACEHOLDER
        assert "черновик" not in answer

    async def test_short_fragment_after_failed_retry_dropped(self):
        client = _client(_response("Ну", "length"), _response("Ва", "content_filter"))
        assert await _ask(client) == PLACEHOLDER

    async def test_long_truncated_answer_kept_after_failed_retry(self):
        long_text = "длинный ответ " * 30
        client = _client(_response(None, "length"), _response(long_text, "length"))
        assert await _ask(client) == long_text

    async def test_no_retry_when_reasoning_already_none(self):
        client = _client(_response(None, "length"), inline_reasoning_effort="none")
        assert await _ask(client) == PLACEHOLDER
        assert client.client.chat.completions.create.await_count == 1

    async def test_retry_keeps_web_search_tool(self):
        client = _client(
            _response(None, "length"), _response("ответ"),
            inline_reasoning_effort="high", web_search_enabled=True,
        )
        assert (await client.answer_question_simple("вопрос")).startswith("ответ")
        calls = client.client.chat.completions.create.await_args_list
        assert calls[0].kwargs["extra_body"]["reasoning"] == {"effort": "high"}
        body = calls[1].kwargs["extra_body"]
        assert body["reasoning"] == {"effort": "none"}
        assert body["tools"][0]["type"] == "openrouter:web_search"

    async def test_retry_decision_uses_effort_of_request(self):
        # analysis reasoning is "none" but /ask is not, so /ask still retries
        client = _client(
            _response(None, "length"), _response("ответ"),
            reasoning_effort="none", inline_reasoning_effort="high",
        )
        assert await _ask(client) == "ответ"
        assert client.client.chat.completions.create.await_count == 2

    async def test_analysis_not_retried_when_its_effort_none(self):
        client = _client(
            _response(None, "length"),
            reasoning_effort="none", inline_reasoning_effort="high",
        )
        await client.analyze_messages([_message()])
        assert client.client.chat.completions.create.await_count == 1

    async def test_analysis_retried(self):
        client = _client(_response(None, "length"), _response("анализ"))
        assert await client.analyze_messages([_message()]) == "анализ"
        assert client.client.chat.completions.create.await_count == 2

    async def test_diagnostics_in_log_text(self, caplog):
        client = _client(_response(None, "content_filter"), _response("ответ"))
        with caplog.at_level(logging.INFO, logger="openai_client.client"):
            await _ask(client)
        text = "\n".join(r.getMessage() for r in caplog.records)
        assert "finish_reason=content_filter" in text
        assert "provider=Z.AI" in text
        assert "reasoning_tokens=3990" in text
        assert "retrying with reasoning disabled" in text
