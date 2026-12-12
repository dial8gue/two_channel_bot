"""The interface language in the panel, group panel, Mini App and command menus."""
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlencode

import pytest

from bot import commands
from bot.routers import group_panel_router as gp
from services.settings_service import SettingsService, get_spec
from tests.unit.test_group_panel import GROUP_ID as GP_GROUP_ID
from tests.unit.test_group_panel import _callback, _handler, deps  # noqa: F401 (fixture)
from tests.unit.test_panel import all_buttons, click_on, env, open_panel  # noqa: F401 (fixture)
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from tests.unit.test_webapp import ADMIN_ID, BOT_TOKEN, app_env  # noqa: F401 (fixture)


def init_data(language_code=None) -> str:
    """initData of the admin with an optional Telegram language."""
    user = {"id": ADMIN_ID, "first_name": "Admin"}
    if language_code:
        user["language_code"] = language_code
    fields = {
        "query_id": "AAE",
        "user": json.dumps(user, separators=(",", ":")),
        "auth_date": str(int(time.time())),
    }
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def headers(language_code=None):
    return {"Authorization": "tma " + init_data(language_code)}


@pytest.mark.unit
class TestSettingsRegistry:
    def test_ui_language_setting(self):
        service = SettingsService(FakeConfigRepo(), _targets())
        assert service.get("ui_language") == "auto"
        info = service.describe("ui_language", lang="en")
        assert info["label"] == "Interface language"
        assert info["display"] == "Auto"
        assert [o["text"] for o in info["options"]] == ["Auto", "Русский", "English"]

    async def test_invalid_value_has_english_message(self):
        service = SettingsService(FakeConfigRepo(), _targets())
        with pytest.raises(ValueError, match="Допустимые значения") as error:
            await service.set("ui_language", "de")
        from utils.i18n import error_text
        assert error_text(error.value, "en") == "Allowed values: auto, ru, en."

    def test_describe_in_english(self):
        service = SettingsService(FakeConfigRepo(), _targets())
        info = service.describe("inline_debounce_seconds", lang="en")
        assert info["label"] == "Anti-spam"
        assert info["display"] == "3600 s"
        assert service.describe("vision_enabled", lang="en")["display"] == "on"
        # Russian stays the default
        assert service.describe("vision_enabled")["display"] == "вкл"

    async def test_listener_is_called_for_global_changes(self):
        service = SettingsService(FakeConfigRepo(), _targets())
        calls = []

        async def listener(key):
            calls.append(key)

        async def broken(key):
            raise RuntimeError("boom")

        service.add_listener(broken)
        service.add_listener(listener)
        await service.set("ui_language", "en")
        assert service.targets.config.ui_language == "en"
        await service.reset("ui_language")
        assert calls == ["ui_language", "ui_language"]
        assert service.get("ui_language") == "auto"


@pytest.mark.unit
class TestPanel:
    async def test_english_setting(self, env):
        await env.settings.set("ui_language", "en")
        message = await open_panel(env)
        assert "Control panel" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert "🧠 Models" in texts and "📊 Analysis" in texts and "✖️ Close" in texts

    async def test_auto_follows_telegram_language(self, env):
        env.client.user = env.client.user.model_copy(update={"language_code": "en"})
        message = await open_panel(env)
        assert "Control panel" in message.text
        env.client.user = env.client.user.model_copy(update={"language_code": "ru"})
        message = await open_panel(env)
        assert "Панель управления" in message.text

    async def test_switch_language_from_panel(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "🌍 Язык")
        setting = await click_on(env, section, "Язык интерфейса")
        updated = await click_on(env, setting, "English")
        assert env.repo.data["ui_language"] == "en"
        assert "Interface language" in updated.text
        assert "Saved" in updated.text

    async def test_validation_error_in_english(self, env):
        await env.settings.set("ui_language", "en")
        message = await open_panel(env)
        section = await click_on(env, message, "📝 Analysis")
        setting = await click_on(env, section, "max_tokens: 4000")
        prompt = await click_on(env, setting, "✏️ Enter a value")
        assert "a whole number from 1 to 200000" in prompt.text
        env.mm.reset_history()
        await env.client.send("много")
        assert "A whole number is required." in env.mm.last_message().text


