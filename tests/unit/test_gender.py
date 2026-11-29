"""Tests for user gender storage, command logic and prompt integration."""
import pytest
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

from database.connection import DatabaseConnection
from database.models import MessageModel
from database.repository import MessageRepository, UserGenderRepository
from openai_client.prompts import build_genders_block, build_analysis_user_prompt, build_question_user_prompt
from services.analysis_service import AnalysisService
from services.gender_service import GenderService, parse_gender_token


@pytest.fixture
async def db(tmp_path):
    conn = DatabaseConnection(str(tmp_path / "t.db"))
    await conn.init_db()
    yield conn
    await conn.close()


@pytest.fixture
async def repo(db):
    return UserGenderRepository(db)


@pytest.fixture
def service(repo):
    return GenderService(repo)


async def _save_message(db, user_id, username):
    await MessageRepository(db).create(MessageModel(
        message_id=user_id, chat_id=-1, user_id=user_id, username=username,
        text="hi", timestamp=datetime.now()
    ))


@pytest.mark.unit
@pytest.mark.parametrize("token,expected", [
    ("f", "f"), ("F", "f"), ("ж", "f"), ("m", "m"), ("М", "m"), ("clear", "clear"), ("x", None),
])
def test_parse_gender_token(token, expected):
    assert parse_gender_token(token) == expected


@pytest.mark.unit
async def test_repository_set_get_overwrite_delete(repo):
    await repo.set(1, "f", "@a")
    await repo.set(2, "m")
    assert await repo.get(1) == "f"
    assert await repo.get_many([1, 2, 3]) == {1: "f", 2: "m"}
    await repo.set(1, "m")
    assert await repo.get(1) == "m"
    await repo.delete(1)
    assert await repo.get(1) is None
    with pytest.raises(ValueError):
        await repo.set(3, "x")


@pytest.mark.unit
async def test_user_sets_own_gender(service, repo):
    text = await service.handle_command(10, "@me", False, "f")
    assert "женский" in text
    assert await repo.get(10) == "f"


@pytest.mark.unit
async def test_user_cannot_set_other(service, repo):
    assert "Только админ" in await service.handle_command(10, "@me", False, "@other m")
    assert "Только админ" in await service.handle_command(10, "@me", False, "m", reply_target=(20, "@other"))
    assert await repo.get(20) is None


@pytest.mark.unit
async def test_user_can_name_himself(service, repo):
    await service.handle_command(10, "@me", False, "@Me m")
    assert await repo.get(10) == "m"


@pytest.mark.unit
async def test_admin_by_username_via_messages(service, repo, db):
    await _save_message(db, 55, "@Vasya")
    text = await service.handle_command(1, "@admin", True, "@vasya f")
    assert await repo.get(55) == "f"
    assert "@vasya" in text


@pytest.mark.unit
async def test_admin_by_reply_and_clear(service, repo):
    await service.handle_command(1, "@admin", True, "m", reply_target=(77, "@x"))
    assert await repo.get(77) == "m"
    await service.handle_command(1, "@admin", True, "clear", reply_target=(77, "@x"))
    assert await repo.get(77) is None


@pytest.mark.unit
async def test_admin_unknown_user_and_numeric_id(service, repo):
    assert "Не знаю" in await service.handle_command(1, "@admin", True, "@ghost f")
    await service.handle_command(1, "@admin", True, "123 f")
    assert await repo.get(123) == "f"


@pytest.mark.unit
async def test_invalid_args_show_usage(service):
    assert "Использование" in await service.handle_command(10, "@me", False, "zzz")


@pytest.mark.unit
def test_prompt_blocks():
    assert build_genders_block({}) == ""
    block = build_genders_block({"@a": "f", "@b": "m"})
    assert "@a: женский" in block and "@b: мужской" in block
    assert block in build_analysis_user_prompt("msgs", block)
    assert block in build_question_user_prompt("q", "ctx", genders_block=block)
    assert "ПОЛ УЧАСТНИКОВ" not in build_analysis_user_prompt("msgs")


@pytest.mark.unit
async def test_analysis_passes_genders_and_changes_cache_key(db):
    now = datetime.now()
    msgs = [MessageModel(message_id=1, chat_id=-1, user_id=5, username="@a", text="t", timestamp=now)]
    msg_repo = AsyncMock()
    msg_repo.get_by_period.return_value = msgs
    client = AsyncMock()
    client.analyze_messages.return_value = "res"
    cache = AsyncMock()
    cache.get.return_value = None
    gender_repo = UserGenderRepository(db)
    await gender_repo.set(5, "f")
    svc = AnalysisService(
        message_repository=msg_repo, openai_client=client, cache_manager=cache,
        debounce_manager=AsyncMock(), debounce_interval_seconds=1, cache_ttl_minutes=1,
        analysis_period_hours=1, user_gender_repository=gender_repo,
    )
    await svc.analyze_messages_with_debounce(1, -1, 1, "anal", bypass_debounce=True)
    client.analyze_messages.assert_awaited_once_with(msgs, genders={"@a": "f"})
    assert svc._generate_cache_key(msgs, {"@a": "f"}) != svc._generate_cache_key(msgs)
    assert svc._generate_cache_key(msgs) == svc._generate_cache_key(msgs, {})


@pytest.mark.unit
async def test_format_list(service):
    assert "не задан ни одному" in await service.format_list()
    await service.handle_command(10, "@me", False, "f")
    await service.handle_command(1, "@admin", True, "m", reply_target=(77, "Вася"))
    text = await service.format_list()
    assert "@me (10): женский" in text
    assert "без username (77): мужской" in text
