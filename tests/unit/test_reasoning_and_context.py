"""
Unit tests for the reasoning-effort parameter and the /ask context window setting.
"""
import os
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from config.settings import Config
from database.connection import DatabaseConnection
from database.models import MessageModel
from database.repository import MessageRepository
from openai_client.client import OpenAIClient
from services.analysis_service import AnalysisService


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


@pytest.mark.unit
class TestReasoningEffortClient:
    """reasoning_effort is sent only when it is set."""

    async def test_not_sent_by_default(self):
        client = _make_client()
        await client.analyze_messages([_message()])
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert "extra_body" not in kwargs

    @pytest.mark.parametrize("value", [None, "", "  ", "default", "DEFAULT"])
    async def test_default_values_mean_not_sent(self, value):
        client = _make_client(reasoning_effort=value)
        assert client.get_reasoning_effort() is None
        await client.analyze_messages([_message()])
        assert "extra_body" not in client.client.chat.completions.create.call_args.kwargs

    async def test_sent_in_analyze(self):
        client = _make_client(reasoning_effort="none")
        await client.analyze_messages([_message()])
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_body"] == {"reasoning": {"effort": "none"}}

    async def test_sent_in_answer_with_context(self):
        client = _make_client(inline_reasoning_effort="low")
        # reply_context set -> classifier is skipped, context prompt is used
        await client.answer_question("вопрос", [_message()], reply_context="@u: текст")
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_body"] == {"reasoning": {"effort": "low"}}

    async def test_merged_with_web_search_tool(self):
        client = _make_client(inline_reasoning_effort="high", web_search_enabled=True)
        await client.answer_question_simple("вопрос")
        body = client.client.chat.completions.create.call_args.kwargs["extra_body"]
        assert body["reasoning"] == {"effort": "high"}
        assert body["tools"][0]["type"] == "openrouter:web_search"

    def test_web_search_tool_perplexity_and_custom_engine(self):
        client = _make_client(web_search_enabled=True, web_search_engine="perplexity",
                              web_search_max_results=25)
        params = client._build_web_search_tool()["parameters"]
        assert params["engine"] == "perplexity"
        assert params["max_results"] == 20  # Perplexity accepts 1-20
        client.set_web_search_engine("Some-New-Engine")
        params = client._build_web_search_tool()["parameters"]
        assert params == {**params, "engine": "some-new-engine", "max_results": 25}
        with pytest.raises(ValueError):
            client.set_web_search_engine("bad engine")

    async def test_classifier_does_not_get_reasoning(self):
        client = _make_client(reasoning_effort="none")
        await client._needs_chat_context("вопрос", has_reply=False)
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert "extra_body" not in kwargs

    def test_setter_resets_to_default(self):
        client = _make_client(reasoning_effort="low")
        client.set_reasoning_effort("default")
        assert client.get_reasoning_effort() is None

    def test_invalid_value_rejected(self):
        client = _make_client()
        with pytest.raises(ValueError):
            client.set_reasoning_effort("turbo")
        assert client.get_reasoning_effort() is None
        with pytest.raises(ValueError):
            client.set_inline_reasoning_effort("turbo")
        assert client.get_inline_reasoning_effort() is None


@pytest.mark.unit
class TestSeparateReasoningEfforts:
    """Analysis and /ask answers use their own reasoning effort."""

    async def test_analysis_uses_analysis_effort(self):
        client = _make_client(reasoning_effort="high", inline_reasoning_effort="none")
        await client.analyze_messages([_message()])
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_body"] == {"reasoning": {"effort": "high"}}

    async def test_answer_with_context_uses_inline_effort(self):
        client = _make_client(reasoning_effort="high", inline_reasoning_effort="none")
        await client.answer_question("вопрос", [_message()], reply_context="@u: текст")
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_body"] == {"reasoning": {"effort": "none"}}

    async def test_simple_answer_uses_inline_effort(self):
        client = _make_client(reasoning_effort="high", inline_reasoning_effort="low")
        await client.answer_question_simple("вопрос")
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_body"] == {"reasoning": {"effort": "low"}}

    async def test_inline_default_not_sent_while_analysis_set(self):
        client = _make_client(reasoning_effort="high")
        await client.answer_question_simple("вопрос")
        assert "extra_body" not in client.client.chat.completions.create.call_args.kwargs

    async def test_setters_are_independent(self):
        client = _make_client()
        client.set_inline_reasoning_effort("none")
        client.set_reasoning_effort("xhigh")
        assert client.get_inline_reasoning_effort() == "none"
        assert client.get_reasoning_effort() == "xhigh"
        client.set_inline_reasoning_effort("default")
        assert client.get_inline_reasoning_effort() is None
        assert client.get_reasoning_effort() == "xhigh"


