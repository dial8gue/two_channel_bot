"""Group actions shared by the chat panel and the Mini App."""
import asyncio
import logging

from aiogram import Bot

from services.admin_service import AdminService


logger = logging.getLogger(__name__)

GOODBYE_TEXT = "Я ливаю отсюда! Вопросы к моему разработчику."


async def leave_group(bot: Bot, admin_service: AdminService, chat_id: int) -> None:
    """
    Say goodbye, leave the group and remove it with its messages from the DB.

    Raises:
        Exception: if leaving the chat failed (the group stays in the DB).
    """
    try:
        await bot.send_message(chat_id, GOODBYE_TEXT)
        # Give the message time to be delivered before leaving
        await asyncio.sleep(1)
    except Exception as e:
        logger.warning(f"Failed to send goodbye message to group {chat_id}: {e}")
    await bot.leave_chat(chat_id)
    await admin_service.remove_group(chat_id)
    logger.info(f"Bot left group {chat_id}")
