"""
Installed plugins: every package in this directory that exposes ``plugin``.

Discovery happens at import and must stay light: the settings registry
(services.settings_service) imports ``PLUGINS`` to add the plugins' settings,
so plugin packages may import only ``plugins.base`` / ``services.settings_spec``
at module level and import their routers inside ``create_router``.
A plugin that fails to load or is declared wrongly is skipped with an error
in the log; the bot keeps working without it.
"""
import importlib
import logging
import pkgutil
from typing import List

from plugins.base import Plugin


logger = logging.getLogger(__name__)


def validate(plugin: Plugin) -> None:
    """Raise ValueError if the plugin breaks the rules of plugins.base."""
    if not plugin.id.isidentifier() or plugin.id != plugin.id.lower():
        raise ValueError(f"bad plugin id {plugin.id!r}")
    if plugin.section.id != plugin.id or not plugin.section.plugin:
        raise ValueError("the section must have the plugin id and plugin=True")
    keys = set()
    for spec in plugin.settings:
        if not spec.key.startswith(f"{plugin.id}_") or spec.section != plugin.id:
            raise ValueError(f"setting {spec.key!r} must start with '{plugin.id}_' and use its section")
        if spec.per_thread or spec.per_guest:
            raise ValueError(f"setting {spec.key!r}: plugins have no threads or Guest Mode profile settings")
        keys.add(spec.key)
    for command in plugin.commands:
        for key in (command.private_key, command.group_key):
            if key and key not in keys:
                raise ValueError(f"command /{command.command} refers to unknown setting {key!r}")


def discover() -> List[Plugin]:
    """Load the plugins of this package, sorted by package name."""
    result: List[Plugin] = []
    seen = set()
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda item: item.name):
        if not info.ispkg or info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{info.name}")
            plugin = getattr(module, "plugin", None)
            if not isinstance(plugin, Plugin):
                raise ValueError("no 'plugin' object")
            validate(plugin)
            if plugin.id in seen:
                raise ValueError(f"duplicate plugin id {plugin.id!r}")
        except Exception as e:
            logger.error(f"Plugin '{info.name}' skipped: {e}", exc_info=True)
            continue
        seen.add(plugin.id)
        result.append(plugin)
    return result


PLUGINS: List[Plugin] = discover()
