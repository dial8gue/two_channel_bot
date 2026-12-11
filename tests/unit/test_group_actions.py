"""Tests of shared group actions."""
from unittest.mock import AsyncMock

import pytest

from bot import group_actions


@pytest.mark.unit
class TestLeaveGroup:
    async def test_goodbye_leave_and_remove(self, monkeypatch):
        monkeypatch.setattr(group_actions.asyncio, "sleep", AsyncMock())
        bot, admin_service = AsyncMock(), AsyncMock()
        await group_actions.leave_group(bot, admin_service, -100)
        bot.send_message.assert_awaited_once_with(-100, group_actions.GOODBYE_TEXT)
        bot.leave_chat.assert_awaited_once_with(-100)
        admin_service.remove_group.assert_awaited_once_with(-100)

    async def test_goodbye_failure_does_not_stop_leaving(self, monkeypatch):
        monkeypatch.setattr(group_actions.asyncio, "sleep", AsyncMock())
        bot, admin_service = AsyncMock(), AsyncMock()
        bot.send_message.side_effect = RuntimeError("muted")
        await group_actions.leave_group(bot, admin_service, -100)
        bot.leave_chat.assert_awaited_once()
        admin_service.remove_group.assert_awaited_once()

    async def test_leave_failure_keeps_group_in_db(self, monkeypatch):
        monkeypatch.setattr(group_actions.asyncio, "sleep", AsyncMock())
        bot, admin_service = AsyncMock(), AsyncMock()
        bot.leave_chat.side_effect = RuntimeError("not a member")
        with pytest.raises(RuntimeError):
            await group_actions.leave_group(bot, admin_service, -100)
        admin_service.remove_group.assert_not_awaited()
