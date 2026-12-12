"""
Plugin interface.

A plugin is a package in ``plugins/`` whose ``__init__`` exposes ``plugin``,
a ``Plugin`` instance. The plugin brings:

- one settings section (``Section(plugin=True)``) and its settings: they show
  up on the "Plugins" screen of the admin panel and the Mini App, settings
  with ``per_group=True`` also in the settings of every group;
- an aiogram router built by ``create_router(context)`` at startup;
- commands for the menus, shown while the given setting is on.

Setting keys must start with ``<plugin id>_``. Handlers receive the usual
dependencies (``settings_service``, ``admin_service``, ``config``...) from the
dispatcher and read their settings with ``settings_service.get(key, chat_id)``.
"""
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, List, Optional, Tuple

from services.settings_spec import Section, SettingSpec


@dataclass(frozen=True)
class PluginCommand:
    """Command of a plugin in the bot's command menus."""
    command: str
    description: str
    # Bool setting whose global value puts the command into the menu of private
    # chats / of groups; "" = never shown there
    private_key: str = ""
    group_key: str = ""


class PluginStorage:
    """Small key-value store of one plugin (table plugin_data), e.g. a user's choice."""

    def __init__(self, repository, plugin_id: str):
        self.repository = repository
        self.plugin_id = plugin_id

    async def get(self, scope_id: int, key: str) -> Optional[str]:
        return await self.repository.get(self.plugin_id, scope_id, key)

    async def set(self, scope_id: int, key: str, value: str) -> None:
        await self.repository.set(self.plugin_id, scope_id, key, value)

    async def delete(self, scope_id: int, key: str) -> None:
        await self.repository.delete(self.plugin_id, scope_id, key)


# Guest Mode handler: await handler(message, text, settings_service) -> True if it
# answered the query (``text`` is the query without the bot's mention)
GuestHandler = Callable[[Any, str, Any], Awaitable[bool]]


@dataclass
class PluginContext:
    """What a plugin gets at startup."""
    config: Any
    storage: PluginStorage
    shutdown_callbacks: List[Callable[[], Awaitable[None]]] = field(default_factory=list)
    guest_handlers: List[GuestHandler] = field(default_factory=list)

    def on_shutdown(self, callback: Callable[[], Awaitable[None]]) -> None:
        """Call ``await callback()`` when the bot stops (close sessions etc.)."""
        self.shutdown_callbacks.append(callback)

    def on_guest(self, handler: GuestHandler) -> None:
        """
        Offer ``handler`` every Guest Mode query before the bot answers it with
        the model. Runs after the Guest Mode switch but before the general guest
        anti-spam, so the plugin limits its own queries; return False to let
        the query go on.
        """
        self.guest_handlers.append(handler)


@dataclass(frozen=True)
class Plugin:
    id: str
    section: Section
    settings: Tuple[SettingSpec, ...]
    # Builds the plugin's router; called once at startup
    create_router: Callable[[PluginContext], Any]
    commands: Tuple[PluginCommand, ...] = ()


def _values(targets: Any) -> dict:
    """Plugin values on SettingsTargets (test doubles may lack the field)."""
    store = getattr(targets, "plugins", None)
    if store is None:
        store = {}
        setattr(targets, "plugins", store)
    return store


def plugin_setting(plugin_id: str, name: str, default: Any, **spec: Any) -> SettingSpec:
    """
    Setting ``<plugin_id>_<name>`` of a plugin section with a code default.

    The global value lives in ``SettingsTargets.plugins``; saved values and
    group overrides are handled by SettingsService like for any setting.
    """
    def getter(targets: Any) -> Any:
        return _values(targets).get(plugin_id, {}).get(name, default)

    def setter(targets: Any, value: Any) -> None:
        _values(targets).setdefault(plugin_id, {})[name] = value

    return SettingSpec(
        key=f"{plugin_id}_{name}", section=plugin_id, getter=getter, setter=setter, **spec,
    )
