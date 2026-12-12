"""Small widgets and helpers shared by the panel windows."""
import html
from typing import Any

from aiogram.types import DisabledButton, InlineKeyboardButton
from aiogram_dialog import DialogManager
from aiogram_dialog.widgets.kbd import Select
from aiogram_dialog.widgets.text import Const
from aiogram import F
from aiogram_dialog.widgets.style import EMPTY_STYLE, Style, StyleCase

from utils.i18n import lang_for, tr


# Button colors (Bot API 9.4)
STYLE_BY_ITEM = StyleCase(
    {
        "success": Style(style="success"),
        "danger": Style(style="danger"),
        "primary": Style(style="primary"),
        ...: EMPTY_STYLE,
    },
    selector=F["item"]["style"],
)
DANGER = Style(style="danger")
SUCCESS = Style(style="success")
PRIMARY = Style(style="primary")


def esc(value: Any) -> str:
    """Escape a value for HTML parse mode."""
    return html.escape(str(value), quote=False)


def panel_lang(manager: DialogManager) -> str:
    """Interface language for the user of the current update."""
    data = manager.middleware_data
    return lang_for(data.get("settings_service"), data.get("event_from_user"))


class Tr(Const):
    """Constant text translated to the interface language at render time."""

    async def _render_text(self, data: dict, manager: DialogManager) -> str:
        return tr(self.text, panel_lang(manager))


def short(text: str, limit: int = 40) -> str:
    """Trim button text to keep keyboards readable."""
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


class OptionSelect(Select):
    """
    Select whose items may be marked as current.

    The current item is rendered as a disabled button (Bot API 10.3), so the
    admin sees the active value and cannot pick it again.
    """

    async def _render_button(
        self, pos: int, item: Any, target_item: Any, data: dict,
        manager: DialogManager,
    ) -> InlineKeyboardButton:
        button = await super()._render_button(pos, item, target_item, data, manager)
        if isinstance(item, dict) and item.get("current"):
            return InlineKeyboardButton(
                text=button.text,
                disabled=DisabledButton(),
                style="primary",
            )
        return button
