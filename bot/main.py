"""
Main entry point for the Telegram analytics bot.

This module initializes all components and starts the bot.
"""
import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.enums import ParseMode
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiogram_dialog import DIALOG_EVENT_NAME

from config.settings import Config
from database.connection import DatabaseConnection
from database.repository import (
    MessageRepository,
    ConfigRepository,
    CacheRepository,
    DebounceRepository,
    GroupRepository,
    UserGenderRepository,
    UserAliasRepository,
    GroupSettingsRepository
)
from database.thread_repository import ThreadRepository, ThreadUserRepository
from database.broadcast_repository import BroadcastRepository, PrivateUserRepository
from database.summary_repository import ChatSummaryRepository
from services.chat_summary_service import ChatSummaryService
from services.initiative_service import InitiativeService
from database.initiative_repository import InitiativeRepository
from bot.initiative_sender import create_initiative_reactor, create_initiative_sender
from services.thread_service import ThreadService
from services.broadcast_service import BroadcastService
from services.message_service import MessageService
from services.analysis_service import AnalysisService
from services.admin_service import AdminService
from services.gender_service import GenderService
from services.alias_service import AliasService
from services.people_service import PeopleService
from services.settings_service import SettingsService, SettingsTargets
from openai_client.client import OpenAIClient
from utils.cache_manager import CacheManager
from utils.debounce_manager import DebounceManager
from bot.commands import plugin_menu_keys, set_admin_commands, set_all_commands, use_settings
from database.plugin_repository import PluginDataRepository
from plugins import PLUGINS
from plugins.base import PluginContext, PluginStorage
from utils.i18n import UI_LANGUAGE_KEY, resolve_lang, tr, ui_language_setting
from bot.panel import create_panel_router
from bot.panel.storage import SharedTopicStorage
from bot.routers.migration_router import router as migration_router
from bot.routers.private_chat_router import router as private_chat_router
from bot.routers.message_router import router as message_router
from bot.routers.reaction_router import router as reaction_router
from bot.routers.admin_router import create_admin_router
from bot.routers.group_panel_router import create_group_panel_router
from bot.routers.user_router import create_user_router
from bot.routers.ask_router import create_ask_router
from bot.routers.guest_router import create_guest_router
from bot.routers.thread_router import create_thread_router, ensure_topics_mode
from bot.middlewares.collection_middleware import CollectionMiddleware
from bot.middlewares.group_check_middleware import GroupCheckMiddleware
from bot.middlewares.private_user_middleware import PrivateUserMiddleware
from webapp import start_webapp


# Configure logging
def setup_logging(debug_mode: bool = False) -> None:
    """
    Configure logging for the application.
    
    Args:
        debug_mode: If True, set logging level to DEBUG, otherwise INFO
    """
    log_level = logging.DEBUG if debug_mode else logging.INFO
    
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler(sys.stdout)
        ]
    )
    
    # Set specific log levels for noisy libraries
    logging.getLogger('aiogram').setLevel(logging.INFO)
    logging.getLogger('aiosqlite').setLevel(logging.WARNING)
    logging.getLogger('openai').setLevel(logging.INFO)
    
    logger = logging.getLogger(__name__)
    logger.info(f"Logging configured with level: {logging.getLevelName(log_level)}")


