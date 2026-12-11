"""Bot command menus for each scope (shared by startup and scripts/set_bot_commands.py)."""
import logging
from typing import Iterable, List

from aiogram import Bot
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    BotCommandScopeChatMember,
)


logger = logging.getLogger(__name__)

# Everyone in groups
GROUP_COMMANDS: List[BotCommand] = [
    BotCommand(command="anal", description="Анализ сообщений"),
    BotCommand(command="ask", description="Задать вопрос боту"),
    BotCommand(command="gender", description="Указать свой пол (f или m)"),
]

# Everyone in a private chat with the bot
PRIVATE_COMMANDS: List[BotCommand] = [
    BotCommand(command="ask", description="Задать вопрос боту"),
]

# The admin in the private chat
ADMIN_PRIVATE_COMMANDS: List[BotCommand] = [
    BotCommand(command="admin", description="Панель управления"),
    BotCommand(command="analyze", description="Анализ сообщений"),
    BotCommand(command="stats", description="Статистика базы"),
    BotCommand(command="ask", description="Задать вопрос боту"),
]

# The admin in a group: group commands plus the ephemeral panel
ADMIN_GROUP_COMMANDS: List[BotCommand] = [
    BotCommand(command="admin", description="Панель группы (видна только тебе)", is_ephemeral=True),
    BotCommand(command="analyze", description="Анализ этой группы"),
    *GROUP_COMMANDS,
]


async def set_admin_group_commands(bot: Bot, chat_id: int, admin_id: int) -> bool:
    """Register the admin's command menu in one group. Returns False on failure."""
    try:
        await bot.set_my_commands(
            commands=ADMIN_GROUP_COMMANDS,
            scope=BotCommandScopeChatMember(chat_id=chat_id, user_id=admin_id),
        )
        return True
    except Exception as e:
        # The admin may not be a member of the group
        logger.warning(f"Could not set admin commands in group {chat_id}: {e}")
        return False


async def set_all_commands(bot: Bot, admin_id: int, group_ids: Iterable[int]) -> None:
    """Register command menus for all scopes."""
    await bot.set_my_commands(commands=GROUP_COMMANDS, scope=BotCommandScopeAllGroupChats())
    await bot.set_my_commands(commands=PRIVATE_COMMANDS, scope=BotCommandScopeAllPrivateChats())
    await bot.set_my_commands(
        commands=ADMIN_PRIVATE_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id)
    )
    for chat_id in group_ids:
        await set_admin_group_commands(bot, chat_id, admin_id)
