"""Tests of the people directory (aliases and gender editing)."""
from datetime import datetime, timedelta

import pytest

from database.connection import DatabaseConnection
from database.models import MessageModel
from database.repository import MessageRepository, UserAliasRepository, UserGenderRepository
from services.people_service import PeopleService

BOT_ID = 999


class FakeRepos:
    """In-memory replacements of the three repositories (for panel / API tests)."""

    def __init__(self, authors=None, aliases=None, genders=None):
        # authors: {user_id: (username, message_count)}
        self.authors = dict(authors or {})
        self.aliases = {uid: list(v) for uid, v in (aliases or {}).items()}
        self.genders = dict(genders or {})
        self.message = self
        self.alias = _AliasRepo(self)
        self.gender = _GenderRepo(self)

    async def get_user_directory(self):
        return [
            {"user_id": uid, "username": name, "message_count": count,
             "last_seen": datetime(2026, 12, 1)}
            for uid, (name, count) in self.authors.items()
        ]

    def service(self):
        return PeopleService(self, self.alias, self.gender)


class _AliasRepo:
    def __init__(self, repos):
        self.repos = repos

    async def get_all(self):
        return [{"user_id": uid, "aliases": a, "username": None} for uid, a in self.repos.aliases.items()]

    async def set(self, user_id, aliases, username=None):
        if aliases:
            self.repos.aliases[user_id] = list(aliases)
        else:
            self.repos.aliases.pop(user_id, None)

    async def delete(self, user_id):
        self.repos.aliases.pop(user_id, None)

    async def find_user(self, username):
        bare = username.lstrip("@").lower()
        for uid, (name, _) in self.repos.authors.items():
            if name.lstrip("@").lower() == bare:
                return uid, name
        return None


class _GenderRepo:
    def __init__(self, repos):
        self.repos = repos

    async def get_all(self):
        return [{"user_id": uid, "gender": g, "username": None} for uid, g in self.repos.genders.items()]

    async def set(self, user_id, gender, username=None):
        self.repos.genders[user_id] = gender

    async def delete(self, user_id):
        self.repos.genders.pop(user_id, None)


@pytest.fixture
async def db(tmp_path):
    conn = DatabaseConnection(str(tmp_path / "people.db"))
    await conn.init_db()
    yield conn
    await conn.close()


@pytest.fixture
async def service(db):
    messages = MessageRepository(db)
    start = datetime(2026, 12, 1, 12, 0)
    rows = [
        (1, 10, "@kate_old"), (2, 10, "@kate"), (3, 10, "@kate"),
        (4, 20, "Иван"),
        (5, BOT_ID, "@the_bot"),
    ]
    for i, (mid, uid, name) in enumerate(rows):
        await messages.create(MessageModel(
            message_id=mid, chat_id=-1, user_id=uid, username=name, text="t",
            timestamp=start + timedelta(minutes=i),
        ))
    aliases, genders = UserAliasRepository(db), UserGenderRepository(db)
    await aliases.set(30, ["Петя"], "@petya")  # never wrote a message
    await genders.set(20, "m")
    people = PeopleService(messages, aliases, genders)
    people.excluded_user_ids.add(BOT_ID)
    return people


@pytest.mark.unit
class TestDirectory:
    async def test_merges_sources_and_uses_latest_name(self, service):
        people = await service.directory()
        by_id = {p["user_id"]: p for p in people}
        assert set(by_id) == {10, 20, 30}
        assert by_id[10]["name"] == "@kate"
        assert by_id[10]["message_count"] == 3
        assert by_id[10]["last_seen"] == datetime(2026, 12, 1, 12, 2)
        assert by_id[20]["gender"] == "m"
        assert by_id[30]["name"] == "@petya" and by_id[30]["aliases"] == ["Петя"]
        # Most active first
        assert [p["user_id"] for p in people] == [10, 20, 30]

    async def test_search(self, service):
        people = await service.directory()
        assert [p["user_id"] for p in service.search(people, "@KAT")] == [10]
        assert [p["user_id"] for p in service.search(people, "пет")] == [30]
        assert [p["user_id"] for p in service.search(people, "20")] == [20]
        assert len(service.search(people, "")) == 3

    async def test_resolve(self, service):
        assert await service.resolve("@kate") == 10
        assert await service.resolve("kate_old") == 10  # older names still resolve
        assert await service.resolve("12345") == 12345
        assert await service.resolve("@nobody") is None
        assert await service.resolve("") is None

    async def test_unknown_id_gets_a_blank_card(self, service):
        person = await service.get(777)
        assert person["name"] == "777" and person["aliases"] == [] and person["gender"] is None


@pytest.mark.unit
class TestEditing:
    async def test_add_aliases_skips_duplicates(self, service):
        await service.add_aliases(10, "Катя, Кети")
        person = await service.add_aliases(10, "кати, КАТЯ, Катюха")
        assert person["aliases"] == ["Катя", "Кети", "кати", "Катюха"]
        assert (await service.get(10))["aliases"] == person["aliases"]

    @pytest.mark.parametrize("text,error", [(" , ", "Не указаны"), ("я" * 51, "Слишком длинный")])
    async def test_add_aliases_validation(self, service, text, error):
        with pytest.raises(ValueError, match=error):
            await service.add_aliases(10, text)

    async def test_remove_and_clear(self, service):
        await service.add_aliases(10, "Катя, Кети")
        person = await service.remove_alias(10, "кети")
        assert person["aliases"] == ["Катя"]
        person = await service.clear_aliases(10)
        assert person["aliases"] == []
        assert (await service.get(10))["aliases"] == []

    async def test_gender(self, service):
        assert (await service.set_gender(10, "f"))["gender"] == "f"
        assert (await service.get(10))["gender"] == "f"
        assert (await service.set_gender(10, None))["gender"] is None
        assert (await service.get(10))["gender"] is None
        with pytest.raises(ValueError):
            await service.set_gender(10, "x")
