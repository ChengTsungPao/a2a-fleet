"""The endpoints that take no bearer token. Each has its own proof instead:

    GET  /pair/hello            nothing secret: node name, version, whether a code is showing
    POST /pair/claim            the one-time pairing code

(`POST /bots/<name>/webhook`, proven by the chat platform's signature, is served by the bots package.)
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ...net.pairing import ClaimBody, PairingManager


def routes(r: APIRouter, pairing: PairingManager) -> None:
    @r.get("/pair/hello")
    async def hello() -> dict[str, Any]:
        return pairing.hello()

    @r.post("/pair/claim")
    async def claim(body: ClaimBody, request: Request) -> dict[str, Any]:
        return pairing.claim(body, request.client.host if request.client else "127.0.0.1")
