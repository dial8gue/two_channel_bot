"""Commands that open the admin panel and wiring of the panel dialog."""
import logging

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart, ExceptionTypeFilter, Filter
from aiogram.types import ErrorEvent, Message
from aiogram_dialog import DialogManager, ShowMode, StartMode, setup_dialogs
from aiogram_dialog.api.exceptions import OutdatedIntent, UnknownIntent
from aiogram_dialog.api.internal import CONTEXT_KEY

from bot.filters.admin_filter import IsAdminFilter
from bot.panel.states import INPUT_STATES, Panel
from bot.panel.windows import create_panel_dialog
from config.settings import Config


logger = logging.getLogger(__name__)


class PanelInputFilter(Filter):
    """
    Let the dialog take a text message only when a window waits for input.

    Without it an open panel would swallow every private message, including
    questions to the bot, and commands would never reach their handlers.
    """

    async def __call__(self, message: Message, **kwargs) -> bool:
        context = kwargs.get(CONTEXT_KEY)
        if context is None or context.state.state not in INPUT_STATES:
            return False
        return not (message.text or "").startswith("/")


def create_panel_router(config: Config, message_manager=None) -> Router:
    """
    Router with /admin, /stats, /start (deep link) and the panel dialog.

    Must be included before the ask router, which catches all private text.

    Args:
        config: Bot configuration
        message_manager: aiogram-dialog message manager (tests pass a mock)
    """
    router = Router(name="panel_router")
    admin_filter = IsAdminFilter(config)
    private = F.chat.type == ChatType.PRIVATE

    async def _open(dialog_manager: DialogManager, state) -> None:
        await dialog_manager.start(state, mode=StartMode.RESET_STACK, show_mode=ShowMode.SEND)

    @router.message(Command("admin"), private, admin_filter)
    async def cmd_admin(message: Message, dialog_manager: DialogManager):
        """Open the admin panel."""
        await _open(dialog_manager, Panel.main)

    @router.message(CommandStart(), private, admin_filter)
    async def cmd_start(message: Message, dialog_manager: DialogManager):
        """/start and the t.me/<bot>?start=admin link open the panel for the admin."""
        await _open(dialog_manager, Panel.main)

    @router.message(Command("stats"), private, admin_filter)
    async def cmd_stats(message: Message, dialog_manager: DialogManager):
        """Open the statistics screen of the panel."""
        await _open(dialog_manager, Panel.stats)

    @router.errors(ExceptionTypeFilter(UnknownIntent, OutdatedIntent))
    async def on_stale_panel(event: ErrorEvent, dialog_manager: DialogManager):
        """Buttons of a panel from before a restart: open a fresh panel."""
        logger.info(f"Stale panel event: {event.exception}")
        callback = event.update.callback_query
        user = callback.from_user if callback else (
            event.update.message.from_user if event.update.message else None
        )
        if callback:
            try:
                await callback.answer("Панель устарела, открываю новую")
            except Exception:
                pass
            if callback.message:
                try:
                    await callback.message.delete()
                except Exception:
                    pass
        if user is None or user.id != config.admin_id:
            return
        await _open(dialog_manager, Panel.main)

    dialog = create_panel_dialog()
    dialog.message.filter(PanelInputFilter())
    router.include_router(dialog)
    setup_dialogs(router, message_manager=message_manager)
    return router
