"""Tests of the ephemeral admin panel in groups."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Chat, InaccessibleMessage

from bot.middlewares.group_check_middleware import GroupCheckMiddleware
from bot.routers import group_panel_router as gp
from database.models import GroupModel

ADMIN_ID = 1
GROUP_ID = -100777


def _handler(observer, name):
    router = gp.create_group_panel_router(SimpleNamespace(admin_id=ADMIN_ID))
    for handler in getattr(router, observer).handlers:
        if handler.callback.__name__ == name:
            return handler.callback
    raise AssertionError(name)


@pytest.fixture
def deps():
    bot = AsyncMock()
    bot.me.return_value = SimpleNamespace(username="test_bot")
    admin_service = AsyncMock()
    admin_service.is_group_enabled.return_value = True
    admin_service.get_group.return_value = GroupModel(
        chat_id=GROUP_ID, title="Группа", is_enabled=True, added_at=datetime(2024, 1, 1)
    )
    message_service = AsyncMock()
    message_service.get_available_chats.return_value = [{"chat_id": GROUP_ID, "message_count": 42}]
    config = SimpleNamespace(
        admin_id=ADMIN_ID, collection_enabled=True, analysis_period_hours=6, debug_mode=False,
    )
    return SimpleNamespace(bot=bot, admin_service=admin_service,
                           message_service=message_service, config=config)


def _command(ephemeral_id=None):
    message = MagicMock()
    message.chat.id = GROUP_ID
    message.chat.title = "Группа"
    message.from_user.id = ADMIN_ID
    message.ephemeral_message_id = ephemeral_id
    message.delete = AsyncMock()
    return message


def _callback(data, user_id=ADMIN_ID, ephemeral_id=55):
    callback = MagicMock()
    callback.id = "cb-1"
    callback.data = data
    callback.from_user.id = user_id
    callback.answer = AsyncMock()
    callback.message.chat.id = GROUP_ID
    callback.message.ephemeral_message_id = ephemeral_id
    callback.message.edit_text = AsyncMock()
    return callback


@pytest.mark.unit
class TestGroupAdminCommand:
    async def test_ephemeral_command_gets_ephemeral_reply(self, deps):
        cmd = _handler("message", "cmd_group_admin")
        await cmd(_command(ephemeral_id=9), deps.bot, deps.admin_service,
                  deps.message_service, deps.config)

        kwargs = deps.bot.send_message.await_args.kwargs
        assert kwargs["chat_id"] == GROUP_ID
        assert kwargs["ephemeral_message_parameters"].receiver_user_id == ADMIN_ID
        assert kwargs["reply_parameters"].ephemeral_message_id == 9
        assert "Сообщений в базе: 42" in kwargs["text"]
        buttons = [b for row in kwargs["reply_markup"].inline_keyboard for b in row]
        assert any(b.url == "https://t.me/test_bot?start=admin" for b in buttons)
        toggle = next(b for b in buttons if "Выключить" in b.text)
        assert toggle.style == "danger"

    async def test_regular_command_falls_back_to_private_chat(self, deps):
        deps.bot.send_message.side_effect = [
            TelegramBadRequest(method=MagicMock(), message="not enough rights"),
            None,
        ]
        message = _command()
        cmd = _handler("message", "cmd_group_admin")
        await cmd(message, deps.bot, deps.admin_service, deps.message_service, deps.config)

        message.delete.assert_awaited_once()
        first, second = deps.bot.send_message.await_args_list
        assert first.kwargs["ephemeral_message_parameters"].receiver_user_id == ADMIN_ID
        assert second.kwargs["chat_id"] == ADMIN_ID
        assert "ephemeral_message_parameters" not in second.kwargs


@pytest.mark.unit
class TestGroupPanelButtons:
    async def _press(self, deps, data, **kwargs):
        callback = _callback(data, **kwargs)
        callback.bot = deps.bot
        handler = _handler("callback_query", "on_group_panel")
        await handler(callback, deps.bot, deps.admin_service, deps.message_service,
                      AsyncMock(), deps.config)
        return callback

    async def test_stranger_is_rejected(self, deps):
        callback = await self._press(deps, f"gp:{GROUP_ID}:tg", user_id=2)
        deps.admin_service.toggle_group.assert_not_awaited()
        assert callback.answer.await_args.kwargs.get("show_alert") is True

    async def test_toggle_edits_ephemeral_message(self, deps):
        await self._press(deps, f"gp:{GROUP_ID}:tg")
        deps.admin_service.toggle_group.assert_awaited_once_with(GROUP_ID, enabled=False)
        kwargs = deps.bot.edit_ephemeral_message_text.await_args.kwargs
        assert kwargs["ephemeral_message_id"] == 55
        assert kwargs["receiver_user_id"] == ADMIN_ID

    async def test_regular_message_is_edited_normally(self, deps):
        callback = await self._press(deps, f"gp:{GROUP_ID}:an", ephemeral_id=None)
        callback.message.edit_text.assert_awaited_once()
        text = callback.message.edit_text.await_args.args[0]
        assert "За сколько часов" in text
        deps.bot.edit_ephemeral_message_text.assert_not_awaited()

    async def test_period_marks_default(self, deps):
        await self._press(deps, f"gp:{GROUP_ID}:an")
        markup = deps.bot.edit_ephemeral_message_text.await_args.kwargs["reply_markup"]
        styles = {b.text: b.style for b in markup.inline_keyboard[0]}
        assert styles["6 ч"] == "primary" and styles["1 ч"] is None

    @pytest.mark.parametrize("target,expected_chat", [("c", GROUP_ID), ("m", ADMIN_ID)])
    async def test_run_analysis(self, deps, monkeypatch, target, expected_chat):
        started = MagicMock()
        monkeypatch.setattr(gp, "start_analysis_in_background", started)
        await self._press(deps, f"gp:{GROUP_ID}:r:12:{target}")
        kwargs = started.call_args.kwargs
        assert kwargs["target_chat_id"] == expected_chat
        assert kwargs["chat_id_to_analyze"] == GROUP_ID
        assert kwargs["hours"] == 12
        text = deps.bot.edit_ephemeral_message_text.await_args.kwargs["text"]
        assert "Анализ за 12 ч запущен" in text

    async def test_analysis_button_is_not_highlighted(self, deps):
        await self._press(deps, f"gp:{GROUP_ID}:h")
        markup = deps.bot.edit_ephemeral_message_text.await_args.kwargs["reply_markup"]
        analysis = next(b for row in markup.inline_keyboard for b in row if b.text == "📊 Анализ")
        assert analysis.style is None

    async def test_failed_edit_sends_new_panel(self, deps):
        """An expired ephemeral panel is replaced by a fresh one instead of doing nothing."""
        deps.bot.edit_ephemeral_message_text.side_effect = TelegramBadRequest(
            method=MagicMock(), message="Bad Request: message to edit not found",
        )
        deps.bot.send_message.return_value = SimpleNamespace(ephemeral_message_id=77)
        await self._press(deps, f"gp:{GROUP_ID}:an")

        kwargs = deps.bot.send_message.await_args.kwargs
        assert kwargs["chat_id"] == GROUP_ID
        assert kwargs["ephemeral_message_parameters"].callback_query_id == "cb-1"
        assert kwargs["ephemeral_message_parameters"].receiver_user_id is None
        assert "За сколько часов" in kwargs["text"]
        deps.bot.delete_ephemeral_message.assert_awaited_once_with(
            chat_id=GROUP_ID, receiver_user_id=ADMIN_ID, ephemeral_message_id=55,
        )

    async def test_reused_ephemeral_id_is_not_deleted(self, deps):
        deps.bot.edit_ephemeral_message_text.side_effect = TelegramBadRequest(
            method=MagicMock(), message="Bad Request: message to edit not found",
        )
        deps.bot.send_message.return_value = SimpleNamespace(ephemeral_message_id=55)
        await self._press(deps, f"gp:{GROUP_ID}:an")
        deps.bot.send_message.assert_awaited_once()
        deps.bot.delete_ephemeral_message.assert_not_awaited()

    async def test_inaccessible_message_gets_new_panel(self, deps):
        callback = _callback(f"gp:{GROUP_ID}:tg")
        callback.bot = deps.bot
        callback.message = InaccessibleMessage(
            chat=Chat(id=GROUP_ID, type="supergroup"), message_id=0,
        )
        handler = _handler("callback_query", "on_group_panel")
        await handler(callback, deps.bot, deps.admin_service, deps.message_service,
                      AsyncMock(), deps.config)

        deps.admin_service.toggle_group.assert_awaited_once_with(GROUP_ID, enabled=False)
        deps.bot.edit_ephemeral_message_text.assert_not_awaited()
        kwargs = deps.bot.send_message.await_args.kwargs
        assert kwargs["chat_id"] == GROUP_ID
        assert kwargs["ephemeral_message_parameters"].callback_query_id == "cb-1"
        deps.bot.delete_ephemeral_message.assert_not_awaited()

    async def test_not_modified_is_ignored(self, deps):
        deps.bot.edit_ephemeral_message_text.side_effect = TelegramBadRequest(
            method=MagicMock(), message="Bad Request: message is not modified",
        )
        callback = await self._press(deps, f"gp:{GROUP_ID}:an")
        deps.bot.send_message.assert_not_awaited()
        assert callback.answer.await_args.kwargs.get("show_alert") is not True

    async def test_close_deletes_ephemeral_message(self, deps):
        await self._press(deps, f"gp:{GROUP_ID}:x")
        deps.bot.delete_ephemeral_message.assert_awaited_once_with(
            chat_id=GROUP_ID, receiver_user_id=ADMIN_ID, ephemeral_message_id=55,
        )


@pytest.mark.unit
class TestGroupCheckLetsAdminPanelThrough:
    async def _run(self, text, user_id):
        handler = AsyncMock(return_value="handled")
        event = MagicMock()
        event.chat.type = "supergroup"
        event.chat.id = GROUP_ID
        event.migrate_to_chat_id = None
        event.migrate_from_chat_id = None
        event.text = text
        event.entities = None
        event.from_user.id = user_id
        event.answer = AsyncMock()
        admin_service = AsyncMock()
        admin_service.is_group_enabled.return_value = False
        data = {"admin_service": admin_service, "config": SimpleNamespace(admin_id=ADMIN_ID)}
        result = await GroupCheckMiddleware()(handler, event, data)
        return result, handler, event

    async def test_admin_panel_works_in_disabled_group(self):
        result, handler, _ = await self._run("/admin@test_bot", ADMIN_ID)
        assert result == "handled"

    async def test_other_commands_still_blocked(self):
        result, handler, event = await self._run("/ask привет", ADMIN_ID)
        assert result is None
        handler.assert_not_awaited()
        event.answer.assert_awaited_once()

    async def test_stranger_admin_command_blocked(self):
        result, handler, _ = await self._run("/admin", 2)
        assert result is None
