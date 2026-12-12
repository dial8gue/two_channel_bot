"""Tests of broadcasts: recipients, sending, history, deletion, panel and Mini App."""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import Chat, ChatMemberBanned, ChatMemberMember, Message, PhotoSize, Update, User
from aiohttp.test_utils import TestClient, TestServer

import bot.broadcast_sender as sender
from bot.middlewares.private_user_middleware import PrivateUserMiddleware
from bot.routers.private_chat_router import router as private_chat_router
from database.broadcast_repository import BroadcastRepository, PrivateUserRepository
from database.connection import DatabaseConnection
from database.models import GroupModel
from database.thread_repository import ThreadRepository, ThreadUserRepository
from services.broadcast_service import (
    AUDIENCE_ALL_GROUPS, AUDIENCE_ALL_USERS, AUDIENCE_GROUPS, AUDIENCE_USERS, BLOCKED, DELETED,
    DONE, FAILED, INTERRUPTED, KIND_COPY, REMOVED, SENT, TARGET_GROUP, BroadcastService,
    DeliveryResult, Draft, Target, text_draft,
)
from services.settings_service import SettingsService
from tests.unit.test_panel import all_buttons, click_on, env, open_panel  # noqa: F401
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from tests.unit.test_webapp import BOT_TOKEN, auth
from utils.i18n import LocalizedError
from webapp import server

ADMIN = 1
GROUP_ON = -1001
GROUP_OFF = -1002
GROUP_PENDING = -1003


@pytest.fixture
async def db(tmp_path):
    connection = DatabaseConnection(str(tmp_path / "bot.db"))
    await connection.init_db()
    try:
        yield connection
    finally:
        await connection.close()


def _admin_service():
    service = AsyncMock()
    service.get_all_groups.return_value = [
        GroupModel(chat_id=GROUP_ON, title="Работает", is_enabled=True),
        GroupModel(chat_id=GROUP_OFF, title="Выключена", is_enabled=False),
        GroupModel(chat_id=GROUP_PENDING, title="Ждёт", is_enabled=False),
    ]
    service.pending_group_ids.return_value = {GROUP_PENDING}
    return service


@pytest.fixture
def service(db):
    return BroadcastService(
        PrivateUserRepository(db), BroadcastRepository(db), _admin_service(),
        ThreadUserRepository(db), SimpleNamespace(admin_id=ADMIN), send_interval=0,
    )


async def _users(service):
    """Users 10 (normal), 20 (blocked in threads), 30 (pending), 40 (blocked the bot), admin."""
    for user_id in (10, 20, 30, 40, ADMIN):
        service._touched.clear()
        await service.private_users.touch(user_id, f"User {user_id}", None)
    await service.thread_users.set_status(20, "blocked")
    await service.thread_users.set_status(30, "pending")
    await service.private_users.set_active(40, False)


def _copy_draft():
    return Draft(kind=KIND_COPY, source_chat_id=ADMIN, source_message_ids=[5], preview="Привет",
                 content_type="text")


class FakeDeliver:
    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    async def __call__(self, target: Target, draft: Draft, pin: bool) -> DeliveryResult:
        self.calls.append((target.chat_id, pin))
        result = self.results.get(target.chat_id, DeliveryResult(SENT, message_ids=[100 + len(self.calls)]))
        if isinstance(result, Exception):
            raise result
        return result


