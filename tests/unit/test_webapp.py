"""Tests of the Mini App API: initData authentication and endpoints."""
import hashlib
import hmac
import json
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlencode

import pytest
from aiohttp.test_utils import TestClient, TestServer

from database.models import GroupModel
from services.settings_service import SettingsService
from tests.unit.test_people_service import FakeRepos
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from webapp import server
from webapp.auth import AuthError, authenticate

BOT_TOKEN = "123456:TEST-TOKEN"
ADMIN_ID = 1
GROUP_ID = -100900


def make_init_data(user_id=ADMIN_ID, auth_date=None, token=BOT_TOKEN, tamper=False) -> str:
    """Build initData signed the way Telegram does it."""
    fields = {
        "query_id": "AAE",
        "user": json.dumps({"id": user_id, "first_name": "Admin"}, separators=(",", ":")),
        "auth_date": str(int(auth_date if auth_date is not None else time.time())),
    }
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if tamper:
        fields["user"] = fields["user"].replace("Admin", "Hacker")
    return urlencode(fields)


@pytest.mark.unit
class TestAuthenticate:
    def test_valid(self):
        data = authenticate(make_init_data(), BOT_TOKEN, ADMIN_ID)
        assert data.user.id == ADMIN_ID

    @pytest.mark.parametrize("init_data", ["", "garbage", None])
    def test_missing_or_garbage(self, init_data):
        with pytest.raises(AuthError) as e:
            authenticate(init_data or "", BOT_TOKEN, ADMIN_ID)
        assert e.value.status == 401

    def test_tampered(self):
        with pytest.raises(AuthError):
            authenticate(make_init_data(tamper=True), BOT_TOKEN, ADMIN_ID)

    def test_signed_with_other_token(self):
        with pytest.raises(AuthError):
            authenticate(make_init_data(token="999:OTHER"), BOT_TOKEN, ADMIN_ID)

    def test_expired(self):
        with pytest.raises(AuthError, match="expired"):
            authenticate(make_init_data(auth_date=time.time() - 2 * 86400), BOT_TOKEN, ADMIN_ID)

    def test_not_admin(self):
        with pytest.raises(AuthError) as e:
            authenticate(make_init_data(user_id=2), BOT_TOKEN, ADMIN_ID)
        assert e.value.status == 403


@pytest.fixture
async def app_env(monkeypatch):
    targets = _targets()
    repo = FakeConfigRepo()
    settings = SettingsService(repo, targets)
    targets.config.admin_id = ADMIN_ID
    group = GroupModel(chat_id=GROUP_ID, title="<b>Группа</b>", is_enabled=True,
                       added_at=datetime(2024, 1, 1))
    admin_service = AsyncMock()
    admin_service.count_messages.return_value = 3
    admin_service.get_all_groups.return_value = [group]
    admin_service.get_group.return_value = group
    admin_service.is_group_enabled.return_value = True
    admin_service.get_stats.return_value = {
        "total_messages": 3, "oldest_message": None, "newest_message": None, "cache_entries": 1,
    }
    message_service = AsyncMock()
    message_service.get_available_chats.return_value = [{"chat_id": GROUP_ID, "message_count": 3}]
    people = FakeRepos(authors={10: ("@kate", 50), 20: ("Иван", 5)}, aliases={10: ["Катя"]})
    started = MagicMock()
    monkeypatch.setattr(server, "start_analysis_in_background", started)

    app = server.create_webapp({
        "bot": MagicMock(me=AsyncMock(return_value=SimpleNamespace(username="test_bot"))), "bot_token": BOT_TOKEN, "config": targets.config,
        "settings_service": settings, "admin_service": admin_service,
        "message_service": message_service, "analysis_service": AsyncMock(),
        "people_service": people.service(),
    })
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        yield SimpleNamespace(client=client, targets=targets, repo=repo,
                              admin_service=admin_service, people=people,
                              started=started)
    finally:
        await client.close()


def auth(user_id=ADMIN_ID):
    return {"Authorization": "tma " + make_init_data(user_id=user_id)}


