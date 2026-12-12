"""
Unit tests for bot.routers.message_router.

These tests exercise ``handle_group_message`` directly, because the bug
we guard against (photos with a bot mention in the caption getting
silently dropped before reaching ask_router) lived in that handler's
own text-extraction logic, independent of the dispatcher.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.enums import ChatType

import importlib
# bot.routers re-exports the router under the module name
mr = importlib.import_module("bot.routers.message_router")
from bot.routers.message_router import router as message_router


def _extract_handler():
    """Return the concrete callback registered for ``message`` updates."""
    handlers = message_router.message.handlers
    assert handlers, "message_router must register message handlers"
    # The first handler is handle_group_message; later ones (if any) are
    # different observers (edited_message, my_chat_member) and not in this list.
    return handlers[0].callback


def _make_message(
    *,
    text=None,
    caption=None,
    photo=None,
    sticker=None,
    animation=None,
    user_id: int = 7,
    username: str = "user",
    chat_id: int = -100123,
    chat_title: str = "Test Group",
):
    """Build a Message-like stub for handle_group_message."""
    message = MagicMock()
    message.text = text
    message.caption = caption
    message.photo = photo or []
    message.sticker = sticker
    message.animation = animation
    message.reply_to_message = None

    from_user = MagicMock()
    from_user.id = user_id
    from_user.username = username
    from_user.first_name = username
    from_user.is_bot = False
    message.from_user = from_user

    chat = MagicMock()
    chat.id = chat_id
    chat.title = chat_title
    chat.type = ChatType.SUPERGROUP
    message.chat = chat

    message.message_id = 42
    message.date = datetime(2026, 5, 9, 12, 0, 0)

    bot = AsyncMock()
    bot.id = 1
    message.bot = bot
    return message


def _make_admin_service():
    """AdminService stub: pretend the group is already registered."""
    svc = MagicMock()
    group = MagicMock()
    group.title = "Test Group"
    svc.group_repository = MagicMock()
    svc.group_repository.get = AsyncMock(return_value=group)
    svc.add_or_update_group = AsyncMock()
    return svc


def _make_message_service():
    svc = MagicMock()
    svc.save_message = AsyncMock()
    svc.cleanup_old_messages = AsyncMock()
    return svc


# --------------------------------------------------------------------------- #
# Regression: photo + caption with bot mention must NOT be dropped            #
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.unit
async def test_photo_with_caption_is_saved_and_defers_to_downstream():
    """
    Regression for bug: when a user attaches a photo and writes "@bot what's
    this?" in the caption, handle_group_message used to look only at
    message.text, see None, and silently ``return`` without SkipHandler.
    That killed the update before ask_router could react to the mention,
    so vision never ran.
    
    Expected behavior now: the caption is used as the text payload, the
    message is persisted, and SkipHandler is raised to let ask_router take
    over.
    """
    handler = _extract_handler()

    photo = MagicMock()
    message = _make_message(
        text=None,
        caption="@mybot what's this?",
        photo=[photo],
    )
    admin_service = _make_admin_service()
    message_service = _make_message_service()

    with pytest.raises(SkipHandler):
        await handler(
            message=message,
            message_service=message_service,
            admin_service=admin_service,
        )

    message_service.save_message.assert_awaited_once()
    saved_kwargs = message_service.save_message.call_args.kwargs
    assert saved_kwargs["text"] == "@mybot what's this?"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_photo_without_caption_skips_forward_for_ask_router():
    """
    Photo without caption has no storable text, but the handler still must
    NOT swallow the update — otherwise ask_router can't react to a
    reply-to-bot on a pure-image message.
    """
    handler = _extract_handler()

    photo = MagicMock()
    message = _make_message(text=None, caption=None, photo=[photo])
    admin_service = _make_admin_service()
    message_service = _make_message_service()

    with pytest.raises(SkipHandler):
        await handler(
            message=message,
            message_service=message_service,
            admin_service=admin_service,
        )

    # Nothing to persist — we don't want blank rows in the DB.
    message_service.save_message.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_plain_text_message_is_saved_and_skips_to_downstream():
    """Baseline: plain text still persists and still defers to ask_router."""
    handler = _extract_handler()

    message = _make_message(text="hello there")
    admin_service = _make_admin_service()
    message_service = _make_message_service()

    with pytest.raises(SkipHandler):
        await handler(
            message=message,
            message_service=message_service,
            admin_service=admin_service,
        )

    message_service.save_message.assert_awaited_once()
    saved_kwargs = message_service.save_message.call_args.kwargs
    assert saved_kwargs["text"] == "hello there"


# --------------------------------------------------------------------------- #
# Admin notification when someone else adds / removes the bot                 #
# --------------------------------------------------------------------------- #

ADMIN_ID = 1
BOT_ID = 999


def _membership_handlers():
    """(added handler, removed handler) registered for my_chat_member."""
    callbacks = [h.callback for h in message_router.my_chat_member.handlers]
    assert len(callbacks) == 2
    return callbacks[0], callbacks[1]


def _membership_event(user_id: int, *, username="someone", first_name="Some <One>"):
    from types import SimpleNamespace
    event = MagicMock()
    event.from_user = SimpleNamespace(
        id=user_id, username=username, first_name=first_name, last_name=None,
    )
    event.chat = SimpleNamespace(id=-100555, title="Test & Group", type=ChatType.SUPERGROUP)
    event.bot = AsyncMock()
    event.bot.id = BOT_ID
    return event


def _membership_kwargs(approval=False):
    from types import SimpleNamespace
    admin_service = MagicMock()
    admin_service.add_or_update_group = AsyncMock()
    admin_service.remove_group = AsyncMock()
    admin_service.request_group_approval = AsyncMock()
    admin_service.toggle_group = AsyncMock()
    return {
        "admin_service": admin_service,
        "config": SimpleNamespace(admin_id=ADMIN_ID, group_approval_required=approval),
        "settings_service": None,
    }


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("index,expected", [(0, "добавил(а) бота в группу"), (1, "удалил(а) бота из группы")])
async def test_admin_notified_when_other_user_changes_membership(monkeypatch, index, expected):
    import bot.commands
    monkeypatch.setattr(bot.commands, "set_admin_group_commands", AsyncMock())
    handler = _membership_handlers()[index]
    event = _membership_event(user_id=7)

    await handler(event, **_membership_kwargs())

    event.bot.send_message.assert_awaited_once()
    args, kwargs = event.bot.send_message.call_args
    assert args[0] == ADMIN_ID
    text = args[1]
    assert expected in text
    assert '<a href="tg://user?id=7">Some &lt;One&gt;</a> (@someone)' in text
    assert "«Test &amp; Group»" in text
    assert "<code>-100555</code>" in text
    assert kwargs["parse_mode"] == "HTML"


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("user_id", [ADMIN_ID, BOT_ID])
async def test_admin_not_notified_about_own_or_bot_actions(monkeypatch, index, user_id):
    import bot.commands
    monkeypatch.setattr(bot.commands, "set_admin_group_commands", AsyncMock())
    handler = _membership_handlers()[index]
    event = _membership_event(user_id=user_id)

    await handler(event, **_membership_kwargs())

    event.bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_group_added_by_other_user_waits_for_approval(monkeypatch):
    import bot.commands
    monkeypatch.setattr(bot.commands, "set_admin_group_commands", AsyncMock())
    added, _ = _membership_handlers()
    event = _membership_event(user_id=7)
    kwargs = _membership_kwargs(approval=True)

    await added(event, **kwargs)

    kwargs["admin_service"].request_group_approval.assert_awaited_once_with(-100555, "Test & Group", 7)
    kwargs["admin_service"].add_or_update_group.assert_not_awaited()
    calls = event.bot.send_message.call_args_list
    # Notice in the group, then the request to the admin
    assert calls[0].args == (-100555, mr.PENDING_GROUP_TEXT)
    assert calls[1].args[0] == ADMIN_ID
    assert "Бот не работает в группе, пока вы не разрешите" in calls[1].args[1]
    buttons = calls[1].kwargs["reply_markup"].inline_keyboard[0]
    assert [b.callback_data for b in buttons] == ["grp:allow:-100555", "grp:leave:-100555"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_group_added_by_admin_is_enabled(monkeypatch):
    import bot.commands
    monkeypatch.setattr(bot.commands, "set_admin_group_commands", AsyncMock())
    added, _ = _membership_handlers()
    event = _membership_event(user_id=ADMIN_ID)
    kwargs = _membership_kwargs(approval=True)

    await added(event, **kwargs)

    kwargs["admin_service"].request_group_approval.assert_not_awaited()
    kwargs["admin_service"].add_or_update_group.assert_awaited_once_with(
        chat_id=-100555, title="Test & Group", enabled=True,
    )
    kwargs["admin_service"].toggle_group.assert_awaited_once_with(-100555, enabled=True)
    event.bot.send_message.assert_not_awaited()


def _decision_callback(data, user_id=ADMIN_ID):
    callback = MagicMock()
    callback.data = data
    callback.from_user = MagicMock(id=user_id)
    callback.answer = AsyncMock()
    callback.bot = AsyncMock()
    callback.message = MagicMock(html_text="request")
    callback.message.edit_text = AsyncMock()
    return callback


@pytest.mark.asyncio
@pytest.mark.unit
async def test_admin_allows_waiting_group():
    from types import SimpleNamespace
    admin_service = MagicMock()
    admin_service.get_group = AsyncMock(return_value=SimpleNamespace(chat_id=-100555))
    admin_service.toggle_group = AsyncMock()
    callback = _decision_callback("grp:allow:-100555")

    await mr.on_group_request_decision(
        callback, admin_service, config=SimpleNamespace(admin_id=ADMIN_ID), settings_service=None,
    )

    admin_service.toggle_group.assert_awaited_once_with(-100555, enabled=True)
    callback.bot.send_message.assert_awaited_once()
    assert callback.bot.send_message.call_args.args == (-100555, mr.APPROVED_GROUP_TEXT)
    assert callback.message.edit_text.call_args.kwargs["reply_markup"] is None


@pytest.mark.asyncio
@pytest.mark.unit
async def test_admin_makes_bot_leave_waiting_group(monkeypatch):
    from types import SimpleNamespace
    import bot.group_actions
    leave = AsyncMock()
    monkeypatch.setattr(bot.group_actions, "leave_group", leave)
    admin_service = MagicMock()
    admin_service.get_group = AsyncMock(return_value=SimpleNamespace(chat_id=-100555))
    callback = _decision_callback("grp:leave:-100555")

    await mr.on_group_request_decision(
        callback, admin_service, config=SimpleNamespace(admin_id=ADMIN_ID), settings_service=None,
    )

    leave.assert_awaited_once_with(callback.bot, admin_service, -100555)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_only_admin_decides_on_groups():
    from types import SimpleNamespace
    admin_service = MagicMock()
    admin_service.toggle_group = AsyncMock()
    callback = _decision_callback("grp:allow:-100555", user_id=7)

    await mr.on_group_request_decision(
        callback, admin_service, config=SimpleNamespace(admin_id=ADMIN_ID), settings_service=None,
    )

    admin_service.toggle_group.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_group_request_storage(tmp_path):
    from database.connection import DatabaseConnection
    from database.repository import GroupRepository
    from services.admin_service import AdminService

    db = DatabaseConnection(str(tmp_path / "bot.db"))
    await db.init_db()
    try:
        service = AdminService(MagicMock(), MagicMock(), MagicMock(), GroupRepository(db))
        await service.request_group_approval(-100555, "Группа", 7)
        assert await service.is_group_pending(-100555) is True
        assert await service.is_group_enabled(-100555) is False
        assert await service.pending_group_ids() == {-100555}
        # A title change keeps the group off
        await service.add_or_update_group(-100555, "Новое имя")
        assert await service.is_group_enabled(-100555) is False
        await service.toggle_group(-100555, enabled=True)
        assert await service.is_group_pending(-100555) is False
        assert await service.is_group_enabled(-100555) is True
        await service.request_group_approval(-100777, "Другая", 8)
        await GroupRepository(db).delete(-100777)
        assert await service.pending_group_ids() == set()
    finally:
        await db.close()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_notification_failure_does_not_break_handler(monkeypatch):
    import bot.commands
    monkeypatch.setattr(bot.commands, "set_admin_group_commands", AsyncMock())
    _, removed = _membership_handlers()
    event = _membership_event(user_id=7)
    event.bot.send_message.side_effect = RuntimeError("bot was blocked by the user")
    kwargs = _membership_kwargs()

    await removed(event, **kwargs)

    kwargs["admin_service"].remove_group.assert_awaited_once_with(-100555)