# ---------------------------------------------------------------------- #
# Recipients                                                             #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestRecipients:
    async def test_known_thread_users_are_seeded(self, tmp_path):
        path = str(tmp_path / "old.db")
        connection = DatabaseConnection(path)
        await connection.init_db()
        await ThreadRepository(connection).upsert(500, 7, 500)
        users = ThreadUserRepository(connection)
        await users.set_status(500, "allowed", "Анна")
        await users.set_status(600, "pending", "Борис")
        # Allowed in advance by id, never wrote: not a recipient
        await users.set_status(700, "allowed", "Вера")
        await connection.init_db()
        seeded = {u.user_id: u.name for u in await PrivateUserRepository(connection).get_all()}
        await connection.close()
        assert seeded == {500: "Анна", 600: "Борис"}

    async def test_all_users_excludes_blocked_pending_unreachable_and_admin(self, service):
        await _users(service)
        users = {u["user_id"]: u for u in await service.users()}
        assert set(users) == {10, 20, 30, 40}
        assert [u for u, item in users.items() if item["default"]] == [10]
        targets = await service.resolve(AUDIENCE_ALL_USERS)
        assert [t.chat_id for t in targets] == [10]
        # Picked by hand, anyone in the list can be chosen
        targets = await service.resolve(AUDIENCE_USERS, [20, 40, 999])
        assert sorted(t.chat_id for t in targets) == [20, 40]

    async def test_all_groups_are_enabled_and_approved(self, service):
        assert [t.chat_id for t in await service.resolve(AUDIENCE_ALL_GROUPS)] == [GROUP_ON]
        targets = await service.resolve(AUDIENCE_GROUPS, [GROUP_OFF])
        assert [(t.chat_id, t.target) for t in targets] == [(GROUP_OFF, TARGET_GROUP)]

    async def test_empty_or_unknown_audience(self, service):
        with pytest.raises(LocalizedError, match="пуст"):
            await service.resolve(AUDIENCE_ALL_USERS)
        with pytest.raises(LocalizedError, match="пуст"):
            await service.resolve(AUDIENCE_GROUPS, [])
        with pytest.raises(LocalizedError):
            await service.resolve("everyone")

    async def test_record_user_is_throttled_and_skips_admin(self, service):
        service.private_users = AsyncMock()
        await service.record_user(10, "A", "a")
        await service.record_user(10, "A", "a")
        await service.record_user(ADMIN, "Admin", None)
        assert service.private_users.touch.await_count == 1

    async def test_writing_again_makes_user_reachable(self, service):
        await _users(service)
        service._touched.clear()
        await service.record_user(40, "User 40", "u40")
        users = {u["user_id"]: u for u in await service.users()}
        assert users[40]["active"] is True and users[40]["name"] == "User 40 (@u40)"

    def test_text_draft_validation(self):
        assert text_draft("  Привет  ").text == "Привет"
        with pytest.raises(LocalizedError):
            text_draft("   ")
        with pytest.raises(LocalizedError):
            text_draft("x" * 4097)


# ---------------------------------------------------------------------- #
# Sending and history                                                    #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestSending:
    async def test_results_are_recorded_and_reported(self, service):
        await _users(service)
        deliver = FakeDeliver({
            20: DeliveryResult(BLOCKED, error="Forbidden: bot was blocked by the user"),
            40: RuntimeError("boom"),
        })
        done = AsyncMock()
        broadcast_id = await service.start(AUDIENCE_USERS, [10, 20, 40], _copy_draft(), True, deliver,
                                           on_done=done)
        await service.wait()
        card = await service.card(broadcast_id)
        assert card["status"] == DONE and card["total"] == 3
        assert (card["sent"], card["blocked"], card["failed"]) == (1, 1, 1)
        # Pinning is only for groups
        assert card["pin"] is False and all(pin is False for _, pin in deliver.calls)
        assert {p["chat_id"] for p in card["problems"]} == {20, 40}
        assert card["can_delete"] is True
        done.assert_awaited_once_with(broadcast_id)
        # The user who blocked the bot is not a recipient of "all users" any more
        users = {u["user_id"]: u for u in await service.users()}
        assert users[20]["active"] is False

    async def test_pin_in_groups(self, service):
        deliver = FakeDeliver({GROUP_ON: DeliveryResult(SENT, message_ids=[9], pinned=True)})
        broadcast_id = await service.start(AUDIENCE_ALL_GROUPS, [], _copy_draft(), True, deliver)
        await service.wait()
        card = await service.card(broadcast_id)
        assert deliver.calls == [(GROUP_ON, True)]
        assert card["pin"] is True and card["pinned"] == 1

    async def test_one_broadcast_at_a_time(self, service):
        gate = asyncio.Event()

        async def slow(target, draft, pin):
            await gate.wait()
            return DeliveryResult(SENT, message_ids=[1])

        await service.start(AUDIENCE_ALL_GROUPS, [], _copy_draft(), False, slow)
        assert service.running
        with pytest.raises(LocalizedError, match="ещё отправляется"):
            await service.start(AUDIENCE_ALL_GROUPS, [], _copy_draft(), False, slow)
        gate.set()
        await service.wait()
        assert not service.running

    async def test_restart_marks_unfinished_as_interrupted(self, service):
        gate = asyncio.Event()

        async def stuck(target, draft, pin):
            await gate.wait()
            return DeliveryResult(SENT)

        broadcast_id = await service.start(AUDIENCE_GROUPS, [GROUP_ON, GROUP_OFF], _copy_draft(), False, stuck)
        await asyncio.sleep(0)
        await service.interrupt_unfinished()
        card = await service.card(broadcast_id)
        assert card["status"] == INTERRUPTED and card["queued"] == 2
        gate.set()
        await service.wait()

    async def test_history_newest_first(self, service):
        first = await service.start(AUDIENCE_ALL_GROUPS, [], _copy_draft(), False, FakeDeliver())
        await service.wait()
        second = await service.start(AUDIENCE_ALL_GROUPS, [], text_draft("Второе"), False, FakeDeliver())
        await service.wait()
        history = await service.history()
        assert [item["id"] for item in history] == [second, first]
        assert history[0]["preview"] == "Второе" and history[0]["sent"] == 1


