"""Reverse link: reach a node that cannot accept inbound connections.

Cloud -> edge is blocked by NAT, so the edge dials out. On the hub, a peer
with `transport = "mailbox"` queues requests; the edge's `LinkClient`
long-polls the hub, runs each request against its own API in-process, and
posts the answer back. Edge -> hub stays an ordinary HTTP peer.

    hub: MailboxTransport.request() -> queue -> /link/poll -> edge
    edge: local API call -> /link/respond -> hub -> caller

The queue is in memory (lost on hub restart; callers retry). A durable queue
(SQS, Redis Streams) is another transport kind with the same interface.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from typing import Any

import httpx

from ..auth import Principal, current_principal
from ..config import PeerConfig, UplinkConfig
from .transports import PeerError, PeerTransport, register_transport

log = logging.getLogger("a2a_fleet.net.link")

ONLINE_WINDOW_S = 45  # a node is "linked" while it polls, or if it polled this recently
REQUEST_TIMEOUT_S = 60
MAX_POLL_WAIT_S = 55


@register_transport("mailbox")
class MailboxTransport(PeerTransport):
    def __init__(self, peer: PeerConfig):
        super().__init__(peer)
        # (deadline, envelope): a request whose caller has given up is never handed out
        self._queue: asyncio.Queue[tuple[float, dict[str, Any]]] = asyncio.Queue()
        self._pending: dict[str, asyncio.Future] = {}
        self._last_poll = 0.0
        self._polling = 0  # polls waiting right now; a long poll can outlast ONLINE_WINDOW_S

    def online(self) -> bool:
        return self._polling > 0 or time.time() - self._last_poll < ONLINE_WINDOW_S

    async def request(self, caller, method, path, params=None, json=None):
        name = self.peer.name
        if not self.online():
            raise PeerError(502, f"peer '{name}' is not linked (it has not polled recently)")
        req_id = uuid.uuid4().hex
        fut = self._pending[req_id] = asyncio.get_running_loop().create_future()
        await self._queue.put((time.monotonic() + REQUEST_TIMEOUT_S,
                               {"id": req_id, "caller": caller, "method": method, "path": path,
                                "params": {k: v for k, v in (params or {}).items() if v is not None},
                                "json": json}))
        try:
            status, body = await asyncio.wait_for(fut, REQUEST_TIMEOUT_S)
        except asyncio.TimeoutError:
            raise PeerError(502, f"peer '{name}' did not answer in {REQUEST_TIMEOUT_S}s") from None
        finally:
            self._pending.pop(req_id, None)
        if status >= 400:
            detail = body.get("detail", body) if isinstance(body, dict) else body
            raise PeerError(status, f"[{name}] {detail}")
        return body

    # ---- called by the hub's /link endpoints ----
    async def poll(self, wait_s: float) -> list[dict[str, Any]]:
        self._polling += 1
        self._last_poll = time.time()
        try:
            end = time.monotonic() + min(max(wait_s, 0), MAX_POLL_WAIT_S)
            batch: list[dict[str, Any]] = []
            while True:
                while not self._queue.empty():
                    self._take(self._queue.get_nowait(), batch)
                remaining = end - time.monotonic()
                if batch or remaining <= 0:
                    return batch
                try:
                    self._take(await asyncio.wait_for(self._queue.get(), remaining), batch)
                except asyncio.TimeoutError:
                    return batch
        finally:
            self._polling -= 1
            self._last_poll = time.time()

    def _take(self, item: tuple[float, dict[str, Any]], batch: list[dict[str, Any]]) -> None:
        """Hand out a request only while its caller still waits for the answer; one that
        timed out must not run later, when the edge reconnects."""
        deadline, env = item
        fut = self._pending.get(env["id"])
        if fut is not None and not fut.done() and time.monotonic() < deadline:
            batch.append(env)

    def respond(self, req_id: str, status: int, body: Any) -> bool:
        fut = self._pending.get(req_id)
        if fut is None or fut.done():
            return False  # the caller gave up; nothing to deliver
        fut.set_result((status, body))
        return True


class LinkClient:
    """Edge side: one long-poll loop per uplink."""

    def __init__(self, uplink: UplinkConfig, local_app, http: httpx.AsyncClient | None = None):
        self.uplink = uplink
        self._hub = http or httpx.AsyncClient(timeout=httpx.Timeout(uplink.poll_wait_s + 20, connect=5))
        # Requests from the hub run against this node's own API, below the auth
        # layer; identity is set explicitly from the uplink configuration.
        self._local = httpx.AsyncClient(transport=httpx.ASGITransport(app=local_app), base_url="http://local")
        self._tasks: set[asyncio.Task] = set()
        self.connected = False

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {os.environ.get(self.uplink.token_env, '')}"}

    async def run(self) -> None:
        base, backoff = self.uplink.url.rstrip("/") + "/api/v1/link", 1.0
        while True:
            try:
                r = await self._hub.post(base + "/poll", json={"wait_s": self.uplink.poll_wait_s},
                                         headers=self._headers())
                r.raise_for_status()
                self.connected, backoff = True, 1.0
                for env in r.json()["requests"]:
                    t = asyncio.create_task(self._handle(base, env))
                    self._tasks.add(t)
                    t.add_done_callback(self._tasks.discard)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if self.connected:
                    log.warning("uplink %s lost: %s", self.uplink.name, e)
                self.connected = False
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def _handle(self, base: str, env: dict[str, Any]) -> None:
        reset = current_principal.set(Principal(f"{self.uplink.name}>{env.get('caller', '?')}"[:160],
                                                self.uplink.role))
        try:
            path = str(env.get("path", ""))
            if not path.startswith("/") or path.startswith("/link"):
                status, body = 400, {"detail": "path not allowed over the link"}
            else:
                r = await self._local.request(env["method"], "/api/v1" + path,
                                              params=env.get("params"), json=env.get("json"))
                if r.headers.get("content-type", "").startswith("application/json"):
                    status, body = r.status_code, r.json()
                else:  # files, screenshots: the link carries JSON only
                    status, body = 415, {"detail": "this endpoint returns a file and cannot be reached through "
                                                   "the hub link; open the node directly"}
        except Exception as e:
            status, body = 500, {"detail": f"{type(e).__name__}: {e}"}
        finally:
            current_principal.reset(reset)
        try:
            await self._hub.post(base + "/respond", json={"id": env["id"], "status": status, "body": body},
                                 headers=self._headers())
        except httpx.HTTPError as e:
            log.warning("could not deliver response to %s: %s", self.uplink.name, e)

    async def aclose(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await self._hub.aclose()
        await self._local.aclose()
