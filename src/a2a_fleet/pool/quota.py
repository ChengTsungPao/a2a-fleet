"""Quota check: refuse a request when its caller has used up the window's allowance."""
from __future__ import annotations

import time
from typing import Any

from ..auth import Principal, originator
from ..config import PoolConfig, Quota
from ..core.errors import QuotaExceeded
from ..core.store import Store
from ..models import DelegationPacket

WILDCARD = "*"


class QuotaCheck:
    """An admission check (see FleetService.admission_checks).

    A caller is identified by its originator, so the same person is counted
    once whether they call this node directly or through another one.
    """

    def __init__(self, cfg: PoolConfig, store: Store):
        self.cfg, self.store = cfg, store

    def quota_for(self, who: str) -> Quota | None:
        return self.cfg.quotas.get(who) or self.cfg.quotas.get(WILDCARD)

    def used(self, who: str) -> dict[str, float]:
        """What `who` consumed on this node within the window."""
        since = time.time() - self.cfg.window_days * 86400
        rows = [r for r in self.store.usage(since) if originator(r["requester"]) == who]
        return {"tasks": sum(r["tasks"] for r in rows),
                "run_minutes": round(sum(r["run_seconds"] for r in rows) / 60, 2),
                "cost_usd": round(sum(r["cost_usd"] for r in rows), 4)}

    def report(self, caller_name: str) -> dict[str, Any]:
        who = originator(caller_name)
        quota = self.quota_for(who)
        return {"caller": who, "window_days": self.cfg.window_days, "used": self.used(who),
                "limit": quota.model_dump() if quota else None}

    def __call__(self, packet: DelegationPacket, caller: Principal) -> None:
        who = originator(caller.name)
        quota = self.quota_for(who)
        if quota is None:
            return
        used = self.used(who)
        for field, unit in (("tasks", "tasks"), ("run_minutes", "minutes of run time"), ("cost_usd", "USD of model cost")):
            limit = getattr(quota, field)
            if limit is not None and used[field] >= limit:
                raise QuotaExceeded(f"quota reached for '{who}': {used[field]:g} of {limit:g} {unit} "
                                  f"in the last {self.cfg.window_days:g} day(s)")