@pytest.mark.unit
class TestDeletion:
    async def test_delete_everywhere(self, service):
        broadcast_id = await service.start(AUDIENCE_GROUPS, [GROUP_ON, GROUP_OFF], _copy_draft(), False,
                                           FakeDeliver())
        await service.wait()
        removed = []

        async def remove(chat_id, message_ids):
            removed.append((chat_id, message_ids))
            return None

        await service.delete(broadcast_id, remove)
        await service.wait()
        card = await service.card(broadcast_id)
        assert card["status"] == REMOVED and card["deleted"] == 2 and card["sent"] == 0
        assert [chat for chat, _ in removed] == [GROUP_ON, GROUP_OFF]
        assert card["can_delete"] is False
        with pytest.raises(LocalizedError, match="Удалять нечего"):
            await service.delete(broadcast_id, remove)

    async def test_failed_deletion_keeps_message_and_error(self, service):
        broadcast_id = await service.start(AUDIENCE_ALL_GROUPS, [], _copy_draft(), False, FakeDeliver())
        await service.wait()
        await service.delete(broadcast_id, AsyncMock(return_value="message can't be deleted"))
        await service.wait()
        card = await service.card(broadcast_id)
        assert card["status"] == DONE and card["sent"] == 1
        assert card["problems"][0]["error"] == "message can't be deleted"
        assert card["can_delete"] is True

    async def test_unknown_broadcast(self, service):
        with pytest.raises(LocalizedError, match="не найдена"):
            await service.delete(404, AsyncMock())
        assert await service.card(404) is None


# ---------------------------------------------------------------------- #
# Telegram side                                                          #
# ---------------------------------------------------------------------- #

def _method():
    return MagicMock()


