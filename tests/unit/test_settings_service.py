"""Unit tests for the runtime settings registry and SettingsService."""
from types import SimpleNamespace

import pytest

from openai_client.client import OpenAIClient
from openai_client.prompts import DEFAULT_PERSONA
from services.settings_service import (
    SECTIONS_BY_ID, SETTINGS, SETTINGS_BY_KEY, SettingsService, SettingsTargets,
    coerce, display_value, from_db, get_spec, to_db,
)


class FakeConfigRepo:
    """In-memory replacement of ConfigRepository."""

    def __init__(self, data=None, fail_set=False):
        self.data = dict(data or {})
        self.fail_set = fail_set

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value):
        if self.fail_set:
            raise RuntimeError("db is down")
        self.data[key] = value

    async def delete(self, key):
        self.data.pop(key, None)


def _targets():
    client = OpenAIClient(
        api_key="sk-env-key-1234567890",
        base_url="https://openrouter.ai/api/v1",
        model="env-model",
        reasoning_effort="high",
        inline_reasoning_effort=None,
        providers=["deepinfra"],
        temperature=0.7,
    )
    config = SimpleNamespace(
        analysis_period_hours=24,
        collection_enabled=True,
        guest_mode_enabled=False,
        guest_debounce_seconds=60,
    )
    return SettingsTargets(
        openai_client=client,
        analysis_service=SimpleNamespace(inline_debounce_seconds=3600, analysis_period_hours=24),
        message_service=SimpleNamespace(storage_period_hours=168),
        config=config,
    )


def _service(data=None, **kwargs):
    repo = FakeConfigRepo(data, **kwargs)
    return SettingsService(repo, _targets()), repo


@pytest.mark.unit
class TestRegistry:
    def test_keys_unique_and_sections_known(self):
        assert len(SETTINGS_BY_KEY) == len(SETTINGS)
        for spec in SETTINGS:
            assert spec.section in SECTIONS_BY_ID, spec.key

    def test_every_getter_works(self):
        targets = _targets()
        for spec in SETTINGS:
            spec.getter(targets)

    def test_keys_match_legacy_db_keys(self):
        """Values saved by the old /set_* commands must keep loading."""
        legacy = {
            "openai_model", "classifier_model", "vision_model", "vision_enabled",
            "openai_api_key", "openai_base_url", "max_tokens", "inline_max_tokens",
            "vision_max_tokens", "inline_context_messages", "reasoning_effort",
            "inline_reasoning_effort", "temperature", "openrouter_providers",
            "inline_temperature", "persona", "inline_debounce_seconds",
            "guest_mode_enabled", "guest_debounce_seconds", "web_search_enabled",
            "web_search_engine", "web_search_max_results", "web_search_max_total_results",
            "web_search_context_size", "storage_period_hours", "analysis_period_hours",
            "collection_enabled",
        }
        assert legacy <= set(SETTINGS_BY_KEY)


@pytest.mark.unit
class TestCoerce:
    @pytest.mark.parametrize("raw,expected", [("4000", 4000), (" 12 ", 12), (8.0, 8)])
    def test_int(self, raw, expected):
        assert coerce(get_spec("max_tokens"), raw) == expected

    @pytest.mark.parametrize("raw", ["abc", "0", "-5", "1.5", True])
    def test_int_invalid(self, raw):
        with pytest.raises(ValueError):
            coerce(get_spec("max_tokens"), raw)

    def test_int_max(self):
        with pytest.raises(ValueError, match="Максимум"):
            coerce(get_spec("web_search_max_results"), "26")

    @pytest.mark.parametrize("raw,expected", [("0,9", 0.9), ("1.2", 1.2), (0, 0.0)])
    def test_float(self, raw, expected):
        assert coerce(get_spec("temperature"), raw) == expected

    @pytest.mark.parametrize("raw", ["2.5", "-0.1", "warm"])
    def test_float_invalid(self, raw):
        with pytest.raises(ValueError):
            coerce(get_spec("temperature"), raw)

    def test_choice(self):
        assert coerce(get_spec("web_search_context_size"), " LOW ") == "low"
        with pytest.raises(ValueError, match="Допустимые"):
            coerce(get_spec("web_search_context_size"), "huge")

    def test_web_search_engine_presets_and_custom(self):
        spec = get_spec("web_search_engine")
        assert "perplexity" in spec.presets
        assert coerce(spec, " Perplexity ") == "perplexity"
        assert coerce(spec, "my-engine") == "my-engine"
        with pytest.raises(ValueError, match="имя движка"):
            coerce(spec, "two words")

    @pytest.mark.parametrize("raw,expected", [("вкл", True), ("off", False), (True, True)])
    def test_bool(self, raw, expected):
        assert coerce(get_spec("vision_enabled"), raw) is expected

    def test_url(self):
        spec = get_spec("openai_base_url")
        assert coerce(spec, "https://openrouter.ai/api/v1/") == "https://openrouter.ai/api/v1"
        assert coerce(spec, "-") == ""
        with pytest.raises(ValueError):
            coerce(spec, "openrouter.ai")

    def test_list(self):
        spec = get_spec("openrouter_providers")
        assert coerce(spec, "deepinfra, together deepinfra") == ["deepinfra", "together"]
        assert coerce(spec, "default") == []

    def test_model_name_without_spaces(self):
        with pytest.raises(ValueError):
            coerce(get_spec("openai_model"), "gpt 4o")
        with pytest.raises(ValueError):
            coerce(get_spec("openai_model"), "   ")

    def test_persona_length(self):
        spec = get_spec("persona")
        assert coerce(spec, "  Ты - дед\nворчливый ") == "Ты - дед\nворчливый"
        with pytest.raises(ValueError, match="Слишком длинно"):
            coerce(spec, "а" * (OpenAIClient.MAX_PERSONA_LENGTH + 1))


