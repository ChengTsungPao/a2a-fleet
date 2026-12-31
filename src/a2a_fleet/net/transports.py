"""Peer transports: how a request reaches another node.

`http` (direct REST over the overlay network) is built in. A transport for
nodes that cannot accept inbound connections (reverse long-poll, MQTT, NATS)
is one class registered under a new kind and selected per peer with
`transport = "<kind>"`; nothing above this layer changes.
"""
from __future__ import annotations

import os
from typing import Any, Callable

import httpx

from ..auth import ON_BEHALF_HEADER
from ..config import PeerConfig
from ..core.errors import FleetError


class PeerError(FleetError):
    """A peer could not be reached (502) or answered with an error (its own status)."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class PeerTransport:
    """Carries one REST-shaped request to a peer and returns the decoded JSON body.

    Raise `PeerError(status, detail)` for failures, using the peer's HTTP status
    when it answered and 502 when it could not be reached.
    """

    def __init__(self, peer: PeerConfig):
        self.peer = peer

    async def request(self, caller: str, method: str, path: str,
                      params: dict[str, Any] | None = None, json: Any = None) -> Any:
        raise NotImplementedError

    async def aclose(self) -> None:
        pass


TRANSPORTS: dict[str, type[PeerTransport]] = {}


def register_transport(kind: str) -> Callable[[type[PeerTransport]], type[PeerTransport]]:
    def deco(cls: type[PeerTransport]) -> type[PeerTransport]:
        TRANSPORTS[kind] = cls
        return cls
    return deco


@register_transport("http")
class HttpTransport(PeerTransport):
    def __init__(self, peer: PeerConfig):
        super().__init__(peer)
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5))

    async def request(self, caller, method, path, params=None, json=None):
        name = self.peer.name
        token = self.peer.token or os.environ.get(self.peer.token_env or "")
        if not token:
            raise PeerError(502, f"no token for peer '{name}': pair with it (`fleet pair`) or set "
                                 f"{self.peer.token_env or 'token_env'}")
        try:
            r = await self._http.request(
                method, self.peer.url.rstrip("/") + "/api/v1" + path,
                params={k: v for k, v in (params or {}).items() if v is not None}, json=json,
                headers={"Authorization": f"Bearer {token}", ON_BEHALF_HEADER: caller})
        except httpx.HTTPError as e:
            raise PeerError(502, f"peer '{name}' unreachable: {type(e).__name__}") from e
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise PeerError(r.status_code, f"[{name}] {detail}")
        try:
            return r.json()
        except ValueError as e:
            raise PeerError(502, f"peer '{name}' did not answer like a fleet node; check its address") from e

    async def aclose(self) -> None:
        await self._http.aclose()
