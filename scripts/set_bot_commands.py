"""
Script to set bot commands in Telegram.

This helps users discover available commands through the Telegram UI.
"""
import asyncio
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from aiogram import Bot
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
)
from config.settings import Config


async def set_commands():
    """Set bot commands for different scopes."""
    config = Config.from_env()
    bot = Bot(token=config.bot_token)
    
    try:
        # First, delete any admin-specific commands that might override group commands
        from aiogram.types import BotCommandScopeChat
        
        print("🗑️  Clearing admin-specific command scopes...")
        try:
            await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=config.admin_id))
            print("   ✓ Cleared BotCommandScopeChat for admin")
        except Exception as e:
            print(f"   ⚠️  BotCommandScopeChat: {e}")
        
        # Commands for all group chats (available to all users)
        group_commands = [
            BotCommand(command="anal", description="Анализ сообщений"),
            BotCommand(command="ask", description="Задать вопрос боту"),
            BotCommand(command="gender", description="Указать свой пол (f или m)"),
        ]
        
        await bot.set_my_commands(
            commands=group_commands,
            scope=BotCommandScopeAllGroupChats()
        )
        print("✅ Group commands set successfully")
        
        # Commands for all private chats (admin will see these in private chat with bot)
        private_commands = [
            BotCommand(command="analyze", description="Анализ сообщений"),
            BotCommand(command="ask", description="Задать вопрос боту"),
            BotCommand(command="stats", description="Статистика базы данных"),
            BotCommand(command="clear_db", description="Очистить базу данных"),
            BotCommand(command="set_storage", description="Установить период хранения"),
            BotCommand(command="set_analysis", description="Установить период анализа"),
            BotCommand(command="set_model", description="Установить модель OpenAI"),
            BotCommand(command="set_classifier_model", description="Модель классификатора /ask"),
            BotCommand(command="set_vision_model", description="Модель распознавания изображений"),
            BotCommand(command="set_api_key", description="Установить OpenAI API-ключ"),
            BotCommand(command="set_base_url", description="Установить OpenAI Base URL"),
            BotCommand(command="set_max_tokens", description="Лимит токенов для анализа"),
            BotCommand(command="set_inline_max_tokens", description="Лимит токенов для /ask"),
            BotCommand(command="set_vision_max_tokens", description="Лимит токенов для vision"),
            BotCommand(command="set_context_messages", description="Сообщений контекста вокруг цитаты"),
            BotCommand(command="set_providers", description="Провайдеры OpenRouter (order/only)"),
            BotCommand(command="set_temperature", description="Температура для анализа"),
            BotCommand(command="set_inline_temperature", description="Температура для /ask"),
            BotCommand(command="persona", description="Показать персону бота"),
            BotCommand(command="set_persona", description="Задать персону бота"),
            BotCommand(command="reset_persona", description="Сбросить персону на стандартную"),
            BotCommand(command="set_reasoning", description="Reasoning effort для анализа (или default)"),
            BotCommand(command="set_inline_reasoning", description="Reasoning effort для /ask (или default)"),
            BotCommand(command="set_inline_debounce", description="Антиспам /ask, сек"),
            BotCommand(command="set_guest_debounce", description="Антиспам Guest Mode, сек"),
            BotCommand(command="start_collection", description="Запустить сбор сообщений"),
            BotCommand(command="stop_collection", description="Остановить сбор сообщений"),
            BotCommand(command="clear_sticker_cache", description="Очистить кеш описаний стикеров и GIF"),
            BotCommand(command="toggle_vision", description="Вкл/выкл распознавание изображений"),
            BotCommand(command="toggle_guest", description="Вкл/выкл Guest Mode"),
            BotCommand(command="toggle_web_search", description="Вкл/выкл Web Search (OpenRouter)"),
            BotCommand(command="set_web_engine", description="Движок Web Search"),
            BotCommand(command="set_web_max_results", description="Max результатов на поиск"),
            BotCommand(command="set_web_max_total_results", description="Max суммарных результатов"),
            BotCommand(command="set_web_context_size", description="Размер фрагмента Web Search"),
            BotCommand(command="set_gender", description="Задать пол пользователя (f/m)"),
            BotCommand(command="genders", description="Список заданных полов"),
            BotCommand(command="aliases", description="Алиасы (имена/прозвища) пользователей"),
            BotCommand(command="set_alias", description="Добавить алиасы: @username Катя, Кети"),
            BotCommand(command="del_alias", description="Удалить алиасы: @username Кети"),
            BotCommand(command="clear_alias", description="Удалить все алиасы пользователя"),
            BotCommand(command="manage_groups", description="Управление группами"),
        ]
        
        await bot.set_my_commands(
            commands=private_commands,
            scope=BotCommandScopeAllPrivateChats()
        )
        print("✅ Private chat commands set successfully")
        
        # Note: BotCommandScopeAllPrivateChats doesn't override group commands
        # Admin will see group commands (anal) in groups
        # and admin commands in private chat with bot
        
        print("\n📋 Registered commands:")
        print("\nGroup commands (all users including admin):")
        for cmd in group_commands:
            print(f"  /{cmd.command} - {cmd.description}")
        
        print("\nPrivate chat commands (admin):")
        for cmd in private_commands:
            print(f"  /{cmd.command} - {cmd.description}")
        
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(set_commands())
