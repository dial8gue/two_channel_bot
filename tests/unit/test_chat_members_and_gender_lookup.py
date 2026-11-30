"""Tests for group membership filtering and @username lookup for genders."""
import pytest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest

from database.connection import DatabaseConnection
from database.models import MessageModel
from database.repository import MessageRepository, UserGenderRepository, UserAliasRepository
from services.gender_service import GenderService
from utils.chat_members import filter_members, make_member_check


@pytest.fixture
async def db(tmp_path):
    conn = DatabaseConnection(str(tmp_path / "t.db"))
    await conn.init_db()
    yield conn
    await conn.close()


async def _save(db, user_id, username):
    await MessageRepository(db).create(MessageModel(
        message_id=user_id, chat_id=-1, user_id=user_id, username=username,
        text="hi", timestamp=datetime.now()
    ))


# ---------- @username lookup for genders ----------

@pytest.mark.unit
async def test_gender_lookup_matches_names_without_at(db):
    repo = UserGenderRepository(db)
    await _save(db, 10, "Daniel_Zibelin")  # old rows: no leading '@'
    await _save(db, 20, "@kate")
    assert await repo.find_user_id_by_username("@daniel_zibelin") == 10
    assert await repo.find_user_id_by_username("Daniel_Zibelin") == 10
    assert await repo.find_user_id_by_username("@KATE") == 20
    assert await repo.find_user_id_by_username("@") is None

    text = await GenderService(repo).handle_command(1, "@admin", True, "@Daniel_Zibelin m")
    assert "мужской" in text
    assert await repo.get(10) == "m"


@pytest.mark.unit
async def test_gender_lookup_falls_back_to_aliases_table(db):
    await UserAliasRepository(db).set(30, ["Петя"], "@petya")
    assert await UserGenderRepository(db).find_user_id_by_username("@petya") == 30


# ---------- /genders in a group ----------

@pytest.mark.unit
async def test_genders_list_filtered_by_members(db):
    repo = UserGenderRepository(db)
    await repo.set(10, "f", "@kate")
    await repo.set(20, "m", "@vasya")
    svc = GenderService(repo)

    async def only_kate(user_id):
        return user_id == 10

    text = await svc.format_list(only_kate)
    assert "Заданный пол участников группы (1)" in text
    assert "@kate (10): женский" in text and "@vasya" not in text

    async def nobody(user_id):
        return False

    assert "У участников этой группы пол не задан" in await svc.format_list(nobody)
    assert "Заданный пол (2)" in await svc.format_list()


# ---------- membership predicate ----------

def _bot(**by_user):
    async def get_chat_member(chat_id, user_id):
        value = by_user[f"u{user_id}"]
        if isinstance(value, Exception):
            raise value
        return value
    bot = AsyncMock()
    bot.get_chat_member.side_effect = get_chat_member
    return bot


@pytest.mark.unit
async def test_make_member_check_statuses():
    bad = TelegramBadRequest(method=None, message="Bad Request: user not found")
    bot = _bot(
        u1=SimpleNamespace(status="member"),
        u2=SimpleNamespace(status="administrator"),
        u3=SimpleNamespace(status="creator"),
        u4=SimpleNamespace(status="left"),
        u5=SimpleNamespace(status="kicked"),
        u6=SimpleNamespace(status="restricted", is_member=True),
        u7=SimpleNamespace(status="restricted", is_member=False),
        u8=bad,
    )
    check = make_member_check(bot, -100)
    results = {uid: await check(uid) for uid in range(1, 9)}
    assert results == {1: True, 2: True, 3: True, 4: False, 5: False, 6: True, 7: False, 8: False}


@pytest.mark.unit
async def test_filter_members_keeps_rows_on_failure():
    rows = [{"user_id": 1}, {"user_id": 2}, {"user_id": 3}]

    async def check(user_id):
        if user_id == 3:
            raise RuntimeError("network")
        return user_id == 1

    assert await filter_members(rows, check) == [{"user_id": 1}, {"user_id": 3}]
    assert await filter_members(rows, None) == rows
