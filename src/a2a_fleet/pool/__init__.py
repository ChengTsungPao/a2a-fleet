"""Sharing a node with other people: per-caller quotas.

Optional. Core does not know this package exists: the app attaches it with
`setup(ctx)`, the same hook a plugin uses (plugins.py), which makes this the
reference example of one. When `[pool.quotas]` is configured, `enable()` adds
one admission check to the service, and that is the whole integration. Without
the configuration nothing here runs.

This is the first building block of a shared compute pool (docs/POOL.md):
metering already exists (`/usage`); quotas turn the meter into a limit.
Pricing, payment and untrusted tenants are deliberately not here.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter

from ..auth import caller
from ..config import Config
from ..core.service import FleetService
from .quota import QuotaCheck

if TYPE_CHECKING:
    from ..plugins import PluginContext

__all__ = ["QuotaCheck", "build_router", "enable", "setup"]


def setup(ctx: PluginContext) -> None:
    """Attach to a node: the quota check if any quota is configured, and the route that reports it."""
    ctx.add_router(build_router(enable(ctx.cfg, ctx.service)))


def enable(cfg: Config, service: FleetService) -> QuotaCheck | None:
    """Turn quotas on for this node if any are configured."""
    if not cfg.pool.quotas:
        return None
    check = QuotaCheck(cfg.pool, service.store)
    service.admission_checks.append(check)
    return check


def build_router(quotas: QuotaCheck | None) -> APIRouter:
    r = APIRouter(prefix="/api/v1/pool")

    @r.get("/quota")
    async def my_quota() -> dict[str, Any]:
        """What the caller has used in the current window, and its limits (null = unlimited)."""
        p = caller()
        p.require("read")
        if quotas is None:
            return {"enabled": False}
        return {"enabled": True, **quotas.report(p.name)}

    return r
