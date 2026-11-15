"""Pairing codes, peers, tokens for local harnesses, and discovery. Admin only; this node only."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from ...auth import caller
from ...config import Role
from ...net import discovery
from ...net.fleet import Fleet
from ...net.pairing import PairingManager


class PairOpenBody(BaseModel):
    role: Role = "operator"


class PairJoinBody(BaseModel):
    url: str = Field(..., min_length=8, max_length=200, pattern=r"^https?://")
    code: str = Field(..., min_length=6, max_length=16)
    role: Role = "operator"


class TokenBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    role: Role = "operator"


def routes(r: APIRouter, fleet: Fleet, pairing: PairingManager) -> None:
    @r.post("/pair/open")
    async def pair_open(body: PairOpenBody | None = None) -> dict[str, Any]:
        """Show a one-time code that another machine can use to pair with this one."""
        return pairing.open(caller(), (body or PairOpenBody()).role)

    @r.get("/pair/status")
    async def pair_status() -> dict[str, Any]:
        caller().require("admin")
        return pairing.status()

    @r.post("/pair/join")
    async def pair_join(body: PairJoinBody) -> dict[str, Any]:
        """Pair this machine with another one that is showing a code."""
        return await pairing.join(caller(), body.url, body.code, body.role)

    @r.delete("/peers/{name}")
    async def unpair(name: str) -> dict[str, str]:
        pairing.unpair(caller(), name)
        return {"removed": name}

    @r.post("/tokens", status_code=201)
    async def issue_token(body: TokenBody) -> dict[str, str]:
        """Create a token for a harness on this machine (`fleet connect`). Shown once."""
        return {"name": body.name, "role": body.role, "token": pairing.issue_token(caller(), body.name, body.role)}

    @r.get("/discover")
    async def discover(subnet: list[str] | None = Query(None), port: list[int] | None = Query(None)) -> dict[str, Any]:
        """Look for fleet nodes on this machine's ZeroTier subnet (or the given subnets)."""
        caller().require("admin")
        found = await discovery.scan(subnet, port or [fleet.cfg.port])
        known = {p.name for p in fleet.cfg.peers}
        return {"networks": [{"interface": n.interface, "address": n.address, "subnet": str(n.network)}
                             for n in discovery.overlay_networks()],
                "nodes": [{**f, "self": f["node"] == fleet.cfg.node_name, "paired": f["node"] in known} for f in found]}
