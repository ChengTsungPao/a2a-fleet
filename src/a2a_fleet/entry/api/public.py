"""The endpoints that take no bearer token. Each has its own proof instead:

    GET  /pair/hello            nothing secret: node name, version, whether a code is showing
    POST /pair/claim            the one-time pairing code
    POST /bots/<name>/webhook   the chat platform's request signature
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ...net.fleet import Fleet
from ...net.pairing import ClaimBody, PairingManager


def routes(r: APIRouter, fleet: Fleet, pairing: PairingManager) -> None:
    @r.get("/pair/hello")
    async def hello() -> dict[str, Any]:
        return pairing.hello()

    @r.post("/pair/claim")
    async def claim(body: ClaimBody, request: Request) -> dict[str, Any]:
        return pairing.claim(body, request.client.host if request.client else "127.0.0.1")

    @r.post("/bots/{name}/webhook")
    async def bot_webhook(name: str, request: Request) -> JSONResponse:
        bot = fleet.local.bots.get(name)
        if bot is None or bot.receives != "webhook":
            return JSONResponse({"detail": "no such bot"}, status_code=404)
        headers = {k.lower(): v for k, v in request.headers.items()}
        # The bot answers the platform over HTTP while handling the event, so keep it off the event loop.
        status, body = await run_in_threadpool(bot.handle_webhook, headers, await request.body())
        return JSONResponse(body, status_code=status)
