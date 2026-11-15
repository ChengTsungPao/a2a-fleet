"""Rooms and the direct line. Hosted on the node that receives the request."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ...auth import caller
from ...core.conversations import ConversationManager, ConversationSpec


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


def routes(r: APIRouter, conversations: ConversationManager) -> None:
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

    @r.post("/conversations/{conv_id}/stop")
    async def stop_conversation(conv_id: str) -> dict[str, Any]:
        return conversations.stop(conv_id, caller()).model_dump(mode="json")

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
