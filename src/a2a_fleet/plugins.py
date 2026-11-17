"""Plugins: modules named in the config that extend a node without changing it.

A plugin is an importable module listed in `plugins`. Importing it is enough to
register new kinds (agents, transports, memory providers, notifiers, turn
strategies, chat platforms). To attach to the running node it also defines:

    def setup(ctx: PluginContext) -> None:
        ctx.service.admission_checks.append(my_check)
        ctx.add_router(my_router)
        ctx.on_startup(my_thread.start)
        ctx.on_shutdown(my_thread.stop)
        limit = ctx.settings.get("limit", 10)   # [plugin_settings."<module>"]

The app calls `setup` once, after the node is built and before it serves. The
built-in optional features (`bots`, `pool`) attach through the same function.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from types import ModuleType
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:
    from fastapi import APIRouter

    from .config import Config
    from .conversations import ConversationManager
    from .core.service import FleetService
    from .net.fleet import Fleet

Hook = Callable[[], "Awaitable[None] | None"]  # a plain or an async function


@dataclass(frozen=True)
class PluginContext:
    """What a plugin's `setup` gets: the node's parts, and where to attach."""

    cfg: Config
    service: FleetService  # the local node: tasks, store (audit), notify, admission_checks
    fleet: Fleet  # the local node plus its peers
    conversations: ConversationManager
    # Routes are served behind the node's bearer-token check; check the scope
    # inside each route with `auth.caller().require(...)`.
    add_router: Callable[[APIRouter], None]
    on_startup: Callable[[Hook], None]  # runs after the node has started
    on_shutdown: Callable[[Hook], None]  # runs before the node stops, last registered first
    settings: dict[str, Any] = field(default_factory=dict)  # this plugin's own table in the config


def load(cfg: Config) -> dict[str, ModuleType]:
    """Import the configured plugin modules.

    Must run before the node is built: importing is what registers the kinds
    that the node's parts look up while they are constructed.
    """
    return {name: importlib.import_module(name) for name in cfg.plugins}
