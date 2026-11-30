"""
Unit tests for separate reasoning effort settings: analysis (/set_reasoning)
and /ask answers (/set_inline_reasoning), persistence and the stats line.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.routers.admin_router import create_admin_router
from openai_client.client import OpenAIClient
from services.admin_service import AdminService
from utils.message_formatter import MessageFormatter


def _service(config_repo) -> AdminService:
    return AdminService(
        message_repository=AsyncMock(),
        config_repository=config_repo,
        cache_repository=AsyncMock(),
        group_repository=AsyncMock(),
    )


def _handler(name: str):
    router = create_admin_router(MagicMock(admin_id=1))
    for handler in router.message.handlers:
        if handler.callback.__name__ == name:
            return handler.callback
    raise AssertionError(f"handler {name} not found")


def _message(text: str) -> MagicMock:
    message = MagicMock()
    message.text = text
    message.from_user.id = 1
    message.answer = AsyncMock()
    return message


@pytest.mark.unit
class TestAdminServiceInlineReasoning:

    async def test_set_persists_under_own_key(self):
        repo = AsyncMock()
        await _service(repo).set_inline_reasoning_effort("none")
        repo.set.assert_awaited_once_with(key="inline_reasoning_effort", value="none")

    async def test_none_stored_as_default(self):
        repo = AsyncMock()
        await _service(repo).set_inline_reasoning_effort(None)
        repo.set.assert_awaited_once_with(key="inline_reasoning_effort", value="default")

    async def test_analysis_key_unchanged(self):
        repo = AsyncMock()
        await _service(repo).set_reasoning_effort("high")
        repo.set.assert_awaited_once_with(key="reasoning_effort", value="high")

    async def test_get(self):
        repo = AsyncMock()
        repo.get.return_value = "low"
        assert await _service(repo).get_inline_reasoning_effort() == "low"
        repo.get.assert_awaited_with("inline_reasoning_effort")
        repo.get.return_value = None
        assert await _service(repo).get_inline_reasoning_effort() is None


@pytest.mark.unit
class TestReasoningCommands:

    async def test_set_inline_reasoning_changes_only_inline(self):
        client = OpenAIClient(api_key="k", reasoning_effort="high")
        service = AsyncMock()
        message = _message("/set_inline_reasoning none")
        await _handler("cmd_set_inline_reasoning")(message, service, client)
        assert client.get_inline_reasoning_effort() == "none"
        assert client.get_reasoning_effort() == "high"
        service.set_inline_reasoning_effort.assert_awaited_once_with("none")
        service.set_reasoning_effort.assert_not_awaited()
        assert "ответов /ask" in message.answer.await_args.args[0]

    async def test_set_reasoning_changes_only_analysis(self):
        client = OpenAIClient(api_key="k", inline_reasoning_effort="none")
        service = AsyncMock()
        await _handler("cmd_set_reasoning")(_message("/set_reasoning xhigh"), service, client)
        assert client.get_reasoning_effort() == "xhigh"
        assert client.get_inline_reasoning_effort() == "none"
        service.set_reasoning_effort.assert_awaited_once_with("xhigh")
        service.set_inline_reasoning_effort.assert_not_awaited()

    async def test_default_resets_inline(self):
        client = OpenAIClient(api_key="k", inline_reasoning_effort="low")
        service = AsyncMock()
        await _handler("cmd_set_inline_reasoning")(
            _message("/set_inline_reasoning default"), service, client
        )
        assert client.get_inline_reasoning_effort() is None
        service.set_inline_reasoning_effort.assert_awaited_once_with(None)

    async def test_invalid_value_not_persisted(self):
        client = OpenAIClient(api_key="k", inline_reasoning_effort="low")
        service = AsyncMock()
        message = _message("/set_inline_reasoning turbo")
        await _handler("cmd_set_inline_reasoning")(message, service, client)
        assert client.get_inline_reasoning_effort() == "low"
        service.set_inline_reasoning_effort.assert_not_awaited()
        assert message.answer.await_args.args[0].startswith("❌")

    async def test_without_argument_shows_current(self):
        client = OpenAIClient(api_key="k", inline_reasoning_effort="low")
        message = _message("/set_inline_reasoning")
        await _handler("cmd_set_inline_reasoning")(message, AsyncMock(), client)
        text = message.answer.await_args.args[0]
        assert "`low`" in text
        assert "set\\_inline\\_reasoning" in text


@pytest.mark.unit
def test_stats_show_both_efforts():
    text = MessageFormatter.format_stats({
        "reasoning_effort": "high",
        "inline_reasoning_effort": "none",
    })
    assert "reasoning effort (analyze): `high`" in text
    assert "inline reasoning effort (/ask): `none`" in text
