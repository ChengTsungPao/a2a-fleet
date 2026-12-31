"""Pairing: two machines exchange tokens with a short code, no files to copy.

    machine A (already running)          machine B (new)
    fleet pair            -> code 482-913
                                         fleet pair 482-913
                                           finds A on the ZeroTier subnet
                                           POST A/pair/claim {code, my name, my port, a token for A}
    checks the code, saves B as a peer,
    answers with a token for B        ->   saves A as a peer

Both sides start using the new peer at once and remember it in managed.toml.

Safety: the code is six digits, valid for ten minutes and usable once. An
address that guesses wrong five times is locked out of the window; twenty wrong
guesses in all close it. A joining machine cannot take a name that is already
a token or a peer here (re-pairing the same peer is fine). The exchange is plain HTTP, so pair
over an encrypted overlay (ZeroTier), not over the open internet. Pairing
through a cloud hub is not supported yet.
"""
from __future__ import annotations

import hmac
import re
import secrets
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from .. import __version__, state
from ..auth import Authenticator, Principal, hash_token, new_token
from ..config import Config, PeerConfig, Role, TokenConfig
from ..core.errors import Conflict, FleetError, Refused
from . import discovery
from .fleet import Fleet

CODE_TTL_S = 600
MAX_ATTEMPTS = 5  # wrong codes from one address before that address is locked out
MAX_TOTAL_ATTEMPTS = 20  # wrong codes from anywhere before the window closes
DETAIL_LIMIT = 200
_NAME = re.compile(r"[\w.-]{1,64}\Z")  # \Z, not $: $ also accepts a final line break


class ClaimBody(BaseModel):
    code: str = Field(..., min_length=6, max_length=16)
    node: str = Field(..., min_length=1, max_length=64)
    port: int = Field(..., ge=1, le=65535)
    token: str = Field(..., min_length=16, max_length=200)


class PairingError(FleetError):
    """The pairing request was refused (wrong or expired code, bad name)."""

    status = 403


class _Window(BaseModel):
    code: str
    role: Role
    expires_at: float
    attempts: dict[str, int] = {}  # wrong codes per source address
    total: int = 0