@pytest.mark.unit
class TestSender:
    async def test_copy_single_message_and_pin(self):
        bot = MagicMock()
        bot.copy_message = AsyncMock(return_value=SimpleNamespace(message_id=77))
        bot.pin_chat_message = AsyncMock(return_value=True)
        deliver = sender.make_deliver(bot)
        result = await deliver(Target(GROUP_ON, "G", TARGET_GROUP), _copy_draft(), True)
        assert result.status == SENT and result.message_ids == [77] and result.pinned is True
        kwargs = bot.copy_message.call_args.kwargs
        assert kwargs["chat_id"] == GROUP_ON and kwargs["from_chat_id"] == ADMIN and kwargs["message_id"] == 5
        assert bot.pin_chat_message.call_args.kwargs["disable_notification"] is True

    async def test_album_is_copied_in_one_request(self):
        bot = MagicMock()
        bot.copy_messages = AsyncMock(return_value=[SimpleNamespace(message_id=1), SimpleNamespace(message_id=2)])
        draft = Draft(kind=KIND_COPY, source_chat_id=ADMIN, source_message_ids=[5, 6], content_type="album")
        result = await sender.make_deliver(bot)(Target(10, "U", "user"), draft, True)
        assert result.message_ids == [1, 2] and result.pinned is False
        assert bot.copy_messages.call_args.kwargs["message_ids"] == [5, 6]

    async def test_text_is_sent_without_markup(self):
        bot = MagicMock()
        bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=3))
        result = await sender.make_deliver(bot)(Target(10, "U", "user"), text_draft("*не жирный*"), False)
        assert result.message_ids == [3]
        assert bot.send_message.call_args.args[:2] == (10, "*не жирный*")
        assert bot.send_message.call_args.kwargs["parse_mode"] is None

    async def test_errors(self, monkeypatch):
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        bot = MagicMock()
        bot.copy_message = AsyncMock(side_effect=[
            TelegramRetryAfter(method=_method(), message="Flood", retry_after=2),
            SimpleNamespace(message_id=8),
        ])
        bot.pin_chat_message = AsyncMock(side_effect=TelegramBadRequest(method=_method(), message="not enough rights"))
        deliver = sender.make_deliver(bot)
        result = await deliver(Target(GROUP_ON, "G", TARGET_GROUP), _copy_draft(), True)
        assert result.status == SENT and result.pinned is False and "not enough rights" in result.error
        sender.asyncio.sleep.assert_awaited_once_with(3)

        bot.copy_message = AsyncMock(side_effect=TelegramForbiddenError(method=_method(), message="blocked"))
        assert (await deliver(Target(10, "U", "user"), _copy_draft(), False)).status == BLOCKED
        bot.copy_message = AsyncMock(side_effect=TelegramBadRequest(method=_method(), message="chat not found"))
        result = await deliver(Target(10, "U", "user"), _copy_draft(), False)
        assert result.status == FAILED and result.error == "chat not found"

    async def test_remove(self):
        bot = MagicMock()
        bot.delete_messages = AsyncMock(return_value=True)
        remove = sender.make_remove(bot)
        assert await remove(GROUP_ON, list(range(150))) is None
        assert [len(call.args[1]) for call in bot.delete_messages.call_args_list] == [100, 50]
        bot.delete_messages = AsyncMock(side_effect=TelegramBadRequest(method=_method(), message="too old"))
        assert await remove(GROUP_ON, [1]) == "too old"

    def test_report_text(self):
        card = {"id": 3, "sent": 2, "total": 4, "failed": 1, "blocked": 1, "queued": 0,
                "pin": True, "pinned": 2}
        text = sender.report_text(card, "ru")
        assert "#3" in text and "2 из 4" in text and "Закреплено: 2" in text
        assert "Delivered: 2 of 4" in sender.report_text(card, "en")


# ---------------------------------------------------------------------- #
# Who is a private chat user                                             #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestPrivateUsers:
    async def test_middleware_records_private_senders_only(self):
        middleware = PrivateUserMiddleware()
        service = AsyncMock()
        handler = AsyncMock(return_value="ok")
        user = User(id=10, is_bot=False, first_name="Анна", last_name="Б", username="anna")
        private = Message(message_id=1, date=datetime.now(), chat=Chat(id=10, type="private"),
                          from_user=user, text="hi")
        group = Message(message_id=2, date=datetime.now(), chat=Chat(id=GROUP_ON, type="supergroup"),
                        from_user=user, text="hi")
        assert await middleware(handler, private, {"broadcast_service": service}) == "ok"
        await middleware(handler, group, {"broadcast_service": service})
        service.record_user.assert_awaited_once_with(10, "Анна Б", "anna")
        assert handler.await_count == 2

    async def test_block_and_unblock(self):
        from aiogram import Dispatcher
        from aiogram_dialog.test_tools import BotClient

        dp = Dispatcher()
        dp.include_router(private_chat_router)
        service = AsyncMock()
        dp.workflow_data["broadcast_service"] = service
        client = BotClient(dp, user_id=10, chat_id=10)
        user = client.user
        await client.my_chat_member_update(
            ChatMemberMember(user=user), ChatMemberBanned(user=user, until_date=0),
        )
        service.set_user_active.assert_awaited_with(10, False)
        await client.my_chat_member_update(
            ChatMemberBanned(user=user, until_date=0), ChatMemberMember(user=user),
        )
        service.set_user_active.assert_awaited_with(10, True)
        service.record_user.assert_awaited_once()


# ---------------------------------------------------------------------- #
# Panel                                                                  #
# ---------------------------------------------------------------------- #