async def main() -> None:
    """
    Main function to initialize and run the bot.
    
    This function:
    1. Loads configuration from environment variables
    2. Initializes database connection and creates tables
    3. Creates all service instances and applies saved settings
    4. Registers routers and middleware
    5. Starts bot polling
    6. Handles graceful shutdown
    """
    logger = logging.getLogger(__name__)
    
    try:
        logger.info("Loading configuration from environment variables...")
        config = Config.from_env()
        setup_logging(config.debug_mode)
        
        logger.info("Configuration loaded successfully")
        logger.info(f"Debug mode: {config.debug_mode}")
        logger.info(f"Admin ID: {config.admin_id}")
        logger.info(f"Database path: {config.db_path}")
        
        logger.info("Initializing database connection...")
        db_connection = DatabaseConnection(config.db_path)
        await db_connection.init_db()
        logger.info("Database initialized successfully")
        
        logger.info("Creating repository instances...")
        message_repository = MessageRepository(db_connection)
        config_repository = ConfigRepository(db_connection)
        cache_repository = CacheRepository(db_connection)
        debounce_repository = DebounceRepository(db_connection)
        group_repository = GroupRepository(db_connection)
        user_gender_repository = UserGenderRepository(db_connection)
        user_alias_repository = UserAliasRepository(db_connection)
        group_settings_repository = GroupSettingsRepository(db_connection)
        
        logger.info("Creating utility instances...")
        cache_manager = CacheManager(cache_repository)
        debounce_manager = DebounceManager(debounce_repository)
        
        logger.info("Initializing OpenAI client...")
        openai_client = OpenAIClient(
            api_key=config.openai_api_key,
            base_url=config.openai_base_url,
            model=config.openai_model,
            classifier_model=config.classifier_model,
            max_tokens=config.max_tokens,
            inline_max_tokens=config.inline_max_tokens,
            timezone=config.timezone,
            vision_model=config.vision_model,
            vision_enabled=config.vision_enabled,
            vision_max_tokens=config.vision_max_tokens,
            web_search_enabled=config.web_search_enabled,
            web_search_engine=config.web_search_engine,
            web_search_max_results=config.web_search_max_results,
            web_search_max_total_results=config.web_search_max_total_results,
            web_search_context_size=config.web_search_context_size,
            reasoning_effort=config.reasoning_effort,
            inline_reasoning_effort=config.inline_reasoning_effort,
            inline_context_messages=config.inline_context_messages,
            temperature=config.temperature,
            inline_temperature=config.inline_temperature,
            providers=config.openrouter_providers,
        )
        openai_client.set_name_opening_every(config.inline_name_opening_every)
        
        logger.info("Creating service instances...")
        message_service = MessageService(
            message_repository=message_repository,
            debounce_repository=debounce_repository,
            storage_period_hours=config.storage_period_hours
        )
        
        analysis_service = AnalysisService(
            message_repository=message_repository,
            openai_client=openai_client,
            cache_manager=cache_manager,
            debounce_manager=debounce_manager,
            debounce_interval_seconds=config.debounce_interval_seconds,
            cache_ttl_minutes=config.cache_ttl_minutes,
            analysis_period_hours=config.analysis_period_hours,
            inline_debounce_seconds=config.inline_debounce_seconds,
            user_gender_repository=user_gender_repository,
            user_alias_repository=user_alias_repository,
            inline_flame_limit=config.inline_flame_limit,
            inline_flame_window_minutes=config.inline_flame_window_minutes
        )

        thread_user_repository = ThreadUserRepository(db_connection)
        thread_service = ThreadService(
            ThreadRepository(db_connection), thread_user_repository, config
        )

        gender_service = GenderService(user_gender_repository)
        alias_service = AliasService(user_alias_repository)
        people_service = PeopleService(message_repository, user_alias_repository, user_gender_repository)
        
        admin_service = AdminService(
            message_repository=message_repository,
            config_repository=config_repository,
            cache_repository=cache_repository,
            group_repository=group_repository,
            timezone=config.timezone
        )

        broadcast_service = BroadcastService(
            PrivateUserRepository(db_connection),
            BroadcastRepository(db_connection),
            admin_service,
            thread_user_repository,
            config,
        )
        await broadcast_service.interrupt_unfinished()
        
        # Runtime settings: values saved from the admin panel override .env
        settings_service = SettingsService(
            config_repository,
            SettingsTargets(
                openai_client=openai_client,
                analysis_service=analysis_service,
                message_service=message_service,
                config=config,
            ),
            group_repository=group_settings_repository,
        )
        await settings_service.load_all()
        # Requests from a group use its own overrides on top of the global values
        analysis_service.group_overrides_provider = settings_service.group_overrides
        # Chat memory: summary of the earlier chat for answers (off by default)
        analysis_service.chat_summary_service = ChatSummaryService(
            ChatSummaryRepository(db_connection), openai_client, config,
            people_loader=analysis_service.prompt_people,
        )

        async def initiative_chats():
            """Groups where the bot works: enabled and not waiting for approval."""
            groups = await admin_service.get_all_groups()
            pending = await admin_service.pending_group_ids()
            return [g.chat_id for g in groups if g.is_enabled and g.chat_id not in pending]

        # Initiative: the bot's own messages in groups (off by default)
        initiative_service = InitiativeService(
            InitiativeRepository(db_connection),
            message_repository,
            openai_client,
            analysis_service,
            config,
            overrides_provider=settings_service.group_overrides,
            active_chats=initiative_chats,
        )
        # A new interval, active hours or trigger plans the next attempt anew
        settings_service.add_scope_listener(initiative_service.on_setting_changed)
        
        logger.info("Initializing bot and dispatcher...")
        bot = Bot(
            token=config.bot_token,
            default=DefaultBotProperties(
                parse_mode=ParseMode.MARKDOWN,
                # Never expand inline link previews — the bot's replies are
                # meant to be read inline, and previews (especially for the
                # first citation in web-search answers) push the real text
                # under a large preview card.
                link_preview_is_disabled=True,
            )
        )
        # Bot id comes from the token: the bot's saved answers are labelled in prompts
        openai_client.bot_user_id = bot.id
        people_service.excluded_user_ids.add(bot.id)
        initiative_service.sender = create_initiative_sender(
            bot, config, settings_service, admin_service
        )
        initiative_service.reactor = create_initiative_reactor(
            bot, config, settings_service, admin_service
        )
        
        # The admin panel is one per private chat, not one per topic
        dp = Dispatcher(storage=SharedTopicStorage(MemoryStorage()))
        
        logger.info("Registering middleware...")
        collection_middleware = CollectionMiddleware(config)
        message_router.message.middleware(collection_middleware)
        
        # Group check middleware on dispatcher level (applies to ALL routers)
        group_check_middleware = GroupCheckMiddleware()
        dp.message.middleware(group_check_middleware)
        # Everyone who writes in a private chat becomes a broadcast recipient
        dp.message.outer_middleware(PrivateUserMiddleware())
        
        logger.info("Registering routers...")
        # Migration router goes first: its service messages would otherwise
        # be swallowed by message_router (and its collection middleware)
        dp.include_router(migration_router)
        # Private chat block/unblock: before message_router's join/leave handlers
        dp.include_router(private_chat_router)
        dp.include_router(message_router)
        dp.include_router(reaction_router)
        dp.include_router(create_admin_router(config))
        dp.include_router(create_group_panel_router(config))
        dp.include_router(create_user_router(config))
        # Admin panel must go before the ask router, which catches all private text
        dp.include_router(create_panel_router(config))
        # Plugin commands go before threads and ask, which take the remaining text
        plugin_contexts = []
        plugin_repository = PluginDataRepository(db_connection)
        for plugin in PLUGINS:
            context = PluginContext(config=config, storage=PluginStorage(plugin_repository, plugin.id))
            try:
                dp.include_router(plugin.create_router(context))
            except Exception as e:
                logger.error(f"Plugin '{plugin.id}' failed to start: {e}", exc_info=True)
                continue
            plugin_contexts.append(context)
            logger.info(f"Plugin '{plugin.id}' loaded")
        # Thread dialogs in private chats; the admin's one-shot answers stay in ask_router
        dp.include_router(create_thread_router(config))
        # Ask router should be last - it catches all text messages
        dp.include_router(create_ask_router(config))
        
        # Guest Mode router (Bot API 10.0 / aiogram 3.28+)
        # Only receives updates when 'Guest Mode' is enabled in @BotFather.
        # Uses its own observer (guest_message), so ordering w.r.t. other
        # routers doesn't matter for message routing.
        dp.include_router(create_guest_router(config))
        
        # Inject dependencies into handlers
        dp['message_service'] = message_service
        dp['analysis_service'] = analysis_service
        dp['admin_service'] = admin_service
        dp['settings_service'] = settings_service
        dp['gender_service'] = gender_service
        dp['alias_service'] = alias_service
        dp['people_service'] = people_service
        dp['thread_service'] = thread_service
        dp['broadcast_service'] = broadcast_service
        dp['initiative_service'] = initiative_service
        dp['openai_client'] = openai_client
        dp['debounce_manager'] = debounce_manager
        dp['config'] = config
        # Guest Mode queries are offered to plugins before the model answers them
        dp['plugin_guest_handlers'] = [
            handler for context in plugin_contexts for handler in context.guest_handlers
        ]
        
        # Command menus (best effort: the bot works without them)
        use_settings(settings_service.get)
        try:
            groups = await admin_service.get_all_groups()
            await set_all_commands(
                bot, config.admin_id, [g.chat_id for g in groups],
                ui_language_setting(settings_service),
            )
            logger.info("Bot commands registered")
        except Exception as e:
            logger.warning(f"Failed to register bot commands: {e}")
        
        async def set_menu_button() -> None:
            """Mini App button next to the input field, only in the admin's chat."""
            # The bot cannot know the admin's app language here: auto means Russian
            lang = resolve_lang(ui_language_setting(settings_service))
            await bot.set_chat_menu_button(
                chat_id=config.admin_id,
                menu_button=MenuButtonWebApp(
                    text=tr("Админка", lang), web_app=WebAppInfo(url=config.webapp_url),
                ),
            )
        
        if config.threads_enabled:
            await ensure_topics_mode(bot)
        
        async def on_setting_changed(key: str) -> None:
            """A new interface language also changes the admin's menus."""
            if key == "threads_enabled" and settings_service.get(key):
                await ensure_topics_mode(bot)
                return
            if key in plugin_menu_keys():
                # A plugin was switched on or off: its commands join or leave the menus
                groups = await admin_service.get_all_groups()
                await set_all_commands(
                    bot, config.admin_id, [g.chat_id for g in groups],
                    ui_language_setting(settings_service),
                )
                logger.info("Command menus updated for plugins", extra={"key": key})
                return
            if key != UI_LANGUAGE_KEY:
                return
            groups = await admin_service.get_all_groups()
            await set_admin_commands(
                bot, config.admin_id, [g.chat_id for g in groups],
                ui_language_setting(settings_service),
            )
            if config.webapp_url:
                await set_menu_button()
            logger.info("Admin menus updated for the new interface language")
        
        settings_service.add_listener(on_setting_changed)
        
        # Admin Mini App (served behind an HTTPS reverse proxy)
        webapp_runner = None
        if config.webapp_url:
            webapp_runner = await start_webapp(
                {
                    "bot": bot,
                    "bot_token": config.bot_token,
                    "config": config,
                    "settings_service": settings_service,
                    "admin_service": admin_service,
                    "message_service": message_service,
                    "analysis_service": analysis_service,
                    "people_service": people_service,
                    "thread_service": thread_service,
                    "broadcast_service": broadcast_service,
                    "initiative_service": initiative_service,
                },
                host=config.webapp_host,
                port=config.webapp_port,
            )
            try:
                await set_menu_button()
            except Exception as e:
                logger.warning(f"Failed to set the Mini App menu button: {e}")
        
        logger.info("Bot initialization complete")
        logger.info("=" * 50)
        logger.info("Starting bot polling...")
        logger.info("=" * 50)
        
        initiative_task = asyncio.create_task(initiative_service.run_forever())
        try:
            await dp.start_polling(
                bot,
                # aiogram-dialog's internal event is not a Telegram update type
                allowed_updates=dp.resolve_used_update_types(skip_events={DIALOG_EVENT_NAME})
            )
        finally:
            logger.info("Shutting down bot...")
            initiative_task.cancel()
            await initiative_service.stop()
            if webapp_runner is not None:
                await webapp_runner.cleanup()
            for context in plugin_contexts:
                for callback in context.shutdown_callbacks:
                    try:
                        await callback()
                    except Exception as e:
                        logger.warning(f"Plugin shutdown callback failed: {e}")
            await bot.session.close()
            await db_connection.close()
            logger.info("Bot shutdown complete")
            
    except ValueError as e:
        logger.error(f"Configuration error: {e}")
        sys.exit(1)
        
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    """Entry point when running the module directly."""
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBot stopped by user")
    except Exception as e:
        print(f"Fatal error: {e}")
        sys.exit(1)
