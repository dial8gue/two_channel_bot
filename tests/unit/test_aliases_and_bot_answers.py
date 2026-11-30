"""Tests for user aliases, saved bot answers and reply labels in prompts."""
import pytest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

from database.connection import DatabaseConnection
from database.models import MessageModel
from database.repository import MessageRepository, UserAliasRepository
from openai_client.client import OpenAIClient
from openai_client.prompts import (
    build_aliases_block,
    build_analysis_user_prompt,
    build_question_user_prompt,
    build_analysis_system_prompt,
    build_question_with_context_system_prompt,
)
from services.alias_service import (
    AliasService, parse_aliases, ACTION_ADD, ACTION_REMOVE, ACTION_CLEAR, ACTION_SHOW,
)
from services.analysis_service import AnalysisService

BOT_ID = 999
CHAT = -1


@pytest.fixture
async def db(tmp_path):
    conn = DatabaseConnection(str(tmp_path / "t.db"))
    await conn.init_db()
    yield conn
    await conn.close()


@pytest.fixture
async def repo(db):
    return UserAliasRepository(db)


@pytest.fixture
def service(repo):
    return AliasService(repo)


def _msg(mid, uid, name, text="t", reply_to=None, minutes=0):
    return MessageModel(
        message_id=mid, chat_id=CHAT, user_id=uid, username=name, text=text,
        timestamp=datetime(2026, 1, 1, 12, 0) + timedelta(minutes=minutes),
        reply_to_message_id=reply_to,
    )


def _client(bot_id=BOT_ID):
    client = OpenAIClient.__new__(OpenAIClient)
    client.timezone = None
    client.bot_user_id = bot_id
    return client


# ---------- parsing / repository ----------

@pytest.mark.unit
def test_parse_aliases_splits_strips_and_dedupes():
    assert parse_aliases(' Катя, кети ;«Катюха»\n  Дядя   Вася ,, КАТЯ ') == [
        "Катя", "кети", "Катюха", "Дядя Вася"
    ]
    assert parse_aliases("") == []


@pytest.mark.unit
async def test_repository_roundtrip(repo):
    await repo.set(1, ["Катя", "Кети"], "@kate")
    await repo.set(2, ["Вася"])
    assert await repo.get(1) == ["Катя", "Кети"]
    assert await repo.get_many([1, 2, 3]) == {1: ["Катя", "Кети"], 2: ["Вася"]}
    rows = await repo.get_all()
    assert {r["user_id"] for r in rows} == {1, 2}
    await repo.set(1, [])  # empty list removes the record
    assert await repo.get(1) == []
    await repo.delete(2)
    assert await repo.get_many([2]) == {}


@pytest.mark.unit
async def test_find_user_with_and_without_at(db, repo):
    msg_repo = MessageRepository(db)
    await msg_repo.create(_msg(1, 10, "@Kate"))
    await msg_repo.create(_msg(2, 20, "vasya"))  # old rows were stored without '@'
    assert await repo.find_user("@kate") == (10, "@Kate")
    assert await repo.find_user("@VASYA") == (20, "vasya")
    assert await repo.find_user("@nobody") is None


@pytest.mark.unit
async def test_get_authors(db):
    msg_repo = MessageRepository(db)
    await msg_repo.create(_msg(1, 10, "@a"))
    await msg_repo.create(_msg(2, BOT_ID, "@bot"))
    assert await msg_repo.get_authors(CHAT, [1, 2, 3]) == {1: (10, "@a"), 2: (BOT_ID, "@bot")}
    assert await msg_repo.get_authors(CHAT, []) == {}


# ---------- alias commands ----------

@pytest.mark.unit
async def test_add_skips_existing_case_insensitive(service, repo):
    text = await service.handle_command(ACTION_ADD, "Катя, Кети", reply_target=(10, "@kate"))
    assert "Добавлено для @kate: Катя, Кети" in text
    text = await service.handle_command(ACTION_ADD, "катя, Катюха", reply_target=(10, "@kate"))
    assert "Добавлено для @kate: Катюха" in text
    assert "Уже были: катя" in text
    assert await repo.get(10) == ["Катя", "Кети", "Катюха"]
    text = await service.handle_command(ACTION_ADD, "КЕТИ", reply_target=(10, "@kate"))
    assert "Добавлено" not in text and "Уже были: КЕТИ" in text


