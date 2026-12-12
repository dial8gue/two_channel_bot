"""
Bot command menus for each scope (shared by startup and scripts/set_bot_commands.py).

Menus of everyone stay Russian: the bot answers users in Russian anyway.
The admin's menus follow the interface language (``ui_language`` setting):
for ``auto`` Telegram picks the variant by the admin's app language
(``language_code="ru"`` for Russian, the default variant in English).
"""
import logging
from typing import Iterable, List, Optional, Tuple

from aiogram import Bot
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    BotCommandScopeChatMember,
)

from utils.i18n import LANG_EN, LANG_RU, UI_LANGUAGES, tr


logger = logging.getLogger(__name__)

# Everyone in groups
GROUP_COMMANDS: List[BotCommand] = [
    BotCommand(command="anal", description="Анализ сообщений"),
    BotCommand(command="ask", description="Задать вопрос боту"),
    BotCommand(command="gender", description="Указать свой пол (f или m)"),
]

# Everyone in a private chat with the bot
PRIVATE_COMMANDS: List[BotCommand] = [
    BotCommand(command="clear", description="Забыть историю темы"),
    BotCommand(command="delete", description="Удалить тему"),
]


def admin_private_commands(lang: str = LANG_RU) -> List[BotCommand]:
    """The admin's menu in the private chat."""
    return [
        BotCommand(command="admin", description=tr("Панель управления", lang)),
        BotCommand(command="analyze", description=tr("Анализ сообщений", lang)),
        BotCommand(command="stats", description=tr("Статистика базы", lang)),
        BotCommand(command="ask", description=tr("Задать вопрос боту", lang)),
        BotCommand(command="clear", description=tr("Забыть историю темы", lang)),
        BotCommand(command="delete", description=tr("Удалить тему", lang)),
    ]


def admin_group_commands(lang: str = LANG_RU) -> List[BotCommand]:
    """The admin's menu in a group: group commands plus the ephemeral panel."""
    return [
        BotCommand(
            command="admin", description=tr("Панель группы (видна только тебе)", lang),
            is_ephemeral=True,
        ),
        BotCommand(command="analyze", description=tr("Анализ этой группы", lang)),
        *(
            BotCommand(command=cmd.command, description=tr(cmd.description, lang))
            for cmd in GROUP_COMMANDS
        ),
    ]


# Russian menus, kept for scripts and tests
ADMIN_PRIVATE_COMMANDS: List[BotCommand] = admin_private_commands(LANG_RU)
ADMIN_GROUP_COMMANDS: List[BotCommand] = admin_group_commands(LANG_RU)


def admin_menu_variants(ui_language: Optional[str]) -> List[Tuple[Optional[str], str]]:
    """
    (language_code for set_my_commands, menu language) pairs for the admin.

    Both variants are always written, so switching the setting overwrites the
    menu registered before.
    """
    if ui_language in UI_LANGUAGES:
        return [(None, ui_language), (LANG_RU, ui_language)]
    return [(None, LANG_EN), (LANG_RU, LANG_RU)]


async def set_admin_group_commands(
    bot: Bot, chat_id: int, admin_id: int, ui_language: Optional[str] = None,
) -> bool:
    """Register the admin's command menu in one group. Returns False on failure."""
    try:
        for language_code, lang in admin_menu_variants(ui_language):
            await bot.set_my_commands(
                commands=admin_group_commands(lang),
                scope=BotCommandScopeChatMember(chat_id=chat_id, user_id=admin_id),
                language_code=language_code,
            )
        return True
    except Exception as e:
        # The admin may not be a member of the group
        logger.warning(f"Could not set admin commands in group {chat_id}: {e}")
        return False


async def set_admin_commands(
    bot: Bot, admin_id: int, group_ids: Iterable[int], ui_language: Optional[str] = None,
) -> None:
    """Register the admin's menus (private chat and every group)."""
    for language_code, lang in admin_menu_variants(ui_language):
        await bot.set_my_commands(
            commands=admin_private_commands(lang),
            scope=BotCommandScopeChat(chat_id=admin_id),
            language_code=language_code,
        )
    for chat_id in group_ids:
        await set_admin_group_commands(bot, chat_id, admin_id, ui_language)


async def set_all_commands(
    bot: Bot, admin_id: int, group_ids: Iterable[int], ui_language: Optional[str] = None,
) -> None:
    """Register command menus for all scopes."""
    await bot.set_my_commands(commands=GROUP_COMMANDS, scope=BotCommandScopeAllGroupChats())
    await bot.set_my_commands(commands=PRIVATE_COMMANDS, scope=BotCommandScopeAllPrivateChats())
    await set_admin_commands(bot, admin_id, group_ids, ui_language)
