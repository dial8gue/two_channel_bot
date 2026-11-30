"""Service for names/nicknames of users (helps the model match "Катя" to @neurokatya26)."""
import asyncio
import logging
import re
from typing import Awaitable, Callable, List, Optional, Tuple

from database.repository import UserAliasRepository

logger = logging.getLogger(__name__)

ACTION_SHOW = "show"
ACTION_ADD = "add"
ACTION_REMOVE = "remove"
ACTION_CLEAR = "clear"

MAX_ALIAS_LENGTH = 50
MAX_ALIASES_PER_USER = 30

# Parallel membership checks when listing aliases of a group
MEMBER_CHECK_CONCURRENCY = 10

# Async predicate "is this user a member of the current chat?"
MemberCheck = Callable[[int], Awaitable[bool]]

USAGE = (
    "Алиасы — имена и прозвища, которыми участника называют в чате.\n\n"
    "/aliases — список всех алиасов\n"
    "/aliases @username — алиасы одного пользователя\n"
    "/set_alias @username Катя, Кети — добавить (через запятую)\n"
    "/del_alias @username Кети — удалить указанные\n"
    "/clear_alias @username — удалить все\n\n"
    "Вместо @username можно указать числовой id. В группе любую команду можно "
    "отправить ответом на сообщение пользователя, тогда @username не нужен: "
    "/set_alias Катя, Кети"
)

# Separators between aliases in a list: comma, semicolon or a new line
_SEPARATORS = re.compile(r"[,;\n]+")
_QUOTES = "\"'«»“”„"


def parse_aliases(text: str) -> List[str]:
    """
    Split "Катя, Кети; Катюха" into a list of aliases.

    Strips quotes and extra spaces, drops empty items and case-insensitive
    duplicates (the first spelling wins).
    """
    result: List[str] = []
    seen = set()
    for part in _SEPARATORS.split(text or ""):
        alias = " ".join(part.split()).strip(_QUOTES).strip()
        if not alias:
            continue
        key = alias.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(alias)
    return result