@pytest.mark.unit
class TestInlineContextMessages:
    """The number of context messages around the quote is configurable and validated."""

    def test_default_is_ten(self):
        assert _make_client().get_inline_context_messages() == 10

    def test_setter(self):
        client = _make_client()
        client.set_inline_context_messages(25)
        assert client.get_inline_context_messages() == 25

    @pytest.mark.parametrize("value", [0, -3])
    def test_non_positive_rejected(self, value):
        client = _make_client()
        with pytest.raises(ValueError):
            client.set_inline_context_messages(value)
        with pytest.raises(ValueError):
            OpenAIClient(api_key="k", inline_context_messages=value)

    @staticmethod
    def _chat(count: int = 50) -> list[MessageModel]:
        base = datetime(2024, 1, 1, 10, 0, 0)
        return [
            MessageModel(
                message_id=i, chat_id=-1, user_id=1, username="u",
                text=f"m{i}", timestamp=base + timedelta(minutes=i),
            )
            for i in range(count)
        ]

    def test_selection_around_quote_uses_n(self):
        client = _make_client(inline_context_messages=3)
        messages = self._chat()
        quote_ts = messages[20].timestamp
        text = client._get_context_messages_text(messages, quote_ts)
        # 3 before + the quoted one + 3 after
        assert [f"m{i}" for i in range(17, 24)] == [
            line.split(": ", 1)[1] for line in text.splitlines()
        ]

    def test_selection_without_quote_takes_last_n(self):
        client = _make_client(inline_context_messages=4)
        text = client._get_context_messages_text(self._chat(), None)
        assert [line.split(": ", 1)[1] for line in text.splitlines()] == [
            "m46", "m47", "m48", "m49"
        ]

    async def test_service_asks_repository_for_context(self):
        openai_client = MagicMock()
        openai_client.get_inline_context_messages.return_value = 7
        openai_client.answer_question = AsyncMock(return_value="ок")
        repo = MagicMock()
        repo.get_context_messages = AsyncMock(return_value=[])
        service = AnalysisService(
            message_repository=repo,
            openai_client=openai_client,
            cache_manager=MagicMock(),
            debounce_manager=MagicMock(),
            debounce_interval_seconds=300,
            cache_ttl_minutes=60,
            analysis_period_hours=24,
        )
        quote_ts = datetime(2024, 1, 1, 10, 0, 0)

        await service.answer_question_with_debounce(
            question="q", chat_id=5, user_id=1,
            reply_timestamp=quote_ts, bypass_debounce=True,
        )

        repo.get_context_messages.assert_awaited_once_with(
            chat_id=5, around=quote_ts, count=7
        )