@pytest.mark.unit
async def test_add_by_username_and_id(db, service, repo):
    await MessageRepository(db).create(_msg(1, 10, "@kate"))
    await service.handle_command(ACTION_ADD, "@kate Катя, Кети")
    assert await repo.get(10) == ["Катя", "Кети"]
    await service.handle_command(ACTION_ADD, "77 Вася")
    assert await repo.get(77) == ["Вася"]
    text = await service.handle_command(ACTION_ADD, "@ghost Призрак")
    assert "Не знаю пользователя @ghost" in text
    text = await service.handle_command(ACTION_ADD, "Катя")
    assert "Не указан пользователь" in text


@pytest.mark.unit
async def test_remove_clear_and_show(service, repo):
    await repo.set(10, ["Катя", "Кети", "Катюха"], "@kate")
    text = await service.handle_command(ACTION_REMOVE, "кети, Нет", reply_target=(10, "@kate"))
    assert "Удалено у @kate: Кети" in text and "Не найдено: Нет" in text
    assert await repo.get(10) == ["Катя", "Катюха"]
    assert "Алиасы @kate: Катя, Катюха" in await service.handle_command(
        ACTION_SHOW, "", reply_target=(10, "@kate"))
    assert "@kate (10): Катя, Катюха" in await service.handle_command(ACTION_SHOW, "")
    await service.handle_command(ACTION_CLEAR, "", reply_target=(10, "@kate"))
    assert await repo.get(10) == []
    assert "алиасов нет" in await service.handle_command(ACTION_SHOW, "", reply_target=(10, "@kate"))


# ---------- prompts ----------

@pytest.mark.unit
def test_aliases_block_in_prompts():
    assert build_aliases_block({}) == ""
    block = build_aliases_block({"@kate": ["Катя", "Кети"]})
    assert "- @kate: Катя, Кети" in block
    assert block in build_analysis_user_prompt("msgs", "", block)
    assert block in build_question_user_prompt("q", "ctx", aliases_block=block)
    assert "ИМЕНА И ПРОЗВИЩА" not in build_analysis_user_prompt("msgs")
    for prompt in (build_analysis_system_prompt(), build_question_with_context_system_prompt()):
        assert "(в ответ боту)" in prompt and "ТЫ (бот)" in prompt


# ---------- formatting ----------

@pytest.mark.unit
def test_context_labels_bot_and_replies_to_bot():
    client = _client()
    client.inline_context_messages = 10
    msgs = [
        _msg(1, 10, "@kate", "вопрос боту"),
        _msg(2, BOT_ID, "@bot", "ответ", reply_to=1, minutes=1),
        _msg(3, 10, "@kate", "спорю с ботом", reply_to=2, minutes=2),
        _msg(4, 20, "@vasya", "старое", reply_to=500, minutes=3),
    ]
    text = client._get_context_messages_text(msgs, reply_authors={500: (10, "@kate")})
    lines = text.split("\n")
    assert lines[1].endswith("ТЫ (бот) (в ответ на @kate): ответ")
    assert lines[2].endswith("@kate (в ответ боту): спорю с ботом")
    assert lines[3].endswith("@vasya (в ответ на @kate): старое")


@pytest.mark.unit
def test_analysis_reply_to_bot_from_db():
    client = _client()
    msgs = [_msg(3, 10, "@kate", "спорю", reply_to=2), _msg(4, 20, "@vasya", "x", reply_to=77)]
    text = client._format_messages_for_prompt(msgs, reply_authors={2: (BOT_ID, "@bot")})
    assert "@kate (в ответ боту): спорю" in text
    assert "@vasya: x" in text  # unknown target: no label


@pytest.mark.unit
def test_without_bot_id_bot_is_regular_author():
    client = _client(bot_id=None)
    text = client._format_messages_for_prompt([_msg(1, BOT_ID, "@bot", "hi")])
    assert "@bot: hi" in text