def _photo_message(message_id: int, media_group_id=None, caption=None, thread_id=None) -> Message:
    return Message(
        message_id=message_id, date=datetime.now(), chat=Chat(id=ADMIN, type="private"),
        from_user=User(id=ADMIN, is_bot=False, first_name="Admin"),
        photo=[PhotoSize(file_id=f"f{message_id}", file_unique_id=f"u{message_id}", width=1, height=1)],
        media_group_id=media_group_id, caption=caption,
        message_thread_id=thread_id, is_topic_message=True if thread_id else None,
    )


@pytest.mark.unit
class TestPanel:
    @pytest.fixture
    def panel(self, env, service, monkeypatch):
        service.admin_service = _admin_service()
        env.dp.workflow_data["broadcast_service"] = service
        env.deliver = FakeDeliver()
        monkeypatch.setattr(sender, "make_deliver", lambda bot: env.deliver)
        env.service = service
        return env

    async def _feed(self, panel, message: Message):
        panel.mm.reset_history()
        await panel.dp.feed_update(panel.bot, Update(update_id=message.message_id + 1000, message=message))
        return panel.mm.last_message()

    async def test_all_groups_with_pin(self, panel):
        message = await open_panel(panel)
        message = await click_on(panel, message, "📢 Рассылка")
        assert "Кому отправить?" in message.text
        message = await click_on(panel, message, "👥 Все группы (1)")
        assert "Пришли объявление" in message.text

        message = await self._feed(panel, _photo_message(50, caption="Важное"))
        assert "Проверь рассылку" in message.text and "Работает" in message.text and "Важное" in message.text
        message = await click_on(panel, message, "📌 Закрепить в группах: выкл")
        message = await click_on(panel, message, "🚀 Отправить (1)")
        assert "Рассылка запущена" in message.text
        await panel.service.wait()
        assert panel.deliver.calls == [(GROUP_ON, True)]
        history = await panel.service.history()
        assert history[0]["content_type"] == "photo" and history[0]["preview"] == "Важное"
        # The report to the admin
        reports = [c for c in panel.bot.calls if getattr(c, "chat_id", None) == ADMIN
                   and "завершена" in (getattr(c, "text", "") or "")]
        assert reports

        message = await click_on(panel, message, "🔄 Обновить")
        assert "Доставлено: 1 из 1" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert "🗑️ Удалить у всех" in texts

    async def test_album_and_selected_users(self, panel):
        await _users(panel.service)
        message = await open_panel(panel)
        message = await click_on(panel, message, "📢 Рассылка")
        message = await click_on(panel, message, "☑️ Выбрать пользователей")
        texts = [b.text for b in all_buttons(message)]
        assert any("User 40" in t and "🚫" in t for t in texts)
        assert not any(t.endswith(f"User {ADMIN}") for t in texts)
        # Search narrows the list
        panel.mm.reset_history()
        await panel.client.send("user 1")
        message = panel.mm.last_message()
        assert [t for t in all_buttons(message) if "User" in t.text][0].text == "▫️ User 10"
        message = await click_on(panel, message, "▫️ User 10")
        message = await click_on(panel, message, "➡️ Далее (1)")

        await self._feed(panel, _photo_message(60, media_group_id="g1"))
        message = await self._feed(panel, _photo_message(61, media_group_id="g1", caption="Альбом"))
        assert "альбом, файлов: 2" in message.text and "Альбом" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert not any("Закрепить" in t for t in texts)
        await click_on(panel, message, "🚀 Отправить (1)")
        await panel.service.wait()
        assert panel.deliver.calls == [(10, False)]
        card = (await panel.service.history())[0]
        broadcast = await panel.service.broadcasts.get(card["id"])
        assert broadcast.source_message_ids == [60, 61] and broadcast.content_type == "album"

    async def test_announcement_in_a_new_topic(self, panel):
        # Topics are on: the client puts a message typed in the main input into a new topic
        message = await open_panel(panel)
        message = await click_on(panel, message, "📢 Рассылка")
        message = await click_on(panel, message, "👥 Все группы (1)")
        message = await self._feed(panel, _photo_message(70, caption="Из темы", thread_id=70))
        assert "Проверь рассылку" in message.text and "Из темы" in message.text
        assert panel.passed == []
        message = await click_on(panel, message, "🚀 Отправить (1)")
        assert "Рассылка запущена" in message.text
        await panel.service.wait()
        broadcast = await panel.service.broadcasts.get((await panel.service.history())[0]["id"])
        assert broadcast.source_message_ids == [70]

    async def test_commands_and_service_messages_are_not_announcements(self, panel):
        message = await open_panel(panel)
        message = await click_on(panel, message, "📢 Рассылка")
        message = await click_on(panel, message, "👥 Все группы (1)")
        panel.mm.reset_history()
        await panel.client.send("/stats")
        assert "Статистика" in panel.mm.last_message().text
        assert panel.passed == []