class AliasService:
    """Business logic of the alias commands (independent of Telegram types)."""

    def __init__(self, repository: UserAliasRepository):
        self.repository = repository

    async def handle_command(
        self,
        action: str,
        args: str,
        reply_target: Optional[Tuple[int, str]] = None,
        member_check: Optional[MemberCheck] = None
    ) -> str:
        """
        Process an alias command and return the text of the reply.

        Args:
            action: ACTION_SHOW, ACTION_ADD, ACTION_REMOVE or ACTION_CLEAR
            args: Text after the command
            reply_target: (user_id, display name) of the author of the replied message
            member_check: Optional predicate used by the full list to keep only
                members of the current chat (passed in groups)
        """
        args = (args or "").strip()
        target = reply_target
        rest = args
        if target is None and args:
            ref, _, tail = args.partition(" ")
            ref = ref.rstrip(",;")
            if ref.startswith("@") or ref.isdigit():
                target = await self._resolve_ref(ref)
                if target is None:
                    return (
                        f"Не знаю пользователя {ref}: его нет среди сохранённых сообщений. "
                        "Ответь командой на его сообщение."
                    )
                rest = tail.strip()

        if action == ACTION_SHOW:
            if target is None:
                return await self.format_list(member_check)
            return await self._format_one(*target)

        if target is None:
            return f"Не указан пользователь.\n\n{USAGE}"
        user_id, name = target

        if action == ACTION_CLEAR:
            await self.repository.delete(user_id)
            logger.info("User aliases cleared", extra={"user_id": user_id})
            return f"Все алиасы {name} удалены."

        aliases = parse_aliases(rest)
        if not aliases:
            return f"Не указаны алиасы.\n\n{USAGE}"

        current = await self.repository.get(user_id)
        current_keys = {a.casefold() for a in current}

        if action == ACTION_ADD:
            too_long = [a for a in aliases if len(a) > MAX_ALIAS_LENGTH]
            if too_long:
                return f"Слишком длинный алиас (больше {MAX_ALIAS_LENGTH} символов): {too_long[0]}"
            added = [a for a in aliases if a.casefold() not in current_keys]
            skipped = [a for a in aliases if a.casefold() in current_keys]
            updated = current + added
            if len(updated) > MAX_ALIASES_PER_USER:
                return f"Слишком много алиасов: максимум {MAX_ALIASES_PER_USER} на пользователя."
            if added:
                await self.repository.set(user_id, updated, self._username_for_storage(name))
                logger.info(
                    "User aliases added",
                    extra={"user_id": user_id, "added": len(added)}
                )
            lines = []
            if added:
                lines.append(f"Добавлено для {name}: {', '.join(added)}")
            if skipped:
                lines.append(f"Уже были: {', '.join(skipped)}")
            lines.append(f"Сейчас: {', '.join(updated) if updated else 'нет'}")
            return "\n".join(lines)

        if action == ACTION_REMOVE:
            remove_keys = {a.casefold() for a in aliases}
            updated = [a for a in current if a.casefold() not in remove_keys]
            removed = [a for a in current if a.casefold() in remove_keys]
            missing = [a for a in aliases if a.casefold() not in current_keys]
            if removed:
                await self.repository.set(user_id, updated, self._username_for_storage(name))
                logger.info(
                    "User aliases removed",
                    extra={"user_id": user_id, "removed": len(removed)}
                )
            lines = []
            if removed:
                lines.append(f"Удалено у {name}: {', '.join(removed)}")
            if missing:
                lines.append(f"Не найдено: {', '.join(missing)}")
            lines.append(f"Сейчас: {', '.join(updated) if updated else 'нет'}")
            return "\n".join(lines)

        raise ValueError(f"Unknown alias action: {action!r}")

    async def format_list(self, member_check: Optional[MemberCheck] = None) -> str:
        """
        Return a plain-text list of saved aliases.

        With ``member_check`` only users for whom it returns True are listed
        (aliases of the current group's members).
        """
        rows = await self.repository.get_all()
        if not rows:
            return "Алиасы пока не заданы.\n\n" + USAGE
        title = "Алиасы"
        if member_check is not None:
            rows = await self._filter_members(rows, member_check)
            if not rows:
                return "У участников этой группы алиасов нет."
            title = "Алиасы участников группы"
        lines = [
            f"{r['username'] or 'без username'} ({r['user_id']}): {', '.join(r['aliases'])}"
            for r in rows
        ]
        return f"{title} ({len(rows)}):\n" + "\n".join(lines)

    @staticmethod
    async def _filter_members(rows: List[dict], member_check: MemberCheck) -> List[dict]:
        """Keep rows of chat members; a failed check keeps the row (do not hide data)."""
        semaphore = asyncio.Semaphore(MEMBER_CHECK_CONCURRENCY)

        async def keep(row: dict) -> bool:
            async with semaphore:
                try:
                    return await member_check(row["user_id"])
                except Exception as e:
                    logger.warning(
                        f"Membership check failed, keeping user in the list: {e}",
                        extra={"user_id": row["user_id"]}
                    )
                    return True

        flags = await asyncio.gather(*(keep(r) for r in rows))
        return [r for r, ok in zip(rows, flags) if ok]

    async def _format_one(self, user_id: int, name: str) -> str:
        aliases = await self.repository.get(user_id)
        if not aliases:
            return f"У {name} алиасов нет."
        return f"Алиасы {name}: {', '.join(aliases)}"

    @staticmethod
    def _username_for_storage(name: str) -> Optional[str]:
        """Keep the name only when it is a real username (not a bare numeric id)."""
        return None if name.isdigit() else name

    async def _resolve_ref(self, ref: str) -> Optional[Tuple[int, str]]:
        """Resolve '@username' or a numeric user id to (user_id, display name)."""
        if ref.isdigit():
            return int(ref), ref
        return await self.repository.find_user(ref)