# ---------- analysis service ----------

def _service(msg_repo, client, alias_repo=None):
    cache = AsyncMock()
    cache.get.return_value = None
    return AnalysisService(
        message_repository=msg_repo, openai_client=client, cache_manager=cache,
        debounce_manager=AsyncMock(), debounce_interval_seconds=1, cache_ttl_minutes=1,
        analysis_period_hours=1, user_alias_repository=alias_repo,
    )


@pytest.mark.unit
async def test_analysis_drops_bot_messages_and_passes_aliases_and_reply_authors(db, repo):
    msg_repo = MessageRepository(db)
    bot_msg = _msg(2, BOT_ID, "@bot", "ответ бота")
    user_msg = _msg(3, 10, "@kate", "спорю", reply_to=2, minutes=1)
    for m in (bot_msg, user_msg):
        await msg_repo.create(m)
    await repo.set(10, ["Катя"], "@kate")

    msg_repo_mock = AsyncMock(wraps=msg_repo)
    msg_repo_mock.get_by_period.return_value = [bot_msg, user_msg]
    client = AsyncMock()
    client.bot_user_id = BOT_ID
    client.analyze_messages.return_value = "res"
    svc = _service(msg_repo_mock, client, repo)

    await svc.analyze_messages_with_debounce(1, CHAT, 1, "anal", bypass_debounce=True)
    client.analyze_messages.assert_awaited_once_with(
        [user_msg],
        aliases={"@kate": ["Катя"]},
        reply_authors={2: (BOT_ID, "@bot")},
    )
    assert svc._generate_cache_key([user_msg], None, {"@kate": ["Катя"]}) != \
        svc._generate_cache_key([user_msg])


@pytest.mark.unit
async def test_analysis_with_only_bot_messages_reports_no_messages():
    msg_repo = AsyncMock()
    msg_repo.get_by_period.return_value = [_msg(2, BOT_ID, "@bot")]
    client = AsyncMock()
    client.bot_user_id = BOT_ID
    svc = _service(msg_repo, client)
    result, _ = await svc.analyze_messages_with_debounce(1, CHAT, 1, "anal", bypass_debounce=True)
    assert "Нет сообщений" in result
    client.analyze_messages.assert_not_awaited()


@pytest.mark.unit
async def test_save_bot_answer(db):
    msg_repo = MessageRepository(db)
    client = AsyncMock()
    client.bot_user_id = BOT_ID
    svc = _service(msg_repo, client)
    await svc.save_bot_answer(CHAT, 50, "ответ", datetime(2026, 1, 1), 49, "two_channel_bot")
    assert await msg_repo.get_authors(CHAT, [50]) == {50: (BOT_ID, "@two_channel_bot")}

    client.bot_user_id = None  # bot id unknown: nothing is saved
    await svc.save_bot_answer(CHAT, 51, "ответ", datetime(2026, 1, 1), None, "x")
    assert await msg_repo.get_authors(CHAT, [51]) == {}


@pytest.mark.unit
async def test_group_list_shows_only_members(service, repo):
    await repo.set(10, ["Катя"], "@kate")
    await repo.set(20, ["Вася"], "@vasya")
    await repo.set(30, ["Петя"], "@petya")

    async def member_check(user_id):
        if user_id == 30:
            raise RuntimeError("telegram is down")  # failed check keeps the user
        return user_id == 10

    text = await service.handle_command(ACTION_SHOW, "", member_check=member_check)
    assert "Алиасы участников группы (2)" in text
    assert "@kate (10)" in text and "@petya (30)" in text and "@vasya" not in text

    async def nobody(user_id):
        return False

    assert "У участников этой группы алиасов нет" in await service.handle_command(
        ACTION_SHOW, "", member_check=nobody)
    # Explicit target ignores the filter; private chat (no filter) shows everyone
    assert "Алиасы @vasya: Вася" in await service.handle_command(
        ACTION_SHOW, "", reply_target=(20, "@vasya"), member_check=nobody)
    assert "Алиасы (3)" in await service.handle_command(ACTION_SHOW, "")
