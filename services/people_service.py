"""
Directory of people known to the bot: message authors, their aliases and gender.

Used by the admin panel and the Mini App to pick a person from a list (or by
@username / id) and edit aliases and gender with structured operations.
"""
import logging
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from services.alias_service import MAX_ALIAS_LENGTH, MAX_ALIASES_PER_USER, parse_aliases
from utils.i18n import LocalizedError


logger = logging.getLogger(__name__)

GENDERS = ("f", "m")


class PeopleService:
    """Business logic of the people directory (independent of Telegram types)."""

    def __init__(self, message_repository, alias_repository, gender_repository):
        self.message_repository = message_repository
        self.alias_repository = alias_repository
        self.gender_repository = gender_repository
        # The bot's own saved answers are not a person to edit
        self.excluded_user_ids: set = set()

    async def directory(self) -> List[Dict]:
        """
        Everyone the bot knows, most active first.

        Each item: user_id, name, message_count, last_seen, aliases, gender.
        """
        people: Dict[int, Dict] = {}

        def entry(user_id: int) -> Dict:
            if user_id not in people:
                people[user_id] = {
                    "user_id": user_id, "name": None, "message_count": 0,
                    "last_seen": None, "aliases": [], "gender": None,
                }
            return people[user_id]

        for row in await self.message_repository.get_user_directory():
            person = entry(row["user_id"])
            person["name"] = row["username"]
            person["message_count"] = row["message_count"]
            person["last_seen"] = row["last_seen"]
        for row in await self.alias_repository.get_all():
            person = entry(row["user_id"])
            person["aliases"] = row["aliases"]
            person["name"] = person["name"] or row["username"]
        for row in await self.gender_repository.get_all():
            person = entry(row["user_id"])
            person["gender"] = row["gender"]
            person["name"] = person["name"] or row["username"]

        result = []
        for user_id, person in people.items():
            if user_id in self.excluded_user_ids:
                continue
            person["name"] = person["name"] or str(user_id)
            result.append(person)
        result.sort(key=lambda p: (-p["message_count"], p["name"].lstrip("@").lower()))
        return result

    async def get(self, user_id: int) -> Dict:
        """One person (also for an id that the bot has never seen)."""
        for person in await self.directory():
            if person["user_id"] == user_id:
                return person
        return {
            "user_id": user_id, "name": str(user_id), "message_count": 0,
            "last_seen": None, "aliases": [], "gender": None,
        }

    async def resolve(self, ref: str) -> Optional[int]:
        """Return the user id for '@username' or a numeric id, or None if unknown."""
        ref = (ref or "").strip().rstrip(",;")
        if not ref:
            return None
        if ref.lstrip("-").isdigit():
            return int(ref)
        found = await self.alias_repository.find_user(ref)
        return found[0] if found else None

    @staticmethod
    def search(people: Iterable[Dict], query: str) -> List[Dict]:
        """Filter by name, alias or id (case-insensitive substring, '@' optional)."""
        needle = (query or "").strip().lstrip("@").casefold()
        if not needle:
            return list(people)
        result = []
        for person in people:
            haystack = [person["name"].lstrip("@"), str(person["user_id"]), *person["aliases"]]
            if any(needle in item.casefold() for item in haystack):
                result.append(person)
        return result

    @staticmethod
    def _storage_name(name: str) -> Optional[str]:
        """Keep only real @usernames: they are used to resolve the person later."""
        return name if name.startswith("@") else None

    async def add_aliases(self, user_id: int, text: str) -> Dict:
        """
        Add comma-separated aliases. Existing ones (case-insensitive) are skipped.

        Raises:
            ValueError: with a message for the admin.
        """
        new = parse_aliases(text)
        if not new:
            raise LocalizedError("Не указаны алиасы.")
        too_long = [a for a in new if len(a) > MAX_ALIAS_LENGTH]
        if too_long:
            raise LocalizedError(
                "Слишком длинный алиас (больше {limit} символов): {alias}",
                limit=MAX_ALIAS_LENGTH, alias=too_long[0],
            )
        person = await self.get(user_id)
        current_keys = {a.casefold() for a in person["aliases"]}
        added = [a for a in new if a.casefold() not in current_keys]
        updated = person["aliases"] + added
        if len(updated) > MAX_ALIASES_PER_USER:
            raise LocalizedError(
                "Слишком много алиасов: максимум {limit} на пользователя.",
                limit=MAX_ALIASES_PER_USER,
            )
        if added:
            await self.alias_repository.set(user_id, updated, self._storage_name(person["name"]))
            logger.info("User aliases added", extra={"user_id": user_id, "added": len(added)})
        person["aliases"] = updated
        return person

    async def remove_alias(self, user_id: int, alias: str) -> Dict:
        person = await self.get(user_id)
        key = alias.casefold()
        updated = [a for a in person["aliases"] if a.casefold() != key]
        if len(updated) != len(person["aliases"]):
            await self.alias_repository.set(user_id, updated, self._storage_name(person["name"]))
            logger.info("User alias removed", extra={"user_id": user_id})
        person["aliases"] = updated
        return person

    async def clear_aliases(self, user_id: int) -> Dict:
        await self.alias_repository.delete(user_id)
        logger.info("User aliases cleared", extra={"user_id": user_id})
        person = await self.get(user_id)
        person["aliases"] = []
        return person

    async def set_gender(self, user_id: int, gender: Optional[str]) -> Dict:
        """Set 'f' / 'm', or None to clear."""
        if gender is not None and gender not in GENDERS:
            raise LocalizedError("Пол: f, m или пусто.")
        person = await self.get(user_id)
        if gender is None:
            await self.gender_repository.delete(user_id)
        else:
            await self.gender_repository.set(user_id, gender, self._storage_name(person["name"]))
        logger.info("User gender changed", extra={"user_id": user_id, "gender": gender})
        person["gender"] = gender
        return person


def format_last_seen(value: Optional[datetime]) -> str:
    return value.strftime("%d.%m.%Y") if value else "—"
