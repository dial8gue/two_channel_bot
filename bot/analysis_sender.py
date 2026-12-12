"""Run a chat analysis and deliver the result to a Telegram chat."""
import asyncio
import logging
from typing import Optional, Set

from aiogram import Bot

from config.settings import Config
from services.analysis_service import AnalysisService
from utils.telegram_sender import send_analysis_with_fallback, typing_loop


logger = logging.getLogger(__name__)

# Strong references to fire-and-forget analysis tasks started from the panels
_background_tasks: Set[asyncio.Task] = set()


def _default_period(
    analysis_service: AnalysisService, config: Config, chat_id: Optional[int]
) -> int:
    """Analysis period of the group if it has its own, otherwise the global one."""
    if chat_id and isinstance(analysis_service, AnalysisService):
        return analysis_service.default_period_hours(chat_id)
    return config.analysis_period_hours


async def perform_analysis_and_send(
    bot: Bot,
    target_chat_id: int,
    analysis_service: AnalysisService,
    config: Config,
    hours: Optional[int],
    chat_id_to_analyze: Optional[int],
    admin_id: int,
    typing_chat_id: int,
    bypass_cache: bool = False
) -> None:
    """
    Perform analysis and send results with fallback formatting.
    
    Args:
        bot: Bot instance
        target_chat_id: Where to send the result
        analysis_service: Service for analysis
        config: Bot configuration
        hours: Hours to analyze (None = configured default)
        chat_id_to_analyze: Chat ID to analyze (None for all chats)
        admin_id: Admin user ID (bypasses debounce)
        typing_chat_id: Chat ID to show typing indicator in
        bypass_cache: If True, skip cache
    """
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(typing_loop(typing_chat_id, bot, stop_typing))
    
    try:
        operation_chat_id = chat_id_to_analyze if chat_id_to_analyze is not None else 0
        period_hours = hours or _default_period(analysis_service, config, chat_id_to_analyze)
        
        analysis_result, from_cache = await analysis_service.analyze_messages_with_debounce(
            hours=period_hours,
            chat_id=operation_chat_id,
            user_id=admin_id,
            operation_type="admin_analyze",
            bypass_debounce=True,
            bypass_cache=bypass_cache
        )
        
        stop_typing.set()
        typing_task.cancel()
        
        await send_analysis_with_fallback(
            send_func=lambda text, pm: bot.send_message(chat_id=target_chat_id, text=text, parse_mode=pm),
            analysis_result=analysis_result,
            period_hours=period_hours,
            from_cache=from_cache,
            config=config
        )
        
        logger.info(
            "Analysis completed and sent",
            extra={
                "admin_id": admin_id,
                "period_hours": period_hours,
                "from_cache": from_cache,
                "target_chat_id": target_chat_id,
                "chat_id_analyzed": chat_id_to_analyze
            }
        )
    except Exception:
        stop_typing.set()
        typing_task.cancel()
        raise


async def _analysis_job(
    bot: Bot,
    target_chat_id: int,
    error_chat_id: int,
    **kwargs,
) -> None:
    try:
        await perform_analysis_and_send(bot=bot, target_chat_id=target_chat_id, **kwargs)
    except ValueError as e:
        await bot.send_message(error_chat_id, f"⚠️ {e}", parse_mode=None)
    except Exception as e:
        logger.error(f"Background analysis failed: {e}", exc_info=True)
        try:
            await bot.send_message(
                error_chat_id,
                "❌ Ошибка при анализе сообщений. Проверь логи для деталей.",
                parse_mode=None,
            )
        except Exception:
            logger.error("Failed to report analysis error", exc_info=True)


def start_analysis_in_background(
    bot: Bot,
    target_chat_id: int,
    analysis_service: AnalysisService,
    config: Config,
    hours: Optional[int],
    chat_id_to_analyze: Optional[int],
    admin_id: int,
    bypass_cache: bool = False,
) -> asyncio.Task:
    """
    Start an analysis without blocking the caller (panel buttons answer at once).

    Errors are reported to the admin's private chat.
    """
    task = asyncio.create_task(_analysis_job(
        bot=bot,
        target_chat_id=target_chat_id,
        error_chat_id=admin_id,
        analysis_service=analysis_service,
        config=config,
        hours=hours,
        chat_id_to_analyze=chat_id_to_analyze,
        admin_id=admin_id,
        typing_chat_id=target_chat_id,
        bypass_cache=bypass_cache,
    ))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task
