"""Helpers for checking which users are members of a Telegram group.

The Bot API has no "list members" method, so lists of users (aliases, genders)
shown in a group are filtered by checking every listed user with getChatMember.
"""
import asyncio
import logging
from typing import Awaitable, Callable, List, Optional

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

logger = logging.getLogger(__name__)

# Async predicate "is this user a member of the current chat?"
MemberCheck = Callable[[int], Awaitable[bool]]

# Parallel getChatMember requests when filtering a list
MEMBER_CHECK_CONCURRENCY = 10


def make_member_check(bot: Bot, chat_id: int) -> MemberCheck:
    """Build a predicate that tells whether a user is currently in the chat."""

    async def member_check(user_id: int) -> bool:
        try:
            member = await bot.get_chat_member(chat_id, user_id)
        except TelegramBadRequest as e:
            # "user not found" / "participant_id_invalid": never was in the chat
            logger.debug(f"get_chat_member({user_id}) failed: {e}")
            return False
        if member.status == "restricted":
            # Restricted users may have already left the chat
            return bool(getattr(member, "is_member", True))
        return member.status not in ("left", "kicked")

    return member_check


async def filter_members(
    rows: List[dict],
    member_check: Optional[MemberCheck],
    key: str = "user_id"
) -> List[dict]:
    """
    Keep rows whose user is a member of the chat.

    Without ``member_check`` all rows are returned. A failed check (network
    error, Telegram outage) keeps the row so data is not hidden by mistake.
    """
    if member_check is None:
        return rows
    semaphore = asyncio.Semaphore(MEMBER_CHECK_CONCURRENCY)

    async def keep(row: dict) -> bool:
        async with semaphore:
            try:
                return await member_check(row[key])
            except Exception as e:
                logger.warning(
                    f"Membership check failed, keeping user in the list: {e}",
                    extra={"user_id": row[key]}
                )
                return True

    flags = await asyncio.gather(*(keep(r) for r in rows))
    return [r for r, ok in zip(rows, flags) if ok]