# ---------------------------------------------------------------------- #
# Mini App                                                               #
# ---------------------------------------------------------------------- #

@pytest.fixture
async def api(service, monkeypatch):
    await _users(service)
    deliver = FakeDeliver()
    monkeypatch.setattr(sender, "make_deliver", lambda bot: deliver)
    targets = _targets()
    targets.config.admin_id = ADMIN
    bot = MagicMock()
    bot.send_message = AsyncMock()
    bot.delete_messages = AsyncMock(return_value=True)
    app = server.create_webapp({
        "bot": bot, "bot_token": BOT_TOKEN, "config": targets.config,
        "settings_service": SettingsService(FakeConfigRepo(), targets), "admin_service": AsyncMock(),
        "message_service": AsyncMock(), "analysis_service": AsyncMock(),
        "people_service": MagicMock(), "broadcast_service": service,
    })
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        yield SimpleNamespace(client=client, service=service, deliver=deliver, bot=bot)
    finally:
        await client.close()


@pytest.mark.unit
class TestApi:
    async def test_targets(self, api):
        data = await (await api.client.get("/api/broadcasts/targets", headers=auth())).json()
        assert [g["chat_id"] for g in data["groups"] if g["default"]] == [GROUP_ON]
        assert [u["user_id"] for u in data["users"] if u["default"]] == [10]
        assert data["running"] is False and data["max_length"] == 4096

    async def test_text_broadcast_history_and_delete(self, api):
        client = api.client
        body = {"audience": AUDIENCE_GROUPS, "ids": [GROUP_ON, GROUP_OFF], "text": "Всем привет", "pin": True}
        response = await client.post("/api/broadcasts", json=body, headers=auth())
        assert response.status == 400
        response = await client.post("/api/broadcasts", json={**body, "confirm": True}, headers=auth())
        card = await response.json()
        assert response.status == 200 and card["total"] == 2 and card["text"] == "Всем привет"
        await api.service.wait()
        assert api.deliver.calls == [(GROUP_ON, True), (GROUP_OFF, True)]
        # The report goes to the admin's chat
        assert api.bot.send_message.call_args.args[0] == ADMIN

        items = (await (await client.get("/api/broadcasts", headers=auth())).json())["items"]
        assert items[0]["id"] == card["id"] and items[0]["sent"] == 2
        card = await (await client.get(f"/api/broadcasts/{card['id']}", headers=auth())).json()
        assert card["status"] == DONE and card["can_delete"] is True

        response = await client.post(f"/api/broadcasts/{card['id']}/delete", json={"confirm": True},
                                     headers=auth())
        assert response.status == 200
        await api.service.wait()
        card = await (await client.get(f"/api/broadcasts/{card['id']}", headers=auth())).json()
        assert card["status"] == REMOVED and card["deleted"] == 2

    @pytest.mark.parametrize("body, error", [
        ({"audience": AUDIENCE_ALL_USERS, "text": "  "}, "Напиши текст"),
        ({"audience": "everyone", "text": "x"}, "Неизвестные получатели"),
        ({"audience": AUDIENCE_USERS, "ids": [], "text": "x"}, "пуст"),
        ({"audience": AUDIENCE_USERS, "ids": ["abc"], "text": "x"}, "Некорректный id"),
    ])
    async def test_validation(self, api, body, error):
        response = await api.client.post("/api/broadcasts", json={**body, "confirm": True}, headers=auth())
        assert response.status == 400
        assert error in (await response.json())["error"]

    async def test_unknown_and_not_admin(self, api):
        assert (await api.client.get("/api/broadcasts/999", headers=auth())).status == 404
        assert (await api.client.get("/api/broadcasts", headers=auth(user_id=2))).status == 403