@pytest.mark.unit
class TestSerialization:
    def test_roundtrip(self):
        cases = {
            "vision_enabled": False,
            "max_tokens": 3000,
            "temperature": 1.1,
            "reasoning_effort": "default",
            "openrouter_providers": ["a", "b"],
            "openai_base_url": "",
        }
        for key, value in cases.items():
            spec = get_spec(key)
            assert from_db(spec, to_db(spec, value)) == value, key

    def test_display(self):
        assert display_value(get_spec("vision_enabled"), True) == "вкл"
        assert display_value(get_spec("openai_api_key"), "sk-or-v1-abcdefgh1234") == "sk-or-v1…1234"
        assert display_value(get_spec("openrouter_providers"), []) == "без ограничений"
        assert display_value(get_spec("openai_base_url"), "") == "стандартный OpenAI"
        assert display_value(get_spec("inline_debounce_seconds"), 60) == "60 сек"
        assert display_value(get_spec("temperature"), 0.70) == "0.7"


@pytest.mark.unit
class TestLoadAll:
    async def test_applies_saved_values(self):
        service, _ = _service({
            "openai_model": "saved-model",
            "max_tokens": "8000",
            "temperature": "1.3",
            "reasoning_effort": "default",
            "vision_enabled": "false",
            "openrouter_providers": "",
            "openai_base_url": "",
            "storage_period_hours": "72",
            "analysis_period_hours": "12",
            "collection_enabled": "false",
            "guest_mode_enabled": "true",
            "inline_debounce_seconds": "120",
            "persona": "Ты - тест",
        })
        await service.load_all()
        t = service.targets
        assert t.openai_client.get_model() == "saved-model"
        assert t.openai_client.get_max_tokens() == 8000
        assert t.openai_client.get_temperature() == 1.3
        assert t.openai_client.get_reasoning_effort() is None
        assert t.openai_client.vision_enabled is False
        assert t.openai_client.get_providers() == []
        assert t.openai_client.get_base_url() == "default"
        assert t.message_service.storage_period_hours == 72
        assert t.config.analysis_period_hours == 12
        assert t.analysis_service.analysis_period_hours == 12
        assert t.config.collection_enabled is False
        assert t.config.guest_mode_enabled is True
        assert t.analysis_service.inline_debounce_seconds == 120
        assert t.openai_client.get_persona() == "Ты - тест"
        assert service.is_overridden("openai_model")
        assert not service.is_overridden("classifier_model")

    async def test_invalid_saved_values_are_ignored(self):
        service, _ = _service({
            "max_tokens": "-1",
            "inline_debounce_seconds": "0",
            "web_search_engine": "bad engine!",
            "temperature": "hot",
            "openai_model": "",
            "persona": "",
        })
        await service.load_all()
        client = service.targets.openai_client
        assert client.get_max_tokens() == 4000
        assert service.targets.analysis_service.inline_debounce_seconds == 3600
        assert client.get_web_search_engine() == "exa"
        assert client.get_temperature() == 0.7
        assert client.get_model() == "env-model"
        assert client.get_persona() == DEFAULT_PERSONA
        assert not any(service.is_overridden(k) for k in (
            "max_tokens", "inline_debounce_seconds", "web_search_engine", "temperature",
            "openai_model", "persona",
        ))