class PairingManager:
    def __init__(self, cfg: Config, fleet: Fleet, authenticator: Authenticator):
        self.cfg, self.fleet, self.auth = cfg, fleet, authenticator
        self.store = fleet.local.store
        self._state_file: Path | None = cfg.state_file
        self._state = state.load(self._state_file) if self._state_file else state.ManagedState()
        self._window: _Window | None = None
        self.last_paired: str | None = None

    # ---- what this node tells anyone who asks ----
    def hello(self) -> dict[str, Any]:
        return {"fleet": True, "node": self.cfg.node_name, "version": __version__,
                "pairing_open": self._open_window() is not None}

    def _open_window(self) -> _Window | None:
        if self._window and self._window.expires_at < time.time():
            self._window = None
        return self._window

    # ---- side A: accept a new machine ----
    def open(self, caller: Principal, role: Role = "operator") -> dict[str, Any]:
        caller.require("admin")
        digits = f"{secrets.randbelow(10**6):06d}"
        self._window = _Window(code=digits, role=role, expires_at=time.time() + CODE_TTL_S)
        self.last_paired = None
        self.store.audit(caller.name, "pair.opened", None, role=role)
        return {"code": f"{digits[:3]}-{digits[3:]}", "expires_at": self._window.expires_at, "role": role}

    def status(self, caller: Principal) -> dict[str, Any]:
        caller.require("admin")
        w = self._open_window()
        return {"open": w is not None, "expires_at": w.expires_at if w else None, "last_paired": self.last_paired}

    def claim(self, body: ClaimBody, client_host: str) -> dict[str, Any]:
        """Called by the joining machine, without a token: the code is the credential."""
        w = self._open_window()
        if w is None:
            raise PairingError("pairing is not open on this machine; run `fleet pair` here first")
        if w.attempts.get(client_host, 0) >= MAX_ATTEMPTS:
            raise PairingError("too many wrong pairing codes from this address; open a new code with `fleet pair`")
        if not hmac.compare_digest(re.sub(r"\D", "", body.code), w.code):
            w.attempts[client_host] = w.attempts.get(client_host, 0) + 1
            w.total += 1
            if w.total >= MAX_TOTAL_ATTEMPTS:
                self._window = None
                self.store.audit("system", "pair.locked", None, reason="too many wrong codes", host=client_host)
            elif w.attempts[client_host] == MAX_ATTEMPTS:
                self.store.audit("system", "pair.locked", None, reason="too many wrong codes from this address",
                                 host=client_host)
            raise PairingError("wrong pairing code")
        self._check_name(body.node)
        self._check_free(body.node)
        self._window = None  # single use
        token = self._adopt(PeerConfig(name=body.node, url=f"http://{client_host}:{body.port}", token=body.token),
                            role=w.role)
        self.last_paired = body.node
        self.store.audit("system", "pair.accepted", None, peer=body.node, url=f"http://{client_host}:{body.port}",
                         role=w.role)
        return {"node": self.cfg.node_name, "token": token, "role": w.role}

    async def discover(self, caller: Principal, subnets: list[str] | None = None,
                       ports: list[int] | None = None) -> dict[str, Any]:
        """Fleet nodes on this machine's ZeroTier subnet (or the given subnets), marked self / paired."""
        caller.require("admin")
        found = await discovery.scan(subnets, ports or [self.cfg.port])
        known = {p.name for p in self.fleet.cfg.peers}
        return {"networks": [{"interface": n.interface, "address": n.address, "subnet": str(n.network)}
                             for n in discovery.overlay_networks()],
                "nodes": [{**f, "self": f["node"] == self.cfg.node_name, "paired": f["node"] in known} for f in found]}

    # ---- side B: join a machine that showed a code ----
    async def join(self, caller: Principal, url: str, code: str, role: Role = "operator") -> dict[str, Any]:
        caller.require("admin")
        url = url.rstrip("/")
        async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as http:
            try:
                hello = (await http.get(url + "/pair/hello")).json()
            except (httpx.HTTPError, ValueError) as e:
                raise PairingError(f"no fleet node answered at {url}") from e
            their_name = hello.get("node")
            if not hello.get("fleet") or not their_name:
                raise PairingError(f"{url} is not a fleet node")
            self._check_name(their_name)
            self._check_free(their_name)
            previous = next((t for t in self._state.tokens if t.name == their_name), None)  # re-pairing
            token_for_them = self._issue(their_name, role, forwarder=True)
            try:
                r = await http.post(url + "/pair/claim", json={
                    "code": code, "node": self.cfg.node_name, "port": self.cfg.port, "token": token_for_them})
            except httpx.HTTPError as e:
                self._restore(their_name, previous)
                raise PairingError(f"{their_name} stopped answering during pairing") from e
        if r.status_code != 200:
            self._restore(their_name, previous)
            raise PairingError(f"{their_name} refused: {_detail(r)}")
        self._set_peer(PeerConfig(name=their_name, url=url, token=r.json()["token"]))
        self._persist()
        self.last_paired = their_name
        self.store.audit(caller.name, "pair.joined", None, peer=their_name, url=url)
        return {"node": their_name, "url": url}

    def unpair(self, caller: Principal, name: str) -> None:
        caller.require("admin")
        if not any(p.name == name for p in self._state.peers):
            raise Conflict(f"'{name}' was not paired by this node (peers written in fleet.toml are removed there)")
        self._state.peers = [p for p in self._state.peers if p.name != name]
        self.fleet.remove_peer(name)
        self._revoke(name)
        self._persist()
        self.store.audit(caller.name, "pair.removed", None, peer=name)

    # ---- tokens for local harnesses (`fleet connect`) ----
    def issue_token(self, caller: Principal, name: str, role: Role = "operator") -> str:
        caller.require("admin")
        if not _NAME.match(name):
            raise Refused("token names may contain letters, digits, '.', '_' and '-'")
        token = self._issue(name, role, forwarder=False)
        self._persist()
        self.store.audit(caller.name, "token.issued", None, token=name, role=role)
        return token

    # ---- internals ----
    def _check_name(self, name: str) -> None:
        if not _NAME.match(name) or name == "auto":
            raise PairingError(f"'{name}' is not a usable node name")
        if name == self.cfg.node_name:
            raise PairingError(f"both machines are called '{name}'; give one a different node_name")

    def _check_free(self, name: str) -> None:
        """A joining machine picks its own name: it must not take over a token or
        peer that already exists here, or it would replace (revoke) that token.
        Re-pairing a machine this node paired before is allowed."""
        managed = [t for t in self._state.tokens if t.name == name]
        paired_before = any(p.name == name for p in self._state.peers) and all(t.forwarder for t in managed)
        if paired_before and (managed or name not in self.auth.names()):
            return  # the only token of that name (if any) is the one pairing gave it
        if name in self.auth.names() or any(p.name == name for p in self.fleet.cfg.peers):
            raise PairingError(f"the name '{name}' is already used by a token or peer on this machine; "
                               "give the other machine a different node_name")

    def _restore(self, name: str, previous: TokenConfig | None) -> None:
        """Undo a token issued for a pairing that failed, keeping an earlier working pairing."""
        self._revoke(name)
        if previous is not None:
            self._state.tokens.append(previous)
            self.auth.add(previous)

    def _issue(self, name: str, role: Role, forwarder: bool) -> str:
        token = new_token()
        entry = TokenConfig(name=name, role=role, token_sha256=hash_token(token), forwarder=forwarder)
        self._state.tokens = [t for t in self._state.tokens if t.name != name] + [entry]
        self.auth.add(entry)
        return token

    def _revoke(self, name: str) -> None:
        self._state.tokens = [t for t in self._state.tokens if t.name != name]
        self.auth.remove(name)

    def _set_peer(self, peer: PeerConfig) -> None:
        self._state.peers = [p for p in self._state.peers if p.name != peer.name] + [peer]
        self.fleet.add_peer(peer)

    def _adopt(self, peer: PeerConfig, role: Role) -> str:
        """Save the other machine as a peer and return the token it should use here."""
        self._set_peer(peer)
        token = self._issue(peer.name, role, forwarder=True)
        self._persist()
        return token

    def _persist(self) -> None:
        if self._state_file:
            state.save(self._state_file, self._state)


def _detail(r: httpx.Response) -> str:
    """Why the other machine refused: its JSON `detail` only, never the raw body."""
    try:
        body = r.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    return str(detail)[:DETAIL_LIMIT] if detail else f"HTTP {r.status_code}"
