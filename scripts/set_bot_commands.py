"""
Script to set bot commands in Telegram.

The bot also registers its commands at startup, so this script is only needed
to refresh the menus without a restart.
"""
import asyncio
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from aiogram import Bot

from bot.commands import (
    ADMIN_GROUP_COMMANDS,
    ADMIN_PRIVATE_COMMANDS,
    GROUP_COMMANDS,
    PRIVATE_COMMANDS,
    set_all_commands,
)
from config.settings import Config
from database.connection import DatabaseConnection
from database.repository import GroupRepository


def _print(title: str, commands) -> None:
    print(f"\n{title}:")
    for cmd in commands:
        suffix = " (ephemeral)" if getattr(cmd, "is_ephemeral", False) else ""
        print(f"  /{cmd.command} - {cmd.description}{suffix}")


async def set_commands():
    """Set bot commands for all scopes."""
    config = Config.from_env()
    bot = Bot(token=config.bot_token)
    db = DatabaseConnection(config.db_path)
    try:
        await db.init_db()
        groups = await GroupRepository(db).get_all()
        await set_all_commands(bot, config.admin_id, [g.chat_id for g in groups])
        print(f"✅ Commands set (admin group menus: {len(groups)} groups)")
        _print("Group commands (everyone)", GROUP_COMMANDS)
        _print("Private commands (everyone)", PRIVATE_COMMANDS)
        _print("Admin, private chat", ADMIN_PRIVATE_COMMANDS)
        _print("Admin, in groups", ADMIN_GROUP_COMMANDS)
    finally:
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(set_commands())
