"""Machine-managed state: what pairing, `fleet connect` and the Settings page create.

`fleet.toml` is yours to edit; this module never rewrites it. Tokens issued to
other machines and the peers learned through pairing live in `managed.toml`
beside it, and are merged into the configuration when it is loaded.

The file holds the tokens this node uses to call its peers, so it is created
readable by the owner only.
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel

from .config import AgentConfig, PeerConfig, TokenConfig, toml_str

MANAGED_FILE = "managed.toml"
ADMIN_TOKEN_FILE = "admin.token"


class ManagedState(BaseModel):
    tokens: list[TokenConfig] = []
    peers: list[PeerConfig] = []
    agents: list[str] = []  # agent kinds switched on from Settings (after installing their CLI)


def load(path: Path) -> ManagedState:
    if not path.is_file():
        return ManagedState()
    with open(path, "rb") as f:
        return ManagedState.model_validate(tomllib.load(f))


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if os.name == "nt":
        tmp.write_text(text, encoding="utf-8")  # Windows: the file inherits the profile folder's ACL
    else:
        # Created owner-only, so it is never readable by others, not even before a chmod.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)  # a leftover .tmp from an older version keeps its old mode
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written file


def save(path: Path, state: ManagedState) -> None:
    lines = ["# Written by a2a-fleet (pairing, `fleet connect`, Settings). Edit fleet.toml instead of this file.\n"
             + (f"agents = [{', '.join(map(toml_str, state.agents))}]\n" if state.agents else "")]
    for t in state.tokens:
        lines.append(f"[[tokens]]\nname = {toml_str(t.name)}\nrole = {toml_str(t.role)}\n"
                     f"token_sha256 = {toml_str(t.token_sha256)}\n" + ("forwarder = true\n" if t.forwarder else ""))
    for p in state.peers:
        lines.append(f"[[peers]]\nname = {toml_str(p.name)}\nurl = {toml_str(p.url)}\n"
                     f"transport = {toml_str(p.transport)}\n" + (f"token = {toml_str(p.token)}\n" if p.token else "")
                     + (f"token_env = {toml_str(p.token_env)}\n" if p.token_env else ""))
    _write_private(path, "\n".join(lines))


def save_admin_token(config_file: Path, token: str) -> Path:
    """Keep this machine's admin token where the local CLI can find it."""
    path = config_file.parent / ADMIN_TOKEN_FILE
    _write_private(path, token + "\n")
    return path


def read_admin_token(config_file: Path) -> str | None:
    path = config_file.parent / ADMIN_TOKEN_FILE
    return path.read_text(encoding="utf-8").strip() if path.is_file() else None


def enable_agent(path: Path, kind: str) -> None:
    """Offer an agent kind on this node from now on (its CLI was just installed)."""
    managed = load(path)
    if kind not in managed.agents:
        managed.agents.append(kind)
        save(path, managed)


def managed_agents(state: ManagedState) -> dict[str, AgentConfig]:
    """The agents managed.toml switches on, each with the defaults for its kind."""
    return {kind: AgentConfig(kind=kind) for kind in state.agents}