@pytest.mark.unit
class TestRepositoryContextMessages:
    """MessageRepository.get_context_messages selects by position, not by time window."""

    @pytest.fixture
    async def repo(self, tmp_path):
        connection = DatabaseConnection(str(tmp_path / "ctx.db"))
        await connection.init_db()
        repository = MessageRepository(connection)
        base = datetime(2024, 1, 1, 10, 0, 0)
        for i in range(30):
            await repository.create(MessageModel(
                message_id=i, chat_id=-1, user_id=1, username="u",
                text=f"m{i}", timestamp=base + timedelta(minutes=i),
            ))
        # a message in another chat must never leak into the context
        await repository.create(MessageModel(
            message_id=999, chat_id=-2, user_id=1, username="x",
            text="other", timestamp=base + timedelta(minutes=15),
        ))
        yield repository
        await connection.close()

    async def test_around_quote(self, repo):
        quote_ts = datetime(2024, 1, 1, 10, 0, 0) + timedelta(minutes=10)
        result = await repo.get_context_messages(chat_id=-1, around=quote_ts, count=3)
        assert [m.text for m in result] == [f"m{i}" for i in range(7, 14)]

    async def test_old_quote_is_not_cut_by_any_time_window(self, repo):
        # Far in the "past" relative to now: still returns its neighbours.
        quote_ts = datetime(2024, 1, 1, 10, 0, 0) + timedelta(minutes=2)
        result = await repo.get_context_messages(chat_id=-1, around=quote_ts, count=3)
        assert [m.text for m in result] == [f"m{i}" for i in range(0, 6)]

    async def test_without_quote_returns_last_n(self, repo):
        result = await repo.get_context_messages(chat_id=-1, around=None, count=4)
        assert [m.text for m in result] == ["m26", "m27", "m28", "m29"]

    async def test_aware_timestamp_is_converted_to_local_time(self, repo):
        local_naive = datetime(2024, 1, 1, 10, 10, 0)
        aware = local_naive.astimezone()  # same moment, tz-aware
        result = await repo.get_context_messages(chat_id=-1, around=aware, count=1)
        assert [m.text for m in result] == ["m9", "m10", "m11"]

@pytest.mark.unit
class TestConfigNewSettings:
    """REASONING_EFFORT and INLINE_CONTEXT_MESSAGES are read from the environment."""

    BASE_ENV = {"BOT_TOKEN": "t", "ADMIN_ID": "1", "OPENAI_API_KEY": "k"}

    def _load(self, extra: dict) -> Config:
        with patch.dict(os.environ, {**self.BASE_ENV, **extra}, clear=True):
            with patch("config.settings.load_dotenv"):
                return Config.from_env()

    def test_defaults(self):
        config = self._load({})
        assert config.reasoning_effort is None
        assert config.inline_context_messages == 10

    @pytest.mark.parametrize("raw,expected", [
        ("", None), ("default", None), ("none", "none"), (" High ", "high"),
    ])
    def test_reasoning_effort_parsing(self, raw, expected):
        assert self._load({"REASONING_EFFORT": raw}).reasoning_effort == expected

    def test_invalid_reasoning_effort_raises(self):
        with pytest.raises(ValueError):
            self._load({"REASONING_EFFORT": "turbo"})

    def test_inline_reasoning_defaults_to_none(self):
        assert self._load({}).inline_reasoning_effort is None

    @pytest.mark.parametrize("raw", [None, "", "  "])
    def test_inline_reasoning_inherits_when_unset(self, raw):
        env = {"REASONING_EFFORT": "high"}
        if raw is not None:
            env["INLINE_REASONING_EFFORT"] = raw
        assert self._load(env).inline_reasoning_effort == "high"

    @pytest.mark.parametrize("raw,expected", [
        ("none", "none"), (" Low ", "low"), ("default", None),
    ])
    def test_inline_reasoning_own_value(self, raw, expected):
        config = self._load({"REASONING_EFFORT": "high", "INLINE_REASONING_EFFORT": raw})
        assert config.inline_reasoning_effort == expected
        assert config.reasoning_effort == "high"

    def test_invalid_inline_reasoning_raises(self):
        with pytest.raises(ValueError, match="INLINE_REASONING_EFFORT"):
            self._load({"INLINE_REASONING_EFFORT": "turbo"})

    def test_context_messages(self):
        assert self._load({"INLINE_CONTEXT_MESSAGES": "15"}).inline_context_messages == 15

    def test_non_positive_context_messages_raises(self):
        with pytest.raises(ValueError):
            self._load({"INLINE_CONTEXT_MESSAGES": "0"})
