"""Per-group settings: service, OpenAI client, analysis, panels and Mini App."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.analysis_sender import _default_period
from bot.routers import group_panel_router as gp
from bot.routers.migration_router import on_group_migrated
from database.connection import DatabaseConnection
from database.models import MessageModel
from database.repository import GroupSettingsRepository
from openai_client.client import OpenAIClient
from openai_client.prompts import DEFAULT_ANALYSIS_PERSONA, DEFAULT_PERSONA
from plugins import PLUGINS
from services.analysis_service import AnalysisService
from services.chat_summary_service import CHAT_SUMMARY_KEYS
from services.initiative_service import INITIATIVE_KEYS
from services.settings_service import (
    SETTINGS, SETTINGS_BY_KEY, SettingsService, group_sections, group_specs,
)
from tests.unit.test_group_panel import GROUP_ID as GP_GROUP_ID, _callback, deps  # noqa: F401
from tests.unit.test_panel import (  # noqa: F401
    GROUP_ID as PANEL_GROUP_ID, all_buttons, click_on, env, open_panel,
)
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from tests.unit.test_webapp import GROUP_ID as WEB_GROUP_ID, app_env, auth  # noqa: F401
from webapp import server

GROUP = -100123
OTHER = -100456


class FakeGroupRepo:
    """In-memory replacement of GroupSettingsRepository."""

    def __init__(self, rows=None):
        self.data = {(chat_id, key): value for chat_id, key, value in rows or []}

    async def get_all(self):
        return [(chat_id, key, value) for (chat_id, key), value in sorted(self.data.items())]

    async def set(self, chat_id, key, value):
        self.data[(chat_id, key)] = value

    async def delete(self, chat_id, key):
        self.data.pop((chat_id, key), None)

    async def delete_chat(self, chat_id):
        keys = [k for k in self.data if k[0] == chat_id]
        for k in keys:
            del self.data[k]
        return len(keys)

    async def move_chat(self, old_chat_id, new_chat_id):
        for (chat_id, key), value in list(self.data.items()):
            if chat_id == old_chat_id:
                del self.data[(chat_id, key)]
                self.data.setdefault((new_chat_id, key), value)


def _service(rows=None):
    group_repo = FakeGroupRepo(rows)
    targets = _targets()
    service = SettingsService(FakeConfigRepo(), targets, group_repository=group_repo)
    return service, group_repo, targets


# ---------------------------------------------------------------------- #
# Registry and SettingsService                                           #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestRegistry:
    def test_per_group_keys_are_applied_somewhere(self):
        """Every per-group setting must be read by the client or the analysis service."""
        service_keys = {"inline_debounce_seconds", "analysis_period_hours", *CHAT_SUMMARY_KEYS,
                        *INITIATIVE_KEYS, "inline_flame_limit", "inline_flame_window_minutes"}
        # thread_rules is read by the client for the threads profile only
        client_keys = set(OpenAIClient.GROUP_OVERRIDE_ATTRS) - {"thread_rules"}
        # Plugins read their own settings in their handlers
        plugin_keys = {spec.key for plugin in PLUGINS for spec in plugin.settings}
        per_group = {spec.key for spec in SETTINGS if spec.per_group}
        assert per_group - plugin_keys == client_keys | service_keys

    def test_connection_is_per_group_and_global_settings_are_not(self):
        for key in ("openai_api_key", "openai_base_url", "openrouter_providers"):
            spec = SETTINGS_BY_KEY[key]
            assert spec.per_group and spec.per_thread and spec.per_guest, key
        for key in ("guest_mode_enabled", "collection_enabled", "storage_period_hours"):
            assert not SETTINGS_BY_KEY[key].per_group, key

    def test_group_sections(self):
        ids = [section.id for section in group_sections()]
        assert ids == ["models", "connection", "analysis", "ask", "chat_memory", "initiative",
                       "vision", "web", "persona", "wikipedia"]
        assert [spec.key for spec in group_specs("persona")] == [
            "persona", "answer_rules", "analysis_persona", "analysis_format",
            "simple_persona", "simple_rules"]


@pytest.mark.unit
class TestSettingsServiceGroups:
    async def test_group_inherits_global_value(self):
        service, _, targets = _service()
        assert service.get("openai_model", GROUP) == "env-model"
        assert not service.is_overridden("openai_model", GROUP)
        await service.set("openai_model", "global-model")
        # Without an override the group follows the global value
        assert service.get("openai_model", GROUP) == "global-model"
        assert service.group_overrides(GROUP) == {}

    async def test_override_does_not_touch_global(self):
        service, repo, targets = _service()
        assert await service.set("openai_model", "group-model", chat_id=GROUP) == "group-model"
        assert service.get("openai_model", GROUP) == "group-model"
        assert service.get("openai_model", OTHER) == "env-model"
        assert targets.openai_client.get_model() == "env-model"
        assert repo.data == {(GROUP, "openai_model"): "group-model"}
        assert service.group_overrides(GROUP) == {"openai_model": "group-model"}
        assert service.group_overrides(None) == {}

    async def test_describe_for_group(self):
        service, _, _ = _service()
        await service.set("max_tokens", 8000, chat_id=GROUP)
        info = service.describe("max_tokens", GROUP)
        assert info["scope"] == "group" and info["overridden"] is True
        assert info["display"] == "8000" and info["default_display"] == "4000"
        current = [o["value"] for o in info["options"] if o["current"]]
        assert current == [8000]
        assert service.describe("max_tokens")["scope"] == "global"

    async def test_not_per_group_and_invalid_values_are_rejected(self):
        service, repo, _ = _service()
        with pytest.raises(ValueError, match="общая"):
            await service.set("collection_enabled", False, chat_id=GROUP)
        with pytest.raises(ValueError):
            await service.set("temperature", 5, chat_id=GROUP)
        with pytest.raises(ValueError):
            await service.set("reasoning_effort", "extreme", chat_id=GROUP)
        assert repo.data == {}

    async def test_without_group_repository_groups_are_unavailable(self):
        service = SettingsService(FakeConfigRepo(), _targets())
        with pytest.raises(ValueError, match="недоступны"):
            await service.set("max_tokens", 100, chat_id=GROUP)
        assert service.get("max_tokens", GROUP) == 4000
        assert await service.reset_group(GROUP) == 0

    async def test_toggle_and_option(self):
        service, repo, targets = _service()
        assert await service.toggle("vision_enabled", chat_id=GROUP) is False
        assert targets.openai_client.vision_enabled is True
        assert repo.data[(GROUP, "vision_enabled")] == "false"
        await service.set_option("reasoning_effort", 1, chat_id=GROUP)  # "none"
        assert service.get("reasoning_effort", GROUP) == "none"

    async def test_reset_one_and_all(self):
        service, repo, _ = _service()
        await service.set("max_tokens", 100, chat_id=GROUP)
        await service.set("persona", "Пират", chat_id=GROUP)
        assert await service.reset("max_tokens", chat_id=GROUP) == 4000
        assert service.overridden_keys(GROUP) == ["persona"]
        assert await service.reset_group(GROUP) == 1
        assert service.overridden_keys(GROUP) == []
        assert repo.data == {}

    async def test_load_all_reads_saved_overrides(self):
        rows = [
            (GROUP, "max_tokens", "123"),
            (GROUP, "web_search_enabled", "true"),
            (GROUP, "collection_enabled", "false"),  # not per-group
            (GROUP, "temperature", "abc"),  # invalid
            (GROUP, "unknown_key", "1"),
        ]
        service, _, _ = _service(rows)
        await service.load_all()
        assert service.group_overrides(GROUP) == {"max_tokens": 123, "web_search_enabled": True}

    async def test_move_group(self):
        service, repo, _ = _service()
        await service.set("max_tokens", 100, chat_id=GROUP)
        await service.set("persona", "Новая", chat_id=OTHER)
        await service.move_group(GROUP, OTHER)
        assert service.group_overrides(GROUP) == {}
        assert service.group_overrides(OTHER) == {"max_tokens": 100, "persona": "Новая"}
        assert repo.data == {(OTHER, "max_tokens"): "100", (OTHER, "persona"): "Новая"}


@pytest.mark.unit
class TestGroupSettingsRepository:
    async def test_crud_and_restart(self, tmp_path):
        path = str(tmp_path / "groups.db")
        connection = DatabaseConnection(path)
        await connection.init_db()
        repo = GroupSettingsRepository(connection)
        await repo.set(GROUP, "max_tokens", "100")
        await repo.set(GROUP, "max_tokens", "200")
        await repo.set(GROUP, "persona", "Пират")
        await repo.set(OTHER, "persona", "Своя")
        assert sorted(await repo.get_all()) == sorted([
            (GROUP, "max_tokens", "200"), (GROUP, "persona", "Пират"), (OTHER, "persona", "Своя"),
        ])
        await repo.delete(GROUP, "max_tokens")
        # The value already saved for the new id wins
        await repo.move_chat(GROUP, OTHER)
        assert await repo.get_all() == [(OTHER, "persona", "Своя")]
        assert await repo.delete_chat(OTHER) == 1
        await repo.set(GROUP, "temperature", "1.1")
        await connection.close()

        # Values survive a restart and are applied by SettingsService
        connection = DatabaseConnection(path)
        await connection.init_db()
        service = SettingsService(FakeConfigRepo(), _targets(),
                                  group_repository=GroupSettingsRepository(connection))
        await service.load_all()
        assert service.get("temperature", GROUP) == 1.1
        await connection.close()


# ---------------------------------------------------------------------- #
# OpenAI client                                                          #
# ---------------------------------------------------------------------- #

def _client(**kwargs) -> OpenAIClient:
    client = OpenAIClient(api_key="k", model="global-model", classifier_model="global-cls",
                          vision_model="global-vision", **kwargs)
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = "ответ"
    response.choices[0].message.annotations = None
    response.choices[0].finish_reason = "stop"
    response.usage.total_tokens = 1
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=response)
    return client


def _messages(count=1):
    return [
        MessageModel(message_id=i, chat_id=GROUP, user_id=1, username="u", text=f"m{i}",
                     timestamp=datetime(2024, 1, 1, 10, i))
        for i in range(count)
    ]


GROUP_OVERRIDES = {
    "openai_model": "group-model",
    "max_tokens": 111,
    "temperature": 1.2,
    "reasoning_effort": "low",
    "persona": "Ты - пират",
    "analysis_persona": "Ты - летописец",
    "inline_max_tokens": 222,
    "inline_temperature": 0.3,
    "inline_reasoning_effort": "default",
    "classifier_model": "group-cls",
    "inline_context_messages": 2,
}


@pytest.mark.unit
class TestClientOverrides:
    def test_effective_normalizes_and_ignores_unknown(self):
        client = _client(reasoning_effort="high")
        s = client.effective({"inline_reasoning_effort": "default", "persona": " ",
                              "openai_api_key": "x", "storage_period_hours": 1})
        assert s.inline_reasoning_effort is None
        assert s.persona == DEFAULT_PERSONA
        assert s.reasoning_effort == "high" and s.model == "global-model"
        assert not hasattr(s, "openai_api_key")

    async def test_analysis_uses_group_settings(self):
        client = _client()
        await client.analyze_messages(_messages(), overrides=GROUP_OVERRIDES)
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["model"] == "group-model"
        assert kwargs["max_tokens"] == 111 and kwargs["temperature"] == 1.2
        assert kwargs["extra_body"]["reasoning"] == {"effort": "low"}
        system = kwargs["messages"][0]["content"]
        assert "Ты - летописец" in system and "Ты - пират" not in system

    def test_simple_persona_resolution(self):
        client = _client()
        # Nothing set: the main persona
        assert client.effective().simple_persona == DEFAULT_PERSONA
        assert client.effective({"persona": "Пират"}).simple_persona == "Пират"
        client.set_simple_persona("Справочник")
        assert client.effective().simple_persona == "Справочник"
        # The scope's own main persona beats the global persona of general questions
        assert client.effective({"persona": "Пират"}).simple_persona == "Пират"
        assert client.effective({"persona": "Пират", "simple_persona": "Свой"}).simple_persona == "Свой"
        # An empty own value means "as the main persona" of the scope
        assert client.effective({"simple_persona": ""}).simple_persona == DEFAULT_PERSONA

    def test_analysis_persona_default_and_override(self):
        client = _client()
        assert client.effective().analysis_persona == DEFAULT_ANALYSIS_PERSONA
        assert client.effective({"persona": "Пират"}).analysis_persona == DEFAULT_ANALYSIS_PERSONA
        assert client.effective({"analysis_persona": " "}).analysis_persona == DEFAULT_ANALYSIS_PERSONA
        assert client.effective({"analysis_persona": "Летописец"}).analysis_persona == "Летописец"

    async def test_analysis_without_overrides_is_unchanged(self):
        client = _client()
        await client.analyze_messages(_messages())
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["model"] == "global-model" and kwargs["max_tokens"] == 4000
        assert "extra_body" not in kwargs

    async def test_answer_with_context_uses_group_settings(self):
        client = _client(inline_reasoning_effort="high")
        answer = await client.answer_question(
            "что тут было?", _messages(5), reply_context="u: m4",
            reply_timestamp=datetime(2024, 1, 1, 10, 4), overrides=GROUP_OVERRIDES,
        )
        assert answer == "ответ"
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["model"] == "group-model"
        assert kwargs["max_tokens"] == 222 and kwargs["temperature"] == 0.3
        # "default" for the group means: do not send reasoning at all
        assert "extra_body" not in kwargs
        prompt = kwargs["messages"][1]["content"]
        # Context of 2 messages before the quote
        assert "m2" in prompt and "m1" not in prompt

    async def test_classifier_and_simple_answer_use_group_settings(self):
        client = _client()
        create = client.client.chat.completions.create
        general = MagicMock()
        general.choices = [MagicMock()]
        general.choices[0].message.content = "GENERAL"
        create.side_effect = [general, create.return_value]
        overrides = {**GROUP_OVERRIDES, "web_search_enabled": True, "web_search_max_results": 7}
        await client.answer_question("сколько будет 2+2?", [], overrides=overrides)
        classifier_call, answer_call = create.call_args_list
        assert classifier_call.kwargs["model"] == "group-cls"
        assert answer_call.kwargs["model"] == "group-model"
        tool = answer_call.kwargs["extra_body"]["tools"][0]
        assert tool["parameters"]["max_results"] == 7
        assert "Ты - пират" in answer_call.kwargs["messages"][0]["content"]

    async def test_vision_overrides(self):
        client = _client()
        await client.describe_image(b"img", overrides={"vision_model": "group-vision",
                                                       "vision_max_tokens": 50})
        kwargs = client.client.chat.completions.create.call_args.kwargs
        assert kwargs["model"] == "group-vision" and kwargs["max_tokens"] == 50
        from openai_client.client import OpenAIClientError
        with pytest.raises(OpenAIClientError):
            await client.describe_image(b"img", overrides={"vision_enabled": False})

    async def test_own_connection_uses_its_own_client(self):
        client = _client(providers=["global-provider"])
        scope_api = MagicMock()
        scope_api.chat.completions.create = AsyncMock(
            return_value=client.client.chat.completions.create.return_value
        )
        built = []

        def build(api_key, base_url):
            built.append((api_key, base_url))
            return scope_api

        client._build_client = build
        overrides = {"openai_api_key": "sk-group", "openai_base_url": "https://example.com/v1",
                     "openrouter_providers": ["group-provider"]}
        await client.answer_question_simple("вопрос", overrides=overrides)
        await client.describe_image(b"img", overrides=overrides)
        # One cached client for the connection, the global one is not used
        assert built == [("sk-group", "https://example.com/v1")]
        client.client.chat.completions.create.assert_not_awaited()
        answer_call, vision_call = scope_api.chat.completions.create.call_args_list
        assert answer_call.kwargs["extra_body"]["provider"] == {"only": ["group-provider"]}
        # Provider routing belongs to the main model only
        assert "extra_body" not in vision_call.kwargs

    async def test_connection_override_parts(self):
        client = _client(base_url="https://openrouter.ai/api/v1", providers=["global-provider"])
        built = []
        client._build_client = lambda key, url: built.append((key, url)) or client.client
        # Only the key differs: the global base URL is kept
        await client.analyze_messages(_messages(), overrides={"openai_api_key": "sk-group"})
        # "" = the standard OpenAI endpoint; an empty providers list = no routing
        await client.analyze_messages(_messages(), overrides={"openai_base_url": "",
                                                               "openrouter_providers": []})
        assert built == [("sk-group", "https://openrouter.ai/api/v1"), ("k", None)]
        first, second = client.client.chat.completions.create.call_args_list
        assert first.kwargs["extra_body"]["provider"] == {"only": ["global-provider"]}
        assert "extra_body" not in second.kwargs

    async def test_same_connection_uses_the_global_client(self):
        client = _client()
        client._build_client = MagicMock()
        await client.answer_question_simple("вопрос", overrides={"openai_api_key": "k",
                                                                  "openai_model": "m"})
        client._build_client.assert_not_called()
        assert client.client.chat.completions.create.call_args.kwargs["model"] == "m"


# ---------------------------------------------------------------------- #
# Analysis service                                                       #
# ---------------------------------------------------------------------- #

def _analysis_service(overrides_by_chat):
    openai_client = MagicMock()
    openai_client.bot_user_id = None
    openai_client.get_inline_context_messages.return_value = 10
    openai_client.analyze_messages = AsyncMock(return_value="анализ")
    openai_client.answer_question = AsyncMock(return_value="ответ")
    repo = MagicMock()
    repo.get_by_period = AsyncMock(return_value=_messages(3))
    repo.get_context_messages = AsyncMock(return_value=[])
    repo.get_authors = AsyncMock(return_value={})
    cache = MagicMock()
    cache.get = AsyncMock(return_value=None)
    cache.set = AsyncMock()
    debounce = MagicMock()
    debounce.can_execute = AsyncMock(return_value=(True, 0))
    debounce.mark_executed = AsyncMock()
    service = AnalysisService(
        message_repository=repo, openai_client=openai_client, cache_manager=cache,
        debounce_manager=debounce, debounce_interval_seconds=300, cache_ttl_minutes=60,
        analysis_period_hours=24, inline_debounce_seconds=3600,
    )
    service.group_overrides_provider = lambda chat_id: overrides_by_chat.get(chat_id, {})
    return service


@pytest.mark.unit
class TestAnalysisServiceOverrides:
    async def test_analysis_passes_group_overrides(self):
        service = _analysis_service({GROUP: {"openai_model": "group-model"}})
        await service.analyze_messages_with_debounce(
            hours=6, chat_id=GROUP, user_id=1, operation_type="t", bypass_debounce=True,
        )
        kwargs = service.openai_client.analyze_messages.await_args.kwargs
        assert kwargs["overrides"] == {"openai_model": "group-model"}

    async def test_all_chats_analysis_has_no_overrides(self):
        service = _analysis_service({GROUP: {"openai_model": "group-model"}})
        await service.analyze_messages_with_debounce(
            hours=6, chat_id=0, user_id=1, operation_type="t", bypass_debounce=True,
        )
        assert "overrides" not in service.openai_client.analyze_messages.await_args.kwargs

    def test_cache_key_depends_on_model_settings_only(self):
        service = _analysis_service({})
        messages = _messages(2)
        plain = service._generate_cache_key(messages)
        assert service._generate_cache_key(messages, overrides={"inline_debounce_seconds": 5}) == plain
        assert service._generate_cache_key(messages, overrides={"openai_model": "x"}) != plain
        assert service._generate_cache_key(messages, overrides={"analysis_persona": "a"}) != \
            service._generate_cache_key(messages, overrides={"analysis_persona": "b"})
        # The main persona is not used by the analysis
        assert service._generate_cache_key(messages, overrides={"persona": "a"}) == plain

    async def test_answer_uses_group_debounce_and_context(self):
        service = _analysis_service({GROUP: {"inline_debounce_seconds": 15,
                                             "inline_context_messages": 3}})
        await service.answer_question_with_debounce(question="q", chat_id=GROUP, user_id=7)
        assert service.debounce_manager.can_execute.await_args.kwargs["interval_seconds"] == 15
        service.message_repository.get_context_messages.assert_awaited_once_with(
            chat_id=GROUP, around=None, count=3
        )
        kwargs = service.openai_client.answer_question.await_args.kwargs
        assert kwargs["overrides"]["inline_context_messages"] == 3

    async def test_other_group_uses_global_values(self):
        service = _analysis_service({GROUP: {"inline_debounce_seconds": 15}})
        await service.answer_question_with_debounce(question="q", chat_id=OTHER, user_id=7)
        assert service.debounce_manager.can_execute.await_args.kwargs["interval_seconds"] == 3600
        assert "overrides" not in service.openai_client.answer_question.await_args.kwargs

    def test_broken_provider_falls_back_to_global(self):
        service = _analysis_service({})
        service.group_overrides_provider = MagicMock(side_effect=RuntimeError("boom"))
        assert service.group_overrides(GROUP) == {}

    def test_default_period(self):
        service = _analysis_service({GROUP: {"analysis_period_hours": 3}})
        config = SimpleNamespace(analysis_period_hours=12)
        assert _default_period(service, config, GROUP) == 3
        assert _default_period(service, config, OTHER) == 24
        assert _default_period(service, config, None) == 12
        assert _default_period(AsyncMock(), config, GROUP) == 12


@pytest.mark.unit
class TestMigrationMovesSettings:
    async def test_settings_follow_new_chat_id(self):
        service, _, _ = _service()
        await service.set("max_tokens", 100, chat_id=GROUP)
        message = MagicMock()
        message.migrate_to_chat_id = OTHER
        message.chat.id = GROUP
        message.chat.title = "Группа"
        admin_service = AsyncMock()
        await on_group_migrated(message, admin_service, service)
        admin_service.migrate_group.assert_awaited_once_with(GROUP, OTHER, "Группа")
        assert service.group_overrides(OTHER) == {"max_tokens": 100}
        assert service.group_overrides(GROUP) == {}


# ---------------------------------------------------------------------- #
# Ephemeral group panel                                                  #
# ---------------------------------------------------------------------- #

def _buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


@pytest.mark.unit
class TestGroupPanelSettings:
    @pytest.fixture
    def settings(self):
        return SettingsService(FakeConfigRepo(), _targets(), group_repository=FakeGroupRepo())

    async def _press(self, deps, settings, data):
        callback = _callback(data)
        callback.bot = deps.bot
        handler = None
        router = gp.create_group_panel_router(SimpleNamespace(admin_id=deps.config.admin_id))
        for h in router.callback_query.handlers:
            if h.callback.__name__ == "on_group_panel":
                handler = h.callback
        await handler(callback, deps.bot, deps.admin_service, deps.message_service,
                      AsyncMock(), deps.config, settings)
        kwargs = deps.bot.edit_ephemeral_message_text.await_args.kwargs
        return callback, kwargs["text"], kwargs["reply_markup"]

    async def test_home_has_settings_button(self, deps, settings):
        await settings.set("max_tokens", 100, chat_id=GP_GROUP_ID)
        _, _, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:h")
        button = next(b for b in _buttons(markup) if b.text.startswith("🎛️"))
        assert button.text == "🎛️ Настройки группы · 1"
        assert button.callback_data == f"gp:{GP_GROUP_ID}:st"

    async def test_settings_home_lists_sections_and_overrides(self, deps, settings):
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:st")
        assert "Своих настроек нет" in text
        texts = [b.text for b in _buttons(markup)]
        assert "🧠 Модели" in texts and "🔌 Подключение" in texts and "🗄️ Данные" not in texts
        assert "♻️ Сбросить все" not in texts

        await settings.set("openai_model", "group-model", chat_id=GP_GROUP_ID)
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:st")
        assert "Основная модель: <code>group-model</code>" in text
        assert "🧠 Модели · 1" in [b.text for b in _buttons(markup)]

    async def test_card_options_link_and_reset(self, deps, settings):
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sk:max_tokens")
        assert "(как в глобальных)" in text
        buttons = _buttons(markup)
        current = next(b for b in buttons if b.text == "4000")
        assert current.disabled is not None and current.callback_data is None
        link = next(b for b in buttons if b.url)
        assert link.url == f"https://t.me/test_bot?start=gs_{GP_GROUP_ID}_max_tokens"
        assert len(next(b for b in buttons if b.text == "8000").callback_data) <= 64

        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:so:max_tokens:2")
        assert settings.get("max_tokens", GP_GROUP_ID) == 8000
        assert settings.get("max_tokens") == 4000
        assert "Глобально: <code>4000</code>" in text and "Сохранено" in text

        _, text, _ = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sr:max_tokens")
        assert not settings.is_overridden("max_tokens", GP_GROUP_ID)

    async def test_toggle_bool_in_section(self, deps, settings):
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:ss:vision")
        assert any(b.text == "✅ Распознавание" for b in _buttons(markup))
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sb:vision_enabled")
        assert settings.get("vision_enabled", GP_GROUP_ID) is False
        assert settings.get("vision_enabled") is True
        assert any(b.text == "❌ Распознавание" for b in _buttons(markup))

    async def test_persona_section_opens_card(self, deps, settings):
        await settings.set("persona", "Ты - <пират>", chat_id=GP_GROUP_ID)
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:ss:persona")
        assert "Для анализа" in text and "Для общих вопросов" in text
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sk:persona")
        assert "своя для группы" in text and "&lt;пират&gt;" in text
        back = next(b for b in _buttons(markup) if b.text == "⬅️ Назад")
        assert back.callback_data == f"gp:{GP_GROUP_ID}:ss:persona"
        _, text, _ = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sk:simple_persona")
        assert "как основная" in text and "blockquote" not in text

    async def test_prompt_text_card_shows_global_text(self, deps, settings):
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sk:answer_rules")
        assert "📄 Глобальный текст" not in [b.text for b in _buttons(markup)]
        await settings.set("answer_rules", "Отвечай одним словом", chat_id=GP_GROUP_ID)
        _, text, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sk:answer_rules")
        assert "Отвечай одним словом" in text
        show = next(b for b in _buttons(markup) if b.text == "📄 Глобальный текст")
        assert show.callback_data == f"gp:{GP_GROUP_ID}:sd:answer_rules"
        _, text, markup = await self._press(deps, settings, show.callback_data)
        assert "Глобальный текст (" in text and "Отвечай одним словом" not in text
        assert "ДЛИНА" in text
        back = next(b for b in _buttons(markup) if b.text == "📄 Показать текущий")
        assert back.callback_data == f"gp:{GP_GROUP_ID}:sk:answer_rules"

    async def test_reset_all_needs_confirmation(self, deps, settings):
        await settings.set("max_tokens", 100, chat_id=GP_GROUP_ID)
        _, text, _ = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sa")
        assert "Своих значений: 1" in text
        assert settings.is_overridden("max_tokens", GP_GROUP_ID)
        _, text, _ = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:sy")
        assert settings.overridden_keys(GP_GROUP_ID) == []
        assert "Сброшено настроек: 1" in text

    async def test_global_only_setting_is_ignored(self, deps, settings):
        callback = _callback(f"gp:{GP_GROUP_ID}:sb:collection_enabled")
        callback.bot = deps.bot
        router = gp.create_group_panel_router(SimpleNamespace(admin_id=deps.config.admin_id))
        handler = next(h.callback for h in router.callback_query.handlers
                       if h.callback.__name__ == "on_group_panel")
        await handler(callback, deps.bot, deps.admin_service, deps.message_service,
                      AsyncMock(), deps.config, settings)
        assert settings.group_overrides(GP_GROUP_ID) == {}
        deps.bot.edit_ephemeral_message_text.assert_not_awaited()

    async def test_analysis_period_of_group_is_marked(self, deps, settings):
        await settings.set("analysis_period_hours", 12, chat_id=GP_GROUP_ID)
        _, _, markup = await self._press(deps, settings, f"gp:{GP_GROUP_ID}:an")
        styles = {b.text: b.style for b in markup.inline_keyboard[0]}
        assert styles["12 ч"] == "primary" and styles["6 ч"] is None


# ---------------------------------------------------------------------- #
# Private panel                                                          #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestPanelGroupSettings:
    async def test_edit_group_setting_from_group_card(self, env):
        env.settings.group_repository = FakeGroupRepo()
        message = await open_panel(env)
        groups = await click_on(env, message, "👥 Группы")
        group = await click_on(env, groups, "✅ Тестовая группа")
        assert "Свои настройки: нет" in group.text
        home = await click_on(env, group, "🎛️ Настройки группы")
        assert "Своих настроек нет" in home.text
        texts = [b.text for b in all_buttons(home)]
        assert "🧠 Модели" in texts and "🔌 Подключение" in texts and "🗄️ Данные" not in texts

        section = await click_on(env, home, "📝 Анализ")
        assert "Тестовая группа" in section.text and "своё значение группы" in section.text
        setting = await click_on(env, section, "max_tokens: 4000")
        assert "(как в глобальных)" in setting.text
        updated = await click_on(env, setting, "8000")
        assert env.settings.get("max_tokens", PANEL_GROUP_ID) == 8000
        assert env.targets.openai_client.get_max_tokens() == 4000
        assert "Глобально: <code>4000</code>" in updated.text

        prompt = await click_on(env, updated, "✏️ Ввести значение")
        assert "Группа «Тестовая группа»" in prompt.text
        env.mm.reset_history()
        await env.client.send("3000")
        assert env.settings.get("max_tokens", PANEL_GROUP_ID) == 3000
        assert "max_tokens" not in env.repo.data

        setting = env.mm.last_message()
        setting = await click_on(env, setting, "↩️ Как в глобальных")
        assert not env.settings.is_overridden("max_tokens", PANEL_GROUP_ID)

        section = await click_on(env, setting, "⬅️ Назад")
        home = await click_on(env, section, "⬅️ Настройки группы")
        assert "Настройки группы «Тестовая группа»" in home.text

    async def test_group_persona_and_reset_all(self, env):
        env.settings.group_repository = FakeGroupRepo()
        await env.settings.set("max_tokens", 100, chat_id=PANEL_GROUP_ID)
        message = await open_panel(env)
        groups = await click_on(env, message, "👥 Группы")
        group = await click_on(env, groups, "✅ Тестовая группа")
        assert "Свои настройки: 1" in group.text
        home = await click_on(env, group, "🎛️ Настройки группы")
        section = await click_on(env, home, "🎭 Персона")
        persona = await click_on(env, section, "Для анализа")
        assert "как в глобальных" in persona.text
        await click_on(env, persona, "✏️ Изменить")
        env.mm.reset_history()
        await env.client.send("Ты - летописец")
        persona = env.mm.last_message()
        assert "своя для группы" in persona.text
        assert env.settings.get("analysis_persona", PANEL_GROUP_ID) == "Ты - летописец"
        assert env.targets.openai_client.get_analysis_persona() == DEFAULT_ANALYSIS_PERSONA

        section = await click_on(env, persona, "⬅️ Назад")
        persona = await click_on(env, section, "Основная")
        await click_on(env, persona, "✏️ Изменить")
        env.mm.reset_history()
        await env.client.send("Ты - пират")
        persona = env.mm.last_message()
        assert env.settings.get("persona", PANEL_GROUP_ID) == "Ты - пират"
        assert env.targets.openai_client.get_persona() == DEFAULT_PERSONA

        section = await click_on(env, persona, "⬅️ Назад")
        home = await click_on(env, section, "⬅️ Настройки группы")
        confirm = await click_on(env, home, "♻️ Сбросить все")
        home = await click_on(env, confirm, "♻️ Да, сбросить")
        assert env.settings.overridden_keys(PANEL_GROUP_ID) == []
        assert "Сброшено настроек: 3" in home.text

        group = await click_on(env, home, "⬅️ К группе")
        groups = await click_on(env, group, "⬅️ Группы")
        main = await click_on(env, groups, "⬅️ В меню")
        section = await click_on(env, main, "📝 Анализ")
        # The main menu edits global settings again
        assert "задано в панели" in section.text

    async def test_deep_link_opens_group_setting_input(self, env):
        env.settings.group_repository = FakeGroupRepo()
        env.mm.reset_history()
        await env.client.send(f"/start gs_{PANEL_GROUP_ID}_openai_model")
        prompt = env.mm.last_message()
        assert "Основная модель" in prompt.text and "Группа «Тестовая группа»" in prompt.text
        env.mm.reset_history()
        await env.client.send("group-model")
        assert env.settings.get("openai_model", PANEL_GROUP_ID) == "group-model"
        assert env.targets.openai_client.get_model() == "env-model"
        setting = env.mm.last_message()
        assert "Глобально: <code>env-model</code>" in setting.text

    async def test_deep_link_for_global_only_setting_opens_main(self, env):
        env.mm.reset_history()
        await env.client.send(f"/start gs_{PANEL_GROUP_ID}_storage_period_hours")
        assert "Панель управления" in env.mm.last_message().text


# ---------------------------------------------------------------------- #
# Mini App                                                               #
# ---------------------------------------------------------------------- #

def _web_settings(app_env) -> SettingsService:
    settings = app_env.client.server.app[server.DEPS]["settings_service"]
    settings.group_repository = FakeGroupRepo()
    return settings


@pytest.mark.unit
class TestWebappGroupSettings:
    async def test_get_and_set(self, app_env):
        settings = _web_settings(app_env)
        client = app_env.client
        response = await client.get(f"/api/groups/{WEB_GROUP_ID}/settings", headers=auth())
        assert response.status == 200
        data = await response.json()
        assert [s["id"] for s in data["sections"]] == [s.id for s in group_sections()]
        keys = {i["key"] for s in data["sections"] for i in s["settings"]}
        assert "openai_api_key" in keys and "persona" in keys
        assert "collection_enabled" not in keys
        assert data["overridden"] == 0

        response = await client.post(f"/api/groups/{WEB_GROUP_ID}/settings/max_tokens",
                                      json={"value": 777}, headers=auth())
        assert response.status == 200
        info = await response.json()
        assert info["scope"] == "group" and info["value"] == 777 and info["default_display"] == "4000"
        assert settings.get("max_tokens", WEB_GROUP_ID) == 777
        assert app_env.targets.openai_client.get_max_tokens() == 4000

        groups = await (await client.get("/api/groups", headers=auth())).json()
        assert groups[0]["overridden"] == 1

        response = await client.post(f"/api/groups/{WEB_GROUP_ID}/settings/max_tokens/reset",
                                     json={}, headers=auth())
        assert (await response.json())["overridden"] is False

    async def test_validation(self, app_env):
        _web_settings(app_env)
        client = app_env.client
        assert (await client.post(f"/api/groups/{WEB_GROUP_ID}/settings/collection_enabled",
                                  json={"value": False}, headers=auth())).status == 404
        assert (await client.post(f"/api/groups/{WEB_GROUP_ID}/settings/temperature",
                                  json={"value": 9}, headers=auth())).status == 400
        assert (await client.post("/api/groups/abc/settings/temperature",
                                  json={"value": 1}, headers=auth())).status == 400
        app_env.admin_service.get_group.return_value = None
        assert (await client.get(f"/api/groups/{WEB_GROUP_ID}/settings", headers=auth())).status == 404

    async def test_reset_all_needs_confirm(self, app_env):
        settings = _web_settings(app_env)
        await settings.set("persona", "Пират", chat_id=WEB_GROUP_ID)
        client = app_env.client
        url = f"/api/groups/{WEB_GROUP_ID}/settings_reset"
        assert (await client.post(url, json={}, headers=auth())).status == 400
        assert settings.is_overridden("persona", WEB_GROUP_ID)
        response = await client.post(url, json={"confirm": True}, headers=auth())
        assert response.status == 200 and (await response.json())["overridden"] == 0
        assert settings.overridden_keys(WEB_GROUP_ID) == []
