"""Reverse link: a node behind NAT collects its requests here and posts the answers back."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from ...auth import caller
from ...net.fleet import Fleet
from ...net.link import MailboxTransport


class PollBody(BaseModel):
    wait_s: float = 25


class RespondBody(BaseModel):
    id: str
    status: int
    body: Any = None


def routes(r: APIRouter, fleet: Fleet) -> None:
    def mailbox() -> MailboxTransport:
        """The caller's own mailbox: a token may only collect mail for the peer it is named after."""
        name = caller().name.split(">")[0]
        transport = fleet.transport(name)
        if not isinstance(transport, MailboxTransport):
            raise PermissionError(f"token '{name}' does not belong to a peer with transport = \"mailbox\"")
        return transport

    @r.post("/link/poll")
    async def link_poll(body: PollBody) -> dict[str, Any]:
        return {"requests": await mailbox().poll(body.wait_s)}

    @r.post("/link/respond")
    async def link_respond(body: RespondBody) -> dict[str, bool]:
        return {"delivered": mailbox().respond(body.id, body.status, body.body)}
