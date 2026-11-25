"""Identity, nodes, tasks, quick actions, usage and audit."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ...auth import caller
from ...models import ApprovalDecision, AuditEvent, DelegationPacket, LogChunk, Task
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
        return fleet.node_info(caller())

    @r.get("/nodes")
    async def nodes() -> list[dict[str, Any]]:
        return await fleet.nodes(caller())

    @r.post("/tasks", status_code=201)
    async def start_task(packet: DelegationPacket) -> Task:
        return await fleet.submit(packet, caller())

    @r.get("/tasks")
    async def list_tasks(node: str | None = None, status: list[str] | None = Query(None),
                         limit: int = 50, before: float | None = None) -> list[Task]:
        return await fleet.list(node, caller(), status, limit, before)

    @r.get("/tasks/{task_id}")
    async def get_task(task_id: str, node: str | None = None) -> Task:
        return await fleet.get(task_id, node, caller())

    @r.get("/tasks/{task_id}/log")
    async def get_log(task_id: str, node: str | None = None, offset: int = 0, limit: int = 65536,
                      stream: str = "stdout") -> LogChunk:
        return await fleet.log(task_id, node, caller(), offset, limit, stream)

    @r.post("/tasks/{task_id}/cancel")
    async def cancel(task_id: str, node: str | None = None) -> Task:
        return await fleet.cancel(task_id, node, caller())

    @r.post("/tasks/{task_id}/approval")
    async def decide(task_id: str, decision: ApprovalDecision, node: str | None = None) -> Task:
        return await fleet.decide(task_id, node, decision, caller())

    @r.post("/quick/{name}", status_code=201)
    async def quick(name: str, body: QuickBody | None = None, node: str | None = None) -> Task:
        """One-tap whitelisted action, for phone shortcuts and home-screen tiles."""
        body = body or QuickBody()
        packet = DelegationPacket(target_node=node, agent=body.agent, instruction=name, workdir=body.workdir)
        return await fleet.submit(packet, caller())

    @r.get("/usage")
    async def usage(node: str | None = None, days: float = 7) -> list[dict[str, Any]]:
        """Metering per caller and agent: task count, run time, model cost."""
        return await fleet.usage(node, caller(), min(max(days, 0.01), 365))

    @r.get("/threads")
    async def threads(node: str | None = None) -> list[dict[str, Any]]:
        """A node's tasks grouped by agent session (or alone): turns, latest result, running, awaiting approval."""
        return await fleet.threads(node, caller())

    @r.get("/thread")
    async def thread(key: str, node: str | None = None) -> dict[str, Any]:
        """The turns of one thread, oldest first. The key goes in the query: it holds a session id."""
        return await fleet.thread(key, node, caller())

    @r.get("/audit")
    async def audit(node: str | None = None, limit: int = 100, before_seq: int | None = None,
                    task_id: str | None = None) -> list[AuditEvent]:
        return await fleet.audit(node, caller(), limit, before_seq, task_id)

    @r.get("/audit/verify")
    async def audit_verify(node: str | None = None) -> dict[str, Any]:
        return await fleet.verify_audit(node, caller())