@pytest.mark.unit
class TestApi:
    async def test_index_is_public(self, app_env):
        response = await app_env.client.get("/")
        assert response.status == 200
        assert "telegram-web-app.js" in await response.text()
        assert response.headers["X-Content-Type-Options"] == "nosniff"

    async def test_api_requires_auth(self, app_env):
        assert (await app_env.client.get("/api/state")).status == 401
        stranger = await app_env.client.get("/api/state", headers=auth(user_id=2))
        assert stranger.status == 403
        body = await stranger.json()
        assert body["error"] == "Эта панель доступна только администратору бота."
        # The stub offers a button to the chat with the bot
        assert body["bot_username"] == "test_bot"
        assert body["chat_button"] == "Открыть чат с ботом"
        bad = {"Authorization": "tma " + make_init_data(tamper=True)}
        assert (await app_env.client.post("/api/settings/max_tokens", json={"value": 1}, headers=bad)).status == 401
        assert app_env.targets.openai_client.get_max_tokens() == 4000

    async def test_state(self, app_env):
        response = await app_env.client.get("/api/state", headers=auth())
        assert response.status == 200
        assert response.headers["Cache-Control"] == "no-store"
        text = await response.text()
        assert "sk-env-key-1234567890" not in text
        data = json.loads(text)
        assert data["summary"]["model"] == "env-model"
        keys = {s["key"] for section in data["sections"] for s in section["settings"]}
        assert {"persona", "openai_api_key", "max_tokens", "web_search_enabled"} <= keys
        primary = {section["id"]: section["primary"] for section in data["sections"]}
        assert primary["connection"] == "openai_base_url"
        assert primary["models"] == "openai_model"

    async def test_set_and_reset_setting(self, app_env):
        response = await app_env.client.post("/api/settings/max_tokens", json={"value": "3000"}, headers=auth())
        assert response.status == 200
        assert (await response.json())["overridden"] is True
        assert app_env.targets.openai_client.get_max_tokens() == 3000

        response = await app_env.client.post("/api/settings/max_tokens/reset", json={}, headers=auth())
        assert response.status == 200
        assert app_env.targets.openai_client.get_max_tokens() == 4000
        assert "max_tokens" not in app_env.repo.data

    async def test_bool_and_list_values(self, app_env):
        await app_env.client.post("/api/settings/vision_enabled", json={"value": False}, headers=auth())
        assert app_env.targets.openai_client.vision_enabled is False
        await app_env.client.post("/api/settings/openrouter_providers", json={"value": []}, headers=auth())
        assert app_env.targets.openai_client.get_providers() == []

    async def test_invalid_setting_value(self, app_env):
        response = await app_env.client.post("/api/settings/temperature", json={"value": "5"}, headers=auth())
        assert response.status == 400
        assert "Максимум" in (await response.json())["error"]
        response = await app_env.client.post("/api/settings/nope", json={"value": 1}, headers=auth())
        assert response.status == 404
        response = await app_env.client.post("/api/settings/temperature", data="not json", headers=auth())
        assert response.status == 400

    async def test_groups_and_toggle(self, app_env):
        groups = await (await app_env.client.get("/api/groups", headers=auth())).json()
        assert groups == [{"chat_id": GROUP_ID, "title": "<b>Группа</b>", "enabled": True, "pending": False,
                       "messages": 3, "overridden": 0}]
        response = await app_env.client.post(f"/api/groups/{GROUP_ID}/toggle", json={}, headers=auth())
        assert (await response.json())["enabled"] is False
        app_env.admin_service.toggle_group.assert_awaited_once_with(GROUP_ID, enabled=False)

    async def test_leave_group_needs_confirmation(self, app_env, monkeypatch):
        left = AsyncMock()
        monkeypatch.setattr(server, "leave_group", left)
        response = await app_env.client.post(f"/api/groups/{GROUP_ID}/leave", json={}, headers=auth())
        assert response.status == 400
        left.assert_not_awaited()

        response = await app_env.client.post(
            f"/api/groups/{GROUP_ID}/leave", json={"confirm": True}, headers=auth()
        )
        assert response.status == 200
        assert left.await_args.args[2] == GROUP_ID

    async def test_leave_group_failure(self, app_env, monkeypatch):
        monkeypatch.setattr(server, "leave_group", AsyncMock(side_effect=RuntimeError("no")))
        response = await app_env.client.post(
            f"/api/groups/{GROUP_ID}/leave", json={"confirm": True}, headers=auth()
        )
        assert response.status == 502

    async def test_leave_unknown_group(self, app_env):
        app_env.admin_service.get_group.return_value = None
        response = await app_env.client.post("/api/groups/-1/leave", json={"confirm": True}, headers=auth())
        assert response.status == 404

    async def test_clear_db_needs_confirmation(self, app_env):
        response = await app_env.client.post("/api/maintenance/clear_db", json={"confirm": "yes"}, headers=auth())
        assert response.status == 400
        app_env.admin_service.clear_database.assert_not_awaited()
        response = await app_env.client.post("/api/maintenance/clear_db", json={"confirm": True}, headers=auth())
        assert response.status == 200
        app_env.admin_service.clear_database.assert_awaited_once()

    async def test_clear_sticker_cache(self, app_env, monkeypatch):
        import bot.routers.ask_router as ask_router
        monkeypatch.setattr(ask_router, "clear_media_description_cache", lambda: 7)
        response = await app_env.client.post("/api/maintenance/clear_sticker_cache", json={}, headers=auth())
        assert (await response.json()) == {"cleared": 7}

    async def test_maintenance_requires_auth(self, app_env):
        response = await app_env.client.post("/api/maintenance/clear_db", json={"confirm": True})
        assert response.status == 401
        app_env.admin_service.clear_database.assert_not_awaited()

    async def test_analyze(self, app_env):
        response = await app_env.client.post("/api/analyze", json={"chat": GROUP_ID, "hours": 6}, headers=auth())
        assert response.status == 200
        kwargs = app_env.started.call_args.kwargs
        assert kwargs["chat_id_to_analyze"] == GROUP_ID
        assert kwargs["target_chat_id"] == ADMIN_ID
        # Analysis of all chats at once was removed: a chat is required
        for body in ({"chat": "all", "hours": 6}, {"hours": 6}):
            response = await app_env.client.post("/api/analyze", json=body, headers=auth())
            assert response.status == 400
        assert app_env.started.call_count == 1

    async def test_people_directory(self, app_env):
        data = await (await app_env.client.get("/api/people", headers=auth())).json()
        assert [p["name"] for p in data["people"]] == ["@kate", "Иван"]
        assert data["people"][0] == {
            "user_id": 10, "name": "@kate", "message_count": 50,
            "last_seen": "01.12.2026", "aliases": ["Катя"], "gender": None,
        }

    async def test_people_resolve(self, app_env):
        response = await app_env.client.get("/api/people/resolve?ref=@KATE", headers=auth())
        assert (await response.json())["user_id"] == 10
        response = await app_env.client.get("/api/people/resolve?ref=@nobody", headers=auth())
        assert response.status == 404

    async def test_people_editing(self, app_env):
        client, people = app_env.client, app_env.people
        response = await client.post("/api/people/10/aliases", json={"aliases": "Кети, катя"}, headers=auth())
        assert (await response.json())["aliases"] == ["Катя", "Кети"]
        response = await client.post("/api/people/10/aliases", json={"aliases": " , "}, headers=auth())
        assert response.status == 400

        response = await client.post("/api/people/10/aliases/remove", json={"alias": "катя"}, headers=auth())
        assert (await response.json())["aliases"] == ["Кети"]
        await client.post("/api/people/10/aliases/clear", json={}, headers=auth())
        assert 10 not in people.aliases

        response = await client.post("/api/people/20/gender", json={"gender": "m"}, headers=auth())
        assert (await response.json())["gender"] == "m"
        response = await client.post("/api/people/20/gender", json={"gender": None}, headers=auth())
        assert (await response.json())["gender"] is None and 20 not in people.genders
        response = await client.post("/api/people/20/gender", json={"gender": "x"}, headers=auth())
        assert response.status == 400
        response = await client.post("/api/people/abc/gender", json={"gender": "m"}, headers=auth())
        assert response.status == 400

    async def test_people_editing_requires_auth(self, app_env):
        response = await app_env.client.post("/api/people/10/aliases/clear", json={})
        assert response.status == 401
        assert app_env.people.aliases[10] == ["Катя"]

    async def test_stats(self, app_env):
        data = await (await app_env.client.get("/api/stats", headers=auth())).json()
        assert data["total_messages"] == 3
        assert data["chats"] == [{"chat_id": GROUP_ID, "title": "<b>Группа</b>", "messages": 3}]
