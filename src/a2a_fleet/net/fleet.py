"""Multi-node routing: one facade, local execution or forwarding to a peer.

Every operation takes a node name. If it is this node (or omitted) the local
`FleetService` handles it; otherwise the same REST call is made against the
peer through its transport (see transports.py), carrying the original
caller's name for the peer's audit log. `target_node = "auto"` picks a node
by labels, agent availability and load.

Every operation checks the caller's own scope here, before it is handled
locally or forwarded: the peer only sees the forwarder token's role, so the
effective permission is the lower of the two.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from ..auth import Principal
from ..config import Config, PeerConfig
from ..core.errors import NoCapacity, NotFound, Refused
from ..core.service import FleetService
from ..models import TERMINAL, ApprovalDecision, DelegationPacket, TaskStatus
from . import link  # noqa: F401  (registers the "mailbox" transport)
from .transports import TRANSPORTS, PeerError, PeerTransport

AUTO = "auto"


class Fleet:
    def __init__(self, cfg: Config, service: FleetService):
        self.cfg, self.local = cfg, service
        self._transports: dict[str, PeerTransport] = {}
        for peer in cfg.peers:
            self._transports[peer.name] = self._build_transport(peer)

    @staticmethod
    def _build_transport(peer: PeerConfig) -> PeerTransport:
        if peer.transport not in TRANSPORTS:
            raise ValueError(f"peer '{peer.name}': unknown transport '{peer.transport}' "
                             f"(known: {sorted(TRANSPORTS)})")
        return TRANSPORTS[peer.transport](peer)

    def add_peer(self, peer: PeerConfig) -> None:
        """Start routing to a peer now (pairing), replacing one of the same name."""
        self.remove_peer(peer.name)
        self.cfg.peers.append(peer)
        self._transports[peer.name] = self._build_transport(peer)

    def remove_peer(self, name: str) -> None:
        self.cfg.peers[:] = [p for p in self.cfg.peers if p.name != name]
        self._transports.pop(name, None)  # its HTTP client is closed when collected

    async def aclose(self) -> None:
        for t in self._transports.values():
            await t.aclose()

    def is_local(self, node: str | None) -> bool:
        return node in (None, "", self.cfg.node_name)

    def transport(self, node: str) -> PeerTransport | None:
        return self._transports.get(node)

    async def _peer(self, node: str, caller: Principal, method: str, path: str,
                    params: dict[str, Any] | None = None, json: Any = None) -> Any:
        transport = self._transports.get(node)
        if transport is None:
            known = [self.cfg.node_name, *self._transports]
            raise NotFound(f"unknown node '{node}'; known nodes: {known}")
        return await transport.request(caller.name, method, path, params, json)

    # ---- nodes and placement ----
    async def nodes(self, caller: Principal) -> list[dict[str, Any]]:
        caller.require("read")

        async def probe(name: str) -> dict[str, Any]:
            try:
                return await self._peer(name, caller, "GET", "/node")
            except (PeerError, NotFound) as e:
                return {"name": name, "online": False, "error": str(e)}

        peers = await asyncio.gather(*(probe(p.name) for p in self.cfg.peers))
        return [{**self.node_info(), "self": True}, *peers]

    def node_info(self) -> dict[str, Any]:
        """The local node's description plus its connections, which only this layer knows."""
        uplinks = {u.name for u in self.cfg.uplinks}
        links = [{"to": p.name, "transport": p.transport, "uplink": p.name in uplinks} for p in self.cfg.peers]
        return {**self.local.node_info(), "links": links}

    async def place(self, packet: DelegationPacket, caller: Principal) -> str:
        """Choose a node for an "auto" delegation: must be online, offer the agent
        and carry every required label; among those, the least loaded wins and
        this node wins ties (no network hop)."""
        need = set(packet.requires)
        candidates = []
        for n in await self.nodes(caller):
            if not n.get("online"):
                continue
            if not any(a["name"] == packet.agent and a["available"] for a in n.get("agents", [])):
                continue
            if not need <= set(n.get("labels", [])):
                continue
            load = (n.get("running", 0) + n.get("queued", 0)) / max(n.get("max_concurrent_tasks", 1), 1)
            candidates.append((load, 0 if n.get("self") else 1, n["name"]))
        if not candidates:
            raise NoCapacity(f"no online node offers agent '{packet.agent}'"
                              + (f" with labels {sorted(need)}" if need else ""))
        return min(candidates)[2]

    # ---- task operations ----
    async def submit(self, packet: DelegationPacket, caller: Principal) -> dict[str, Any]:
        caller.require("run")
        if packet.target_node == AUTO:
            packet = packet.model_copy(update={"target_node": await self.place(packet, caller)})
        if self.is_local(packet.target_node):
            return self.local.submit(packet, caller).model_dump(mode="json")
        return await self._peer(packet.target_node, caller, "POST", "/tasks",
                                json=packet.model_dump(mode="json"))

    async def get(self, task_id: str, node: str | None, caller: Principal) -> dict[str, Any]:
        caller.require("read")
        if self.is_local(node):
            return self.local.get(task_id).model_dump(mode="json")
        return await self._peer(node, caller, "GET", f"/tasks/{task_id}")

    async def list(self, node: str | None, caller: Principal, status: list[str] | None = None,
                   limit: int = 50, before: float | None = None) -> list[dict[str, Any]]:
        caller.require("read")
        if self.is_local(node):
            unknown = set(status or []) - set(TaskStatus)
            if unknown:
                raise Refused(f"unknown status {sorted(unknown)}; known: {[s.value for s in TaskStatus]}")
            statuses = [TaskStatus(s) for s in status] if status else None
            return [t.model_dump(mode="json") for t in self.local.list(statuses, limit, before)]
        return await self._peer(node, caller, "GET", "/tasks",
                                params={"status": status, "limit": limit, "before": before})

    async def log(self, task_id: str, node: str | None, caller: Principal, offset: int = 0,
                  limit: int = 65536, stream: str = "stdout") -> dict[str, Any]:
        caller.require("read")
        if self.is_local(node):
            return self.local.read_log(task_id, offset, limit, stream).model_dump()
        return await self._peer(node, caller, "GET", f"/tasks/{task_id}/log",
                                params={"offset": offset, "limit": limit, "stream": stream})

    async def cancel(self, task_id: str, node: str | None, caller: Principal) -> dict[str, Any]:
        caller.require("run")
        if self.is_local(node):
            return self.local.cancel(task_id, caller).model_dump(mode="json")
        return await self._peer(node, caller, "POST", f"/tasks/{task_id}/cancel")

    async def decide(self, task_id: str, node: str | None, decision: ApprovalDecision,
                     caller: Principal) -> dict[str, Any]:
        caller.require("approve")
        if self.is_local(node):
            return self.local.decide(task_id, decision, caller).model_dump(mode="json")
        return await self._peer(node, caller, "POST", f"/tasks/{task_id}/approval",
                                json=decision.model_dump())

    async def usage(self, node: str | None, caller: Principal, days: float = 7) -> list[dict[str, Any]]:
        caller.require("read")
        if self.is_local(node):
            return self.local.store.usage(time.time() - days * 86400)
        return await self._peer(node, caller, "GET", "/usage", params={"days": days})

    async def audit(self, node: str | None, caller: Principal, limit: int = 100,
                    before_seq: int | None = None, task_id: str | None = None) -> list[dict[str, Any]]:
        caller.require("read")
        if self.is_local(node):
            events = self.local.store.list_audit(min(max(limit, 1), 1000), before_seq, task_id)
            return [e.model_dump() for e in events]
        return await self._peer(node, caller, "GET", "/audit",
                                {"limit": limit, "before_seq": before_seq, "task_id": task_id})

    async def verify_audit(self, node: str | None, caller: Principal) -> dict[str, Any]:
        caller.require("read")
        if self.is_local(node):
            return self.local.store.verify_audit()
        return await self._peer(node, caller, "GET", "/audit/verify")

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
