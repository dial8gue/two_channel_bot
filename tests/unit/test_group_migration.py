"""Tests for group -> supergroup migration (chat_id change)."""
import pytest
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

from aiogram.enums import ChatType

from bot.middlewares.group_check_middleware import GroupCheckMiddleware
from bot.routers.migration_router import on_group_migrated
from database.connection import DatabaseConnection
from database.models import GroupModel, MessageModel
from database.repository import (
    CacheRepository, ConfigRepository, GroupRepository, MessageRepository,
)
from services.admin_service import AdminService


OLD = -5311221332
NEW = -1004390217095


@pytest.fixture
async def db(tmp_path):
    conn = DatabaseConnection(str(tmp_path / "t.db"))
    await conn.init_db()
    yield conn
    await conn.close()


@pytest.fixture
def repos(db):
    return MessageRepository(db), GroupRepository(db)


@pytest.fixture
def service(db, repos):
    messages, groups = repos
    return AdminService(messages, ConfigRepository(db), CacheRepository(db), groups)


def _msg(mid, chat_id):
    return MessageModel(
        message_id=mid, chat_id=chat_id, user_id=1, username="u", text="t",
        timestamp=datetime(2026, 1, 1, 12, 0),
    )


async def _chat_ids(messages):
    return sorted(c["chat_id"] for c in await messages.get_distinct_chats())


async def test_migrate_moves_messages_and_removes_old_group(service, repos):
    messages, groups = repos
    await groups.add_or_update(GroupModel(chat_id=OLD, title="Конфа", is_enabled=True))
    await messages.create(_msg(1, OLD))
    await messages.create(_msg(2, OLD))

    await service.migrate_group(OLD, NEW, "Конфа")

    assert await groups.get(OLD) is None
    new_group = await groups.get(NEW)
    assert new_group is not None and new_group.title == "Конфа"
    assert await _chat_ids(messages) == [NEW]
    assert await messages.count() == 2


async def test_migrate_keeps_disabled_state(service, repos):
    _, groups = repos
    await groups.add_or_update(GroupModel(chat_id=OLD, title="Конфа", is_enabled=False))

    await service.migrate_group(OLD, NEW, "Конфа")

    assert (await groups.get(NEW)).is_enabled is False


async def test_migrate_when_new_group_already_registered(service, repos):
    """Real case: new supergroup got registered by a message before cleanup."""
    messages, groups = repos
    await groups.add_or_update(GroupModel(chat_id=OLD, title="Конфа", is_enabled=True))
    await groups.add_or_update(GroupModel(chat_id=NEW, title="Конфа", is_enabled=True))
    await messages.create(_msg(1, OLD))
    await messages.create(_msg(1, NEW))  # same message_id in both chats
    await messages.create(_msg(2, NEW))

    await service.migrate_group(OLD, NEW, "Конфа")

    assert [g.chat_id for g in await groups.get_all()] == [NEW]
    assert await _chat_ids(messages) == [NEW]
    assert await messages.count() == 2


async def test_migrate_is_idempotent(service, repos):
    _, groups = repos
    await groups.add_or_update(GroupModel(chat_id=OLD, title="Конфа", is_enabled=True))

    await service.migrate_group(OLD, NEW, "Конфа")
    await service.migrate_group(OLD, NEW, "Конфа")

    assert [g.chat_id for g in await groups.get_all()] == [NEW]


def _service_message(chat_id, migrate_to=None, migrate_from=None):
    msg = MagicMock()
    msg.chat.id = chat_id
    msg.chat.title = "Конфа"
    msg.chat.type = ChatType.SUPERGROUP
    msg.migrate_to_chat_id = migrate_to
    msg.migrate_from_chat_id = migrate_from
    msg.text = None
    return msg


@pytest.mark.parametrize("msg", [
    _service_message(OLD, migrate_to=NEW),
    _service_message(NEW, migrate_from=OLD),
])
async def test_handler_resolves_old_and_new_ids(msg):
    admin_service = MagicMock()
    admin_service.migrate_group = AsyncMock()

    await on_group_migrated(msg, admin_service)

    admin_service.migrate_group.assert_awaited_once_with(OLD, NEW, "Конфа")


async def test_middleware_lets_migration_through_disabled_group():
    admin_service = MagicMock()
    admin_service.is_group_enabled = AsyncMock(return_value=False)
    handler = AsyncMock(return_value="handled")

    result = await GroupCheckMiddleware()(
        handler, _service_message(OLD, migrate_to=NEW), {"admin_service": admin_service}
    )

    assert result == "handled"
    handler.assert_awaited_once()
