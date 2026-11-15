"""REST API (`/api/v1`). Thin: validation, auth scope, then `Fleet` or
`ConversationManager`. No business logic lives here.

Task, usage and audit endpoints accept `?node=` so one node can front the
whole fleet for the web UI and the phone. Conversations are hosted on the
node that receives the request.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .auth import caller
from .conversations import ConversationManager, ConversationSpec
from .fleet import Fleet
from .link import MailboxTransport
from .models import ApprovalDecision, DelegationPacket


class QuickBody(BaseModel):
    agent: str = "action"
    workdir: str | None = None


class MessageBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=20_000)
    more_turns: int = Field(0, ge=0, le=100)


class AskBody(BaseModel):
    message: str = Field(..., min_length=1, max_length=100_000)
    node: str | None = None
    agent: str = "claude"
    thread_id: str | None = None
    workdir: str | None = None
    wait_s: float = Field(45, ge=0, le=55)


class PollBody(BaseModel):
    wait_s: float = 25


class RespondBody(BaseModel):
    id: str
    status: int
    body: Any = None


def build_router(fleet: Fleet, conversations: ConversationManager) -> APIRouter:
    r = APIRouter(prefix="/api/v1")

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

    # ---- conversations (hosted on the node that receives the request) ----
    @r.post("/conversations", status_code=201)
    async def start_conversation(spec: ConversationSpec) -> dict[str, Any]:
        return conversations.start(spec, caller()).model_dump(mode="json")

    @r.get("/conversations")
    async def list_conversations(status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        caller().require("read")
        return [{**c.model_dump(mode="json", exclude={"messages"}), "message_count": len(c.messages),
                 "last_message": c.messages[-1].model_dump() if c.messages else None}
                for c in conversations.list(status, limit)]

    @r.get("/conversations/{conv_id}")
    async def get_conversation(conv_id: str) -> dict[str, Any]:
        caller().require("read")
        return conversations.get(conv_id).model_dump(mode="json")

    @r.post("/conversations/{conv_id}/messages")
    async def post_message(conv_id: str, body: MessageBody) -> dict[str, Any]:
        return conversations.post(conv_id, body.text, caller(), body.more_turns).model_dump(mode="json")

    @r.post("/ask")
    async def ask(body: AskBody) -> dict[str, Any]:
        """Direct line: send a message to an agent on any node and wait briefly for the reply."""
        conv = conversations.ask(caller(), body.message, body.node, body.agent, body.thread_id,
                                 body.workdir, speaker="human")
        return await conversations.wait_reply(conv.id, body.wait_s)

    @r.get("/ask/{thread_id}")
    async def ask_reply(thread_id: str, wait_s: float = 45) -> dict[str, Any]:
        caller().require("read")
        return await conversations.wait_reply(thread_id, min(max(wait_s, 0), 55))

    @r.post("/conversations/{conv_id}/stop")
    async def stop_conversation(conv_id: str) -> dict[str, Any]:
        return conversations.stop(conv_id, caller()).model_dump(mode="json")

    # ---- reverse link: a node behind NAT collects its requests here ----
    def _mailbox() -> MailboxTransport:
        name = caller().name.split(">")[0]
        transport = fleet.transport(name)
        if not isinstance(transport, MailboxTransport):
            raise PermissionError(f"token '{name}' does not belong to a peer with transport = \"mailbox\"")
        return transport

    @r.post("/link/poll")
    async def link_poll(body: PollBody) -> dict[str, Any]:
        return {"requests": await _mailbox().poll(body.wait_s)}

    @r.post("/link/respond")
    async def link_respond(body: RespondBody) -> dict[str, bool]:
        return {"delivered": _mailbox().respond(body.id, body.status, body.body)}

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

    return r
