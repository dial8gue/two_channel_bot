"""Commands that open the admin panel and wiring of the panel dialog."""
import logging
import re

from aiogram import F, Router
from aiogram.enums import ChatType, ContentType
from aiogram.filters import Command, CommandObject, CommandStart, ExceptionTypeFilter, Filter
from aiogram.types import ErrorEvent, Message
from aiogram_dialog import DialogManager, ShowMode, StartMode, setup_dialogs
from aiogram_dialog.api.exceptions import OutdatedIntent, UnknownIntent
from aiogram_dialog.api.internal import CONTEXT_KEY

from bot.filters.admin_filter import IsAdminFilter
from aiogram.fsm.storage.memory import SimpleEventIsolation

from bot.panel.states import INPUT_STATES, Panel
from bot.panel.storage import SharedTopicIsolation
from bot.panel.windows import SCOPE_KEY, create_panel_dialog
from config.settings import Config
from services.settings_service import SETTINGS_BY_KEY
from utils.i18n import lang_for, tr


logger = logging.getLogger(__name__)

# Deep link payload: edit one setting of a group (see group_panel_router)
GROUP_SETTING_LINK = re.compile(r"^gs_(-?\d+)_([a-z_]+)$")

# Messages a person sends (text and media); everything else is a service message
USER_CONTENT_TYPES = frozenset({
    ContentType.TEXT, ContentType.PHOTO, ContentType.VIDEO, ContentType.ANIMATION,
    ContentType.DOCUMENT, ContentType.AUDIO, ContentType.VOICE, ContentType.VIDEO_NOTE,
    ContentType.STICKER, ContentType.POLL, ContentType.LOCATION, ContentType.VENUE,
    ContentType.CONTACT, ContentType.DICE,
})


def group_setting_payload(chat_id: int, key: str) -> str:
    """Start payload of the link that opens a group setting input in the private chat."""
    return f"gs_{chat_id}_{key}"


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
        # Service messages (e.g. a new topic) are never input
        if message.content_type not in USER_CONTENT_TYPES:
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
    async def cmd_start(message: Message, dialog_manager: DialogManager, command: CommandObject):
        """
        /start and the t.me/<bot>?start=admin link open the panel for the admin.

        t.me/<bot>?start=gs_<chat_id>_<key> (from the group panel) opens the
        input of one group setting: typing a value in the group itself would
        show it to everyone and put it into the chat log.
        """
        match = GROUP_SETTING_LINK.match(command.args or "")
        spec = SETTINGS_BY_KEY.get(match.group(2)) if match else None
        if spec is not None and spec.per_group:
            chat_id = int(match.group(1))
            await dialog_manager.start(
                Panel.input,
                data={
                    SCOPE_KEY: chat_id, "chat_id": chat_id,
                    "key": spec.key, "section": spec.section,
                },
                mode=StartMode.RESET_STACK,
                show_mode=ShowMode.SEND,
            )
            return
        await _open(dialog_manager, Panel.main)

    @router.message(Command("stats"), private, admin_filter)
    async def cmd_stats(message: Message, dialog_manager: DialogManager):
        """Open the statistics screen of the panel."""
        await _open(dialog_manager, Panel.stats)

    @router.errors(ExceptionTypeFilter(UnknownIntent, OutdatedIntent))
    async def on_stale_panel(event: ErrorEvent, dialog_manager: DialogManager, **kwargs):
        """Buttons of a panel from before a restart: open a fresh panel."""
        logger.info(f"Stale panel event: {event.exception}")
        callback = event.update.callback_query
        user = callback.from_user if callback else (
            event.update.message.from_user if event.update.message else None
        )
        if callback:
            try:
                lang = lang_for(kwargs.get("settings_service"), user)
                await callback.answer(tr("Панель устарела, открываю новую", lang))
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
    # Same keys as SharedTopicStorage (bot/main.py): one panel for all topics
    setup_dialogs(
        router, message_manager=message_manager,
        events_isolation=SharedTopicIsolation(SimpleEventIsolation()),
    )
    return router
