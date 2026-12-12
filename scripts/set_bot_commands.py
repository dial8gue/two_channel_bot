"""
Script to set bot commands in Telegram.

The bot also registers its commands at startup (and the admin's menus again
when the interface language changes), so this script is only needed to
refresh the menus without a restart.
"""
import asyncio
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from aiogram import Bot

from bot.commands import (
    GROUP_COMMANDS,
    PRIVATE_COMMANDS,
    admin_group_commands,
    admin_menu_variants,
    admin_private_commands,
    set_all_commands,
)
from config.settings import Config
from database.connection import DatabaseConnection
from database.repository import ConfigRepository, GroupRepository
from utils.i18n import UI_LANGUAGE_KEY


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
        # The language saved in the admin panel wins over UI_LANGUAGE from .env
        ui_language = await ConfigRepository(db).get(UI_LANGUAGE_KEY) or config.ui_language
        await set_all_commands(bot, config.admin_id, [g.chat_id for g in groups], ui_language)
        print(f"✅ Commands set (admin group menus: {len(groups)} groups, language: {ui_language})")
        _print("Group commands (everyone)", GROUP_COMMANDS)
        _print("Private commands (everyone)", PRIVATE_COMMANDS)
        for language_code, lang in admin_menu_variants(ui_language):
            variant = language_code or "default"
            _print(f"Admin, private chat [{variant}]", admin_private_commands(lang))
            _print(f"Admin, in groups [{variant}]", admin_group_commands(lang))
    finally:
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(set_commands())