@pytest.mark.unit
class TestChanges:
    async def test_set_applies_and_persists(self):
        service, repo = _service()
        assert await service.set("inline_temperature", "1,1") == 1.1
        assert service.targets.openai_client.get_inline_temperature() == 1.1
        assert repo.data["inline_temperature"] == "1.1"
        assert service.is_overridden("inline_temperature")

    async def test_reasoning_keys_are_separate(self):
        service, repo = _service()
        await service.set("inline_reasoning_effort", "none")
        client = service.targets.openai_client
        assert client.get_inline_reasoning_effort() == "none"
        assert client.get_reasoning_effort() == "high"
        await service.set("reasoning_effort", "default")
        assert client.get_reasoning_effort() is None
        assert repo.data == {"inline_reasoning_effort": "none", "reasoning_effort": "default"}

    async def test_invalid_value_not_persisted(self):
        service, repo = _service()
        with pytest.raises(ValueError):
            await service.set("max_tokens", "много")
        assert repo.data == {}
        assert service.targets.openai_client.get_max_tokens() == 4000

    async def test_db_failure_rolls_back_live_value(self):
        service, _ = _service(fail_set=True)
        with pytest.raises(RuntimeError):
            await service.set("max_tokens", 100)
        assert service.targets.openai_client.get_max_tokens() == 4000

    async def test_toggle(self):
        service, repo = _service()
        assert await service.toggle("web_search_enabled") is True
        assert service.targets.openai_client.get_web_search_enabled() is True
        assert repo.data["web_search_enabled"] == "true"
        with pytest.raises(ValueError):
            await service.toggle("max_tokens")

    async def test_reset_goes_back_to_env(self):
        service, repo = _service({"openai_model": "saved-model"})
        await service.load_all()
        await service.reset("openai_model")
        assert service.targets.openai_client.get_model() == "env-model"
        assert "openai_model" not in repo.data
        assert not service.is_overridden("openai_model")

    async def test_reset_persona(self):
        service, repo = _service()
        await service.set("persona", "Ты - тест")
        await service.reset("persona")
        assert service.targets.openai_client.get_persona() == DEFAULT_PERSONA
        assert "persona" not in repo.data

    async def test_api_key_is_applied_but_never_described(self):
        service, repo = _service()
        await service.set("openai_api_key", "sk-new-key-0987654321")
        assert service.targets.openai_client.get_api_key() == "sk-new-key-0987654321"
        info = service.describe("openai_api_key")
        assert info["value"] is None
        assert "0987654321" not in info["display"]
        assert info["display"].endswith("4321")
        assert "1234567890" not in info["default_display"]

    async def test_guest_settings_reach_config(self):
        service, repo = _service()
        await service.toggle("guest_mode_enabled")
        await service.set("guest_debounce_seconds", 30)
        assert service.targets.config.guest_mode_enabled is True
        assert service.targets.config.guest_debounce_seconds == 30
        assert repo.data["guest_mode_enabled"] == "true"


@pytest.mark.unit
class TestOptions:
    def test_choice_options_mark_current(self):
        service, _ = _service()
        options = service.options("web_search_context_size")
        assert [o["value"] for o in options] == ["low", "medium", "high"]
        assert [o["current"] for o in options] == [True, False, False]

    def test_preset_options(self):
        service, _ = _service()
        options = service.options("max_tokens")
        assert [o["value"] for o in options] == [2000, 4000, 8000]
        assert [o["current"] for o in options] == [False, True, False]

    def test_providers_preset_means_no_restriction(self):
        service, _ = _service()
        options = service.options("openrouter_providers")
        assert options[0]["value"] == []
        assert options[0]["text"] == "без ограничений"

    async def test_set_option(self):
        service, repo = _service()
        await service.set_option("reasoning_effort", 2)
        assert service.targets.openai_client.get_reasoning_effort() == "minimal"
        with pytest.raises(ValueError):
            await service.set_option("reasoning_effort", 99)

    def test_describe(self):
        service, _ = _service()
        info = service.describe("max_tokens")
        assert info["display"] == "4000"
        assert info["text_input"] is True
        assert info["overridden"] is False
        assert service.describe("web_search_context_size")["text_input"] is False
