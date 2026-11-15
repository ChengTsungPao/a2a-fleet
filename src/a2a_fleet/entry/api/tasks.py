"""Identity, nodes, tasks, quick actions, usage and audit."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ...auth import caller
from ...models import ApprovalDecision, DelegationPacket
from ...net.fleet import Fleet


class QuickBody(BaseModel):
    agent: str = "action"
    workdir: str | None = None


def routes(r: APIRouter, fleet: Fleet) -> None:
    @r.get("/me")
    async def me() -> dict[str, Any]:
        p = caller()
        return {"name": p.name, "role": p.role, "scopes": sorted(p.scopes), "node": fleet.cfg.node_name}

    @r.get("/node")
    async def node() -> dict[str, Any]:
        caller().require("read")
        return fleet.local.node_info()

    @r.get("/nodes")
    async def nodes() -> list[dict[str, Any]]:
        p = caller()
        p.require("read")
        return await fleet.nodes(p)

    @r.post("/tasks", status_code=201)
    async def start_task(packet: DelegationPacket) -> dict[str, Any]:
        return await fleet.submit(packet, caller())

    @r.get("/tasks")
    async def list_tasks(node: str | None = None, status: list[str] | None = Query(None),
                         limit: int = 50, before: float | None = None) -> list[dict[str, Any]]:
        p = caller()
        p.require("read")
        return await fleet.list(node, p, status, limit, before)

    @r.get("/tasks/{task_id}")
    async def get_task(task_id: str, node: str | None = None) -> dict[str, Any]:
        p = caller()
        p.require("read")
        return await fleet.get(task_id, node, p)

    @r.get("/tasks/{task_id}/log")
    async def get_log(task_id: str, node: str | None = None, offset: int = 0, limit: int = 65536,
                      stream: str = "stdout") -> dict[str, Any]:
        p = caller()
        p.require("read")
        return await fleet.log(task_id, node, p, offset, limit, stream)

    @r.post("/tasks/{task_id}/cancel")
    async def cancel(task_id: str, node: str | None = None) -> dict[str, Any]:
        return await fleet.cancel(task_id, node, caller())

    @r.post("/tasks/{task_id}/approval")
    async def decide(task_id: str, decision: ApprovalDecision, node: str | None = None) -> dict[str, Any]:
        return await fleet.decide(task_id, node, decision, caller())

    @r.post("/quick/{name}", status_code=201)
    async def quick(name: str, body: QuickBody | None = None, node: str | None = None) -> dict[str, Any]:
        """One-tap whitelisted action, for phone shortcuts and home-screen tiles."""
        body = body or QuickBody()
        packet = DelegationPacket(target_node=node, agent=body.agent, instruction=name, workdir=body.workdir)
        return await fleet.submit(packet, caller())

    @r.get("/usage")
    async def usage(node: str | None = None, days: float = 7) -> list[dict[str, Any]]:
        """Metering per caller and agent: task count, run time, model cost."""
        p = caller()
        p.require("read")
        return await fleet.usage(node, p, min(max(days, 0.01), 365))

    @r.get("/audit")
    async def audit(node: str | None = None, limit: int = 100, before_seq: int | None = None,
                    task_id: str | None = None) -> list[dict[str, Any]]:
        p = caller()
        p.require("read")
        return await fleet.audit(node, p, limit, before_seq, task_id)

    @r.get("/audit/verify")
    async def audit_verify(node: str | None = None) -> dict[str, Any]:
        p = caller()
        p.require("read")
        return await fleet.verify_audit(node, p)
