"""
Main entry point for the Telegram analytics bot.

This module initializes all components and starts the bot.
"""
import asyncio
import logging
import sys
from signal import SIGINT, SIGTERM

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from config.settings import Config
from database.connection import DatabaseConnection
from database.repository import (
    MessageRepository,
    ConfigRepository,
    CacheRepository,
    DebounceRepository,
    GroupRepository,
    UserGenderRepository,
    UserAliasRepository
)
from services.message_service import MessageService
from services.analysis_service import AnalysisService
from services.admin_service import AdminService
from services.gender_service import GenderService
from services.alias_service import AliasService
from openai_client.client import OpenAIClient
from utils.cache_manager import CacheManager
from utils.debounce_manager import DebounceManager
from bot.routers.migration_router import router as migration_router
from bot.routers.message_router import router as message_router
from bot.routers.reaction_router import router as reaction_router
from bot.routers.admin_router import create_admin_router
from bot.routers.user_router import create_user_router
from bot.routers.ask_router import create_ask_router
from bot.routers.guest_router import create_guest_router
from bot.middlewares.collection_middleware import CollectionMiddleware
from bot.middlewares.group_check_middleware import GroupCheckMiddleware


# Configure logging
def setup_logging(debug_mode: bool = False) -> None:
    """
    Configure logging for the application.
    
    Args:
        debug_mode: If True, set logging level to DEBUG, otherwise INFO
    """
    log_level = logging.DEBUG if debug_mode else logging.INFO
    
    # Configure root logger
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
    3. Creates all service instances
    4. Registers routers and middleware
    5. Starts bot polling
    6. Handles graceful shutdown
    """
    logger = logging.getLogger(__name__)
    
    try:
        # Load configuration from environment
        logger.info("Loading configuration from environment variables...")
        config = Config.from_env()
        
        # Setup logging based on debug mode
        setup_logging(config.debug_mode)
        
        logger.info("Configuration loaded successfully")
        logger.info(f"Debug mode: {config.debug_mode}")
        logger.info(f"Admin ID: {config.admin_id}")
        logger.info(f"Database path: {config.db_path}")
        
        # Initialize database connection
        logger.info("Initializing database connection...")
        db_connection = DatabaseConnection(config.db_path)
        await db_connection.init_db()
        logger.info("Database initialized successfully")
        
        # Create repository instances
        logger.info("Creating repository instances...")
        message_repository = MessageRepository(db_connection)
        config_repository = ConfigRepository(db_connection)
        cache_repository = CacheRepository(db_connection)
        debounce_repository = DebounceRepository(db_connection)
        group_repository = GroupRepository(db_connection)
        user_gender_repository = UserGenderRepository(db_connection)
        user_alias_repository = UserAliasRepository(db_connection)
        
        # Create utility instances
        logger.info("Creating utility instances...")
        cache_manager = CacheManager(cache_repository)
        debounce_manager = DebounceManager(debounce_repository)
        
        # Create OpenAI client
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
            providers=config.openrouter_providers,
        )
        
        # Check if there's a saved model in database and apply it
        saved_model = await config_repository.get("openai_model")
        if saved_model:
            openai_client.set_model(saved_model)
            logger.info(f"Loaded saved OpenAI model from database: {saved_model}")
        
        # Check if there's a saved API key in database and apply it
        saved_api_key = await config_repository.get("openai_api_key")
        if saved_api_key:
            openai_client.set_api_key(saved_api_key)
            logger.info(
                f"Loaded saved OpenAI API key from database: "
                f"{openai_client.get_api_key_masked()}"
            )
        
        # Check if there's a saved base URL in database and apply it
        saved_base_url = await config_repository.get("openai_base_url")
        if saved_base_url is not None:
            # Empty string means "reset to default"
            openai_client.set_base_url(saved_base_url if saved_base_url else None)
            logger.info(
                f"Loaded saved OpenAI base URL from database: "
                f"{openai_client.get_base_url()}"
            )
        
        # Load numeric token limits and inline debounce from database
        for cfg_key, setter, label in [
            ("max_tokens", openai_client.set_max_tokens, "max_tokens"),
            ("inline_max_tokens", openai_client.set_inline_max_tokens, "inline_max_tokens"),
            ("vision_max_tokens", openai_client.set_vision_max_tokens, "vision_max_tokens"),
            ("inline_context_messages", openai_client.set_inline_context_messages, "inline_context_messages"),
        ]:
            saved = await config_repository.get(cfg_key)
            if saved:
                try:
                    setter(int(saved))
                    logger.info(f"Loaded saved {label} from database: {saved}")
                except (ValueError, TypeError) as e:
                    logger.warning(f"Invalid saved {label}='{saved}' in database: {e}")
        
        # Saved temperatures (float, 0.0 - 2.0)
        for cfg_key, setter, label in [
            ("temperature", openai_client.set_temperature, "temperature"),
            ("inline_temperature", openai_client.set_inline_temperature, "inline_temperature"),
        ]:
            saved = await config_repository.get(cfg_key)
            if saved:
                try:
                    setter(float(saved))
                    logger.info(f"Loaded saved {label} from database: {saved}")
                except (ValueError, TypeError) as e:
                    logger.warning(f"Invalid saved {label}='{saved}' in database: {e}")
        
        # Saved OpenRouter providers (empty string means "no restriction")
        saved_providers = await config_repository.get("openrouter_providers")
        if saved_providers is not None:
            openai_client.set_providers(saved_providers)
            logger.info(
                f"Loaded saved OpenRouter providers from database: "
                f"{openai_client.get_providers() or 'none'}"
            )

        # Saved persona (custom role and style for system prompts)
        saved_persona = await config_repository.get("persona")
        if saved_persona:
            try:
                openai_client.set_persona(saved_persona)
                logger.info("Loaded saved persona from database")
            except ValueError as e:
                logger.warning(f"Invalid saved persona in database: {e}")
        
        # Saved reasoning effort (value "default" means "do not send the parameter")
        saved_reasoning = await config_repository.get("reasoning_effort")
        if saved_reasoning is not None:
            try:
                openai_client.set_reasoning_effort(saved_reasoning)
                logger.info(
                    f"Loaded saved reasoning_effort from database: "
                    f"{openai_client.get_reasoning_effort() or 'default'}"
                )
            except ValueError as e:
                logger.warning(f"Invalid saved reasoning_effort='{saved_reasoning}': {e}")
        
        # Saved reasoning effort for /ask answers (same "default" convention)
        saved_inline_reasoning = await config_repository.get("inline_reasoning_effort")
        if saved_inline_reasoning is not None:
            try:
                openai_client.set_inline_reasoning_effort(saved_inline_reasoning)
                logger.info(
                    f"Loaded saved inline_reasoning_effort from database: "
                    f"{openai_client.get_inline_reasoning_effort() or 'default'}"
                )
            except ValueError as e:
                logger.warning(
                    f"Invalid saved inline_reasoning_effort='{saved_inline_reasoning}': {e}"
                )
        # Check if there's a saved classifier model in database and apply it
        saved_classifier = await config_repository.get("classifier_model")
        if saved_classifier:
            openai_client.set_classifier_model(saved_classifier)
            logger.info(f"Loaded saved classifier model from database: {saved_classifier}")
        
        # Check if there's a saved vision model in database and apply it
        saved_vision_model = await config_repository.get("vision_model")
        if saved_vision_model:
            openai_client.set_vision_model(saved_vision_model)
            logger.info(f"Loaded saved vision model from database: {saved_vision_model}")
        
        # Check if there's a saved vision setting in database and apply it
        saved_vision = await config_repository.get("vision_enabled")
        if saved_vision is not None:
            openai_client.vision_enabled = saved_vision.lower() == "true"
            logger.info(f"Loaded saved vision setting from database: {openai_client.vision_enabled}")
        
        # Web Search overrides from database (feature is OpenRouter-specific)
        saved_web_enabled = await config_repository.get("web_search_enabled")
        if saved_web_enabled is not None:
            openai_client.set_web_search_enabled(saved_web_enabled.lower() == "true")
            logger.info(
                f"Loaded saved web_search_enabled from database: "
                f"{openai_client.get_web_search_enabled()}"
            )
        
        saved_web_engine = await config_repository.get("web_search_engine")
        if saved_web_engine:
            try:
                openai_client.set_web_search_engine(saved_web_engine)
                logger.info(f"Loaded saved web_search_engine from database: {saved_web_engine}")
            except ValueError as e:
                logger.warning(f"Invalid saved web_search_engine='{saved_web_engine}': {e}")
        
        saved_web_ctx = await config_repository.get("web_search_context_size")
        if saved_web_ctx:
            try:
                openai_client.set_web_search_context_size(saved_web_ctx)
                logger.info(f"Loaded saved web_search_context_size from database: {saved_web_ctx}")
            except ValueError as e:
                logger.warning(f"Invalid saved web_search_context_size='{saved_web_ctx}': {e}")
        
        for cfg_key, setter, label in [
            ("web_search_max_results", openai_client.set_web_search_max_results, "web_search_max_results"),
            ("web_search_max_total_results", openai_client.set_web_search_max_total_results, "web_search_max_total_results"),
        ]:
            saved = await config_repository.get(cfg_key)
            if saved:
                try:
                    setter(int(saved))
                    logger.info(f"Loaded saved {label} from database: {saved}")
                except (ValueError, TypeError) as e:
                    logger.warning(f"Invalid saved {label}='{saved}' in database: {e}")
        
        # Create service instances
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
            user_alias_repository=user_alias_repository
        )

        gender_service = GenderService(user_gender_repository)
        alias_service = AliasService(user_alias_repository)
        
        # Load saved inline_debounce_seconds override from database
        saved_inline_debounce = await config_repository.get("inline_debounce_seconds")
        if saved_inline_debounce:
            try:
                value = int(saved_inline_debounce)
                if value > 0:
                    analysis_service.inline_debounce_seconds = value
                    logger.info(f"Loaded saved inline_debounce_seconds: {value}")
                else:
                    logger.warning(
                        f"Ignoring non-positive saved inline_debounce_seconds: {saved_inline_debounce}"
                    )
            except (ValueError, TypeError) as e:
                logger.warning(
                    f"Invalid saved inline_debounce_seconds='{saved_inline_debounce}': {e}"
                )
        
        admin_service = AdminService(
            message_repository=message_repository,
            config_repository=config_repository,
            cache_repository=cache_repository,
            group_repository=group_repository,
            timezone=config.timezone
        )
        
        # Initialize bot and dispatcher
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
        
        dp = Dispatcher()
        
        # Register middleware
        logger.info("Registering middleware...")
        collection_middleware = CollectionMiddleware(config)
        message_router.message.middleware(collection_middleware)
        
        # Register group check middleware on dispatcher level (applies to ALL routers)
        group_check_middleware = GroupCheckMiddleware()
        dp.message.middleware(group_check_middleware)
        
        # Register routers
        logger.info("Registering routers...")
        # Migration router goes first: its service messages would otherwise
        # be swallowed by message_router (and its collection middleware)
        dp.include_router(migration_router)
        dp.include_router(message_router)
        dp.include_router(reaction_router)
        
        # Create and register admin router
        admin_router = create_admin_router(config)
        dp.include_router(admin_router)
        
        # Create and register user router
        user_router = create_user_router(config)
        dp.include_router(user_router)
        
        # Ask router should be last - it catches all text messages
        ask_router = create_ask_router(config)
        dp.include_router(ask_router)
        
        # Guest Mode router (Bot API 10.0 / aiogram 3.28+)
        # Only receives updates when 'Guest Mode' is enabled in @BotFather.
        # Uses its own observer (guest_message), so ordering w.r.t. other
        # routers doesn't matter for message routing.
        guest_router = create_guest_router(config)
        dp.include_router(guest_router)
        
        # Inject dependencies into handlers
        dp['message_service'] = message_service
        dp['analysis_service'] = analysis_service
        dp['admin_service'] = admin_service
        dp['gender_service'] = gender_service
        dp['alias_service'] = alias_service
        dp['openai_client'] = openai_client
        dp['debounce_manager'] = debounce_manager
        dp['config'] = config
        
        logger.info("Bot initialization complete")
        logger.info("=" * 50)
        logger.info("Starting bot polling...")
        logger.info("=" * 50)
        
        # Start polling
        try:
            await dp.start_polling(
                bot,
                allowed_updates=dp.resolve_used_update_types()
            )
        finally:
            # Graceful shutdown
            logger.info("Shutting down bot...")
            await bot.session.close()
            await db_connection.close()
            logger.info("Bot shutdown complete")
            
    except ValueError as e:
        # Configuration error
        logger.error(f"Configuration error: {e}")
        sys.exit(1)
        
    except Exception as e:
        # Unexpected error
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
