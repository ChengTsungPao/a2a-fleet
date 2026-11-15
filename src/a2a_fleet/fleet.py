"""Multi-node routing: one facade, local execution or forwarding to a peer.

Every operation takes a node name. If it is this node (or omitted) the local
`FleetService` handles it; otherwise the same REST call is made against the
peer through its transport (see transports.py), carrying the original
caller's name for the peer's audit log.
"""
from __future__ import annotations

import asyncio
from typing import Any

from .auth import Principal
from .config import Config
from .models import TERMINAL, ApprovalDecision, DelegationPacket, TaskStatus
from .service import FleetService, NotFound
from .transports import TRANSPORTS, PeerError, PeerTransport


class Fleet:
    def __init__(self, cfg: Config, service: FleetService):
        self.cfg, self.local = cfg, service
        self._transports: dict[str, PeerTransport] = {}
        for peer in cfg.peers:
            if peer.transport not in TRANSPORTS:
                raise ValueError(f"peer '{peer.name}': unknown transport '{peer.transport}' "
                                 f"(known: {sorted(TRANSPORTS)})")
            self._transports[peer.name] = TRANSPORTS[peer.transport](peer)

    async def aclose(self) -> None:
        for t in self._transports.values():
            await t.aclose()

    def is_local(self, node: str | None) -> bool:
        return node in (None, "", self.cfg.node_name)

    async def _peer(self, node: str, caller: Principal, method: str, path: str,
                    params: dict[str, Any] | None = None, json: Any = None) -> Any:
        transport = self._transports.get(node)
        if transport is None:
            known = [self.cfg.node_name, *self._transports]
            raise NotFound(f"unknown node '{node}'; known nodes: {known}")
        return await transport.request(caller.name, method, path, params, json)

    # ---- operations ----
    async def nodes(self, caller: Principal) -> list[dict[str, Any]]:
        async def probe(name: str) -> dict[str, Any]:
            try:
                return await self._peer(name, caller, "GET", "/node")
            except (PeerError, NotFound) as e:
                return {"name": name, "online": False, "error": str(e)}

        peers = await asyncio.gather(*(probe(p.name) for p in self.cfg.peers))
        return [{**self.local.node_info(), "self": True}, *peers]

    async def submit(self, packet: DelegationPacket, caller: Principal) -> dict[str, Any]:
        if self.is_local(packet.target_node):
            return self.local.submit(packet, caller).model_dump(mode="json")
        return await self._peer(packet.target_node, caller, "POST", "/tasks",
                                json=packet.model_dump(mode="json"))

    async def get(self, task_id: str, node: str | None, caller: Principal) -> dict[str, Any]:
        if self.is_local(node):
            return self.local.get(task_id).model_dump(mode="json")
        return await self._peer(node, caller, "GET", f"/tasks/{task_id}")

    async def list(self, node: str | None, caller: Principal, status: list[str] | None = None,
                   limit: int = 50, before: float | None = None) -> list[dict[str, Any]]:
        if self.is_local(node):
            statuses = [TaskStatus(s) for s in status] if status else None
            return [t.model_dump(mode="json") for t in self.local.list(statuses, limit, before)]
        return await self._peer(node, caller, "GET", "/tasks",
                                params={"status": status, "limit": limit, "before": before})

    async def log(self, task_id: str, node: str | None, caller: Principal, offset: int = 0,
                  limit: int = 65536, stream: str = "stdout") -> dict[str, Any]:
        if self.is_local(node):
            return self.local.read_log(task_id, offset, limit, stream).model_dump()
        return await self._peer(node, caller, "GET", f"/tasks/{task_id}/log",
                                params={"offset": offset, "limit": limit, "stream": stream})

    async def cancel(self, task_id: str, node: str | None, caller: Principal) -> dict[str, Any]:
        if self.is_local(node):
            return self.local.cancel(task_id, caller).model_dump(mode="json")
        return await self._peer(node, caller, "POST", f"/tasks/{task_id}/cancel")

    async def decide(self, task_id: str, node: str | None, decision: ApprovalDecision,
                     caller: Principal) -> dict[str, Any]:
        if self.is_local(node):
            return self.local.decide(task_id, decision, caller).model_dump(mode="json")
        return await self._peer(node, caller, "POST", f"/tasks/{task_id}/approval",
                                json=decision.model_dump())

    async def wait(self, task_id: str, node: str | None, caller: Principal,
                   timeout_s: float) -> dict[str, Any]:
        """Poll until the task is terminal or the (short) timeout passes."""
        deadline = asyncio.get_running_loop().time() + timeout_s
        interval = 0.5 if self.is_local(node) else 2.0
        while True:
            task = await self.get(task_id, node, caller)
            if TaskStatus(task["status"]) in TERMINAL or asyncio.get_running_loop().time() >= deadline:
                return task
            await asyncio.sleep(interval)
