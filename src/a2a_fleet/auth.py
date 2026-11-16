"""Bearer-token authentication with role-derived scopes.

Tokens are stored only as SHA-256 hashes. Every REST and MCP request passes
through `AuthMiddleware`, which publishes the caller in a context variable so
both transports see the same identity.
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass

from .config import AuthConfig, TokenConfig

SCOPES: dict[str, frozenset[str]] = {
    "viewer": frozenset({"read"}),
    "operator": frozenset({"read", "run", "control"}),
    "admin": frozenset({"read", "run", "control", "approve", "admin"}),
}

ON_BEHALF_HEADER = "x-fleet-on-behalf-of"
_NOT_A_NAME = re.compile(r"[^\w.@-]+")


def behalf_name(value: str) -> str:
    """The on-behalf-of name a forwarder sent, reduced to letters, digits, '_', '.',
    '@' and '-' (at most 80). A forwarder adds exactly one hop: '>' and control
    characters become '_', so it cannot claim a longer chain such as "x>admin"."""
    return _NOT_A_NAME.sub("_", value)[:80] or "_"


@dataclass(frozen=True)
class Principal:
    name: str
    role: str

    @property
    def scopes(self) -> frozenset[str]:
        return SCOPES[self.role]

    def require(self, scope: str) -> None:
        if scope not in self.scopes:
            raise PermissionError(f"token '{self.name}' (role {self.role}) lacks scope '{scope}'")


def originator(name: str) -> str:
    """Who a request really came from: the last hop of "node>...>originator"."""
    return name.rsplit(">", 1)[-1]


current_principal: contextvars.ContextVar[Principal | None] = contextvars.ContextVar(
    "current_principal", default=None
)


def caller() -> Principal:
    p = current_principal.get()
    if p is None:
        raise PermissionError("unauthenticated")
    return p


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return "flt_" + secrets.token_urlsafe(32)


class Authenticator:
    def __init__(self, cfg: AuthConfig):
        self._tokens: list[tuple[str, Principal]] = []
        self._forwarders: set[str] = set()
        for t in cfg.tokens:
            self.add(t)

    def add(self, t: TokenConfig) -> None:
        """Start accepting a token (replacing any token of the same name)."""
        self.remove(t.name)
        self._tokens.append((t.token_sha256.lower(), Principal(t.name, t.role)))
        if t.forwarder:
            self._forwarders.add(t.name)

    def remove(self, name: str) -> None:
        self._tokens = [(h, p) for h, p in self._tokens if p.name != name]
        self._forwarders.discard(name)

    def names(self) -> set[str]:
        return {p.name for _, p in self._tokens}

    def is_forwarder(self, principal: Principal) -> bool:
        return principal.name in self._forwarders

    def verify(self, token: str) -> Principal | None:
        h = hash_token(token)
        found = None
        for stored, principal in self._tokens:  # no early exit: constant-time over the list
            if hmac.compare_digest(stored, h):
                found = principal
        return found


class AuthMiddleware:
    """Pure ASGI middleware guarding the given path prefixes."""

    def __init__(self, app, authenticator: Authenticator, protected: tuple[str, ...] = ("/api/", "/mcp")):
        self.app, self.auth, self.protected = app, authenticator, protected

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(self.protected):
            return await self.app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        kind, _, token = headers.get("authorization", "").partition(" ")
        principal = self.auth.verify(token.strip()) if kind.lower() == "bearer" and token else None
        if principal is None:
            body = json.dumps({"detail": "missing or invalid bearer token"}).encode()
            await send({"type": "http.response.start", "status": 401, "headers": [
                (b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
            return await send({"type": "http.response.body", "body": body})
        # A peer node forwarding a request names the original caller for the audit trail.
        # Ordinary tokens cannot do this, so nobody can rename themselves.
        behalf = headers.get(ON_BEHALF_HEADER)
        if behalf and self.auth.is_forwarder(principal):
            principal = Principal(f"{principal.name}>{behalf_name(behalf)}", principal.role)
        reset = current_principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(reset)