@pytest.mark.unit
class TestGroupPanel:
    async def test_home_in_english(self, deps):
        text, markup = await gp.build_home(
            deps.bot, GP_GROUP_ID, "Group", deps.admin_service, deps.message_service, deps.config,
            lang="en",
        )
        assert "Only you can see it." in text and "Messages in the database: 42" in text
        buttons = [b.text for row in markup.inline_keyboard for b in row]
        assert "📊 Analysis" in buttons and "⏸ Disable the bot here" in buttons

    async def test_callback_uses_admin_language(self, deps):
        on_panel = _handler("callback_query", "on_group_panel")
        settings = SettingsService(FakeConfigRepo(), _targets())
        callback = _callback(f"gp:{GP_GROUP_ID}:an")
        callback.from_user.language_code = "en"
        callback.bot = deps.bot
        await on_panel(callback, deps.bot, deps.admin_service, deps.message_service,
                       AsyncMock(), deps.config, settings_service=settings)
        text = deps.bot.edit_ephemeral_message_text.await_args.kwargs["text"]
        assert "For how many hours?" in text


@pytest.mark.unit
class TestMiniApp:
    async def test_i18n_follows_telegram_language(self, app_env):
        data = await (await app_env.client.get("/api/i18n", headers=headers("en"))).json()
        assert data["lang"] == "en" and data["setting"] == "auto"
        assert data["messages"]["Сохранено"] == "Saved"
        data = await (await app_env.client.get("/api/i18n", headers=headers("ru"))).json()
        assert data == {"lang": "ru", "setting": "auto", "messages": {}}

    async def test_state_and_errors_in_english(self, app_env):
        state = await (await app_env.client.get("/api/state", headers=headers("en"))).json()
        titles = [section["title"] for section in state["sections"]]
        assert "🧠 Models" in titles and "🌍 Language" in titles
        response = await app_env.client.post(
            "/api/settings/max_tokens", json={"value": "abc"}, headers=headers("en"),
        )
        assert response.status == 400
        assert (await response.json())["error"] == "A whole number is required."

    async def test_explicit_setting_wins(self, app_env):
        response = await app_env.client.post(
            "/api/settings/ui_language", json={"value": "ru"}, headers=headers("en"),
        )
        assert response.status == 200
        data = await (await app_env.client.get("/api/i18n", headers=headers("en"))).json()
        assert data["lang"] == "ru" and data["setting"] == "ru"


@pytest.mark.unit
class TestCommands:
    def test_variants(self):
        assert commands.admin_menu_variants("auto") == [(None, "en"), ("ru", "ru")]
        assert commands.admin_menu_variants(None) == [(None, "en"), ("ru", "ru")]
        assert commands.admin_menu_variants("ru") == [(None, "ru"), ("ru", "ru")]
        assert commands.admin_menu_variants("en") == [(None, "en"), ("ru", "en")]

    def test_admin_menus_translated(self):
        en = {c.command: c.description for c in commands.admin_private_commands("en")}
        assert en["admin"] == "Control panel"
        group = commands.admin_group_commands("en")
        assert group[0].is_ephemeral and group[0].description == "Group panel (visible only to you)"
        assert {c.command for c in group} >= {"anal", "ask", "gender"}
        # The public menus stay Russian
        assert commands.GROUP_COMMANDS[0].description == "Анализ сообщений"

    async def test_set_all_commands(self):
        bot = MagicMock()
        bot.set_my_commands = AsyncMock()
        await commands.set_all_commands(bot, ADMIN_ID, [GP_GROUP_ID], "auto")
        calls = [call.kwargs for call in bot.set_my_commands.await_args_list]
        # 2 public menus + 2 private admin variants + 2 group admin variants
        assert len(calls) == 6
        admin_private = [c for c in calls if type(c["scope"]).__name__ == "BotCommandScopeChat"]
        by_code = {c["language_code"]: c["commands"][0].description for c in admin_private}
        assert by_code == {None: "Control panel", "ru": "Панель управления"}
        public = [c for c in calls if c.get("language_code", "absent") == "absent"]
        assert len(public) == 2
