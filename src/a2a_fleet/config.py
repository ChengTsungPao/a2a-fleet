"""Configuration: one TOML file per node.

Everything a node needs (identity, bind address, tokens, agents, policy,
memory providers, notifiers, peers) lives in a single file so a machine can be
provisioned by copying one file and setting a few environment variables.
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

DEFAULT_HOME = Path(os.environ.get("FLEET_HOME", Path.home() / ".a2a-fleet"))
DEFAULT_CONFIG = DEFAULT_HOME / "fleet.toml"

Role = Literal["viewer", "operator", "admin"]
Effect = Literal["allow", "deny", "require_approval"]


class TokenConfig(BaseModel):
    name: str
    token_sha256: str
    role: Role = "operator"
    # Only forwarder tokens (issued to peer nodes) may name an original caller.
    forwarder: bool = False


class AuthConfig(BaseModel):
    tokens: list[TokenConfig] = []
    # A requester may not approve their own task unless this is true.
    allow_self_approval: bool = False


class AgentConfig(BaseModel):
    """One runnable agent. `kind` selects the adapter; the rest is adapter options."""

    kind: str
    command: str | None = None
    extra_args: list[str] = []
    argv: list[str] = []  # kind = "command"
    actions: dict[str, list[str]] = {}  # kind = "action": name -> argv
    env: dict[str, str] = {}
    timeout_s: int | None = None


class PolicyRule(BaseModel):
    """First matching rule wins. Empty matcher lists match everything."""

    name: str
    effect: Effect
    agents: list[str] = []
    callers: list[str] = []
    workdirs: list[str] = []  # glob patterns
    instruction_regex: str | None = None


class PolicyConfig(BaseModel):
    default_effect: Effect = "allow"
    approval_ttl_s: int = 3600
    rules: list[PolicyRule] = []


class MemoryProviderConfig(BaseModel):
    """Resolves mem://<namespace>/<key>. `namespace = "*"` is the fallback."""

    namespace: str = "*"
    kind: str = "file"
    root: str | None = None  # kind = "file"
    url: str | None = None  # kind = "http", may contain {namespace} and {key}
    token_env: str | None = None
    max_chars: int = 20000


class NotifierConfig(BaseModel):
    kind: str  # "telegram" | "webhook"
    events: list[str] = ["task.finished", "approval.requested"]
    url: str | None = None
    secret_env: str | None = None
    bot_token_env: str | None = None
    chat_id: str | None = None


class PeerConfig(BaseModel):
    name: str
    url: str
    token_env: str
    transport: str = "http"  # see transports.py


class Config(BaseModel):
    node_name: str
    bind_host: str = "127.0.0.1"
    port: int = 8765
    data_dir: Path = DEFAULT_HOME / "data"
    public_url: str | None = None  # used in notification links

    allowed_workdirs: list[str] = []  # glob patterns; empty = nothing allowed
    default_workdir: str | None = None
    max_concurrent_tasks: int = 2
    default_timeout_s: int = 1800
    summary_max_chars: int = 4000
    retention_days: int = 30

    auth: AuthConfig = AuthConfig()
    agents: dict[str, AgentConfig] = {}
    policy: PolicyConfig = PolicyConfig()
    memory: list[MemoryProviderConfig] = []
    notifiers: dict[str, NotifierConfig] = {}
    default_callbacks: list[str] = []
    peers: list[PeerConfig] = []

    # Modules imported at startup; they register agents, memory providers,
    # notifiers or transports through the public registries.
    plugins: list[str] = []
    extra: dict[str, Any] = Field(default_factory=dict)  # free-form, for plugins

    @model_validator(mode="after")
    def _unique_names(self) -> "Config":
        names = [p.name for p in self.peers] + [self.node_name]
        if len(set(names)) != len(names):
            raise ValueError("node_name and peer names must be unique")
        return self

    def peer(self, name: str) -> PeerConfig | None:
        return next((p for p in self.peers if p.name == name), None)


def config_path(explicit: str | os.PathLike[str] | None = None) -> Path:
    return Path(explicit or os.environ.get("FLEET_CONFIG") or DEFAULT_CONFIG)


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    p = config_path(path)
    with open(p, "rb") as f:
        return Config.model_validate(tomllib.load(f))


def toml_str(s: str) -> str:
    """Quote a string as a TOML basic string."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


INIT_TEMPLATE = """\
# a2a-fleet node configuration. See README.md for every option.
node_name = {node_name}
# Bind to your overlay (ZeroTier / Tailscale) IP, never 0.0.0.0.
bind_host = {bind_host}
port = 8765

# Tasks may only run inside these directories (glob patterns).
allowed_workdirs = [{workdir_glob}]
default_workdir = {workdir}
max_concurrent_tasks = 2
default_timeout_s = 1800

[agents.claude]
kind = "claude"
# extra_args = ["--permission-mode", "acceptEdits"]

[agents.codex]
kind = "codex"

# Whitelisted one-tap actions (the instruction is the action name, never a shell string).
# [agents.action]
# kind = "action"
# [agents.action.actions]
# gpu = ["nvidia-smi"]

[policy]
default_effect = "allow"
approval_ttl_s = 3600

[[policy.rules]]
name = "destructive-needs-approval"
effect = "require_approval"
instruction_regex = "(?i)\\\\b(deploy|production|prod|drop table|force[- ]push|rm -rf|delete)\\\\b"

# [[memory]]
# namespace = "*"
# kind = "file"
# root = "C:/memory"

# [notifiers.phone]
# kind = "telegram"
# bot_token_env = "FLEET_TELEGRAM_TOKEN"
# chat_id = "123456"

# [[peers]]
# name = "win-laptop"
# url = "http://10.147.0.2:8765"
# token_env = "LAPTOP_TOKEN"
"""
