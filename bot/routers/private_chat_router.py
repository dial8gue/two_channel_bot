"""
The user blocked or unblocked the bot in a private chat.

Included before message_router: its group join/leave handlers would
otherwise take these updates too.
"""
import logging

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.types import ChatMemberUpdated


logger = logging.getLogger(__name__)

router = Router(name="private_chat_router")


@router.my_chat_member(F.chat.type == ChatType.PRIVATE)
async def on_private_membership(event: ChatMemberUpdated, **kwargs):
    service = kwargs.get("broadcast_service")
    user = event.from_user
    if service is None or user is None:
        return
    status = event.new_chat_member.status
    try:
        if status == ChatMemberStatus.KICKED:
            await service.set_user_active(user.id, False)
        elif status == ChatMemberStatus.MEMBER:
            name = " ".join(p for p in (user.first_name, user.last_name) if p) or None
            await service.set_user_active(user.id, True)
            await service.record_user(user.id, name, user.username)
    except Exception as e:
        logger.warning(f"Failed to update private user {user.id}: {e}")
