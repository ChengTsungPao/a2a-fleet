"""Configuration: one TOML file per node.

Everything a node needs (identity, bind address, tokens, agents, policy,
memory providers, notifiers, peers) lives in a single file so a machine can be
provisioned by copying one file and setting a few environment variables.
"""
from __future__ import annotations

import json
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
    enabled: bool = True  # set false to keep the block but stop using it
    kind: str = "file"  # "file" | "http" | "memory-hub" | a plugin kind
    root: str | None = None  # kind = "file"
    url: str | None = None  # kind = "http", may contain {namespace} and {key}
    token_env: str | None = None
    max_chars: int = 20000
    options: dict[str, str] = {}  # provider-specific settings (memory-hub: team_id, user_id)


class NotifierConfig(BaseModel):
    kind: str  # "webhook", or a chat platform: "telegram" | "line" | "slack" | "discord"
    events: list[str] = ["task.finished", "approval.requested"]
    url: str | None = None
    secret_env: str | None = None
    bot_token_env: str | None = None
    chat_id: str | None = None
    # Chat bots (see bots/): put Approve / Reject buttons on approval requests ...
    approve: bool = False
    # ... and accept decisions only from these sender ids (default: the chat_id itself).
    allow: list[str] = []


class PeerConfig(BaseModel):
    name: str
    url: str = ""  # not needed for transport = "mailbox"
    token_env: str = ""  # environment variable holding this node's token on the peer
    token: str | None = None  # set by pairing (managed.toml); prefer token_env in fleet.toml
    transport: str = "http"  # "http" | "mailbox" | a plugin kind; see transports.py


class UplinkConfig(BaseModel):
    """An outbound link to a hub (typically the cloud node).

    This node dials out and long-polls the hub for work, so it needs no open
    port and works behind NAT. The hub lists this node as a peer with
    `transport = "mailbox"`.
    """

    name: str  # the hub's node name
    url: str
    token_env: str  # this node's token on the hub (token name = this node's name)
    role: Role = "operator"  # ceiling for requests arriving through the hub
    poll_wait_s: int = 25


class CloudConfig(BaseModel):
    """Reserved for cloud nodes. Nothing here changes behaviour yet; it is
    reported in node info so the UI can show where and how the hub runs."""

    provider: str = "aws"
    region: str | None = None
    tier: int = 1  # see ARCHITECTURE.md §7.4: deployment tiers


class Quota(BaseModel):
    """Upper bounds for one caller within the pool's time window. Unset means unlimited."""

    tasks: int | None = Field(None, ge=0)
    run_minutes: float | None = Field(None, ge=0)
    cost_usd: float | None = Field(None, ge=0)


class PoolConfig(BaseModel):
    """Sharing this node with other people (see docs/POOL.md). Empty means no limits."""

    window_days: float = Field(1, gt=0)
    # caller name -> quota; "*" applies to every caller without an entry of its own.
    # A caller is judged by its originator: "desktop>phone" counts against "phone".
    quotas: dict[str, Quota] = {}


class StoreConfig(BaseModel):
    """Where tasks, conversations and the audit chain are kept (see core/store.py)."""

    kind: str = "sqlite"  # "sqlite" (a file in data_dir) | a plugin kind


class Config(BaseModel):
    node_name: str
    node_kind: Literal["edge", "cloud"] = "edge"
    labels: list[str] = []  # advertised for automatic placement, e.g. ["gpu", "office-lan"]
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
    uplinks: list[UplinkConfig] = []
    pool: PoolConfig = PoolConfig()
    cloud: CloudConfig | None = None
    store: StoreConfig = StoreConfig()
    # Phone control of this computer. Kept as plain data: pc_remote is a separate
    # package, which validates this table when the app mounts it (see app.py).
    remote: dict[str, Any] = Field(default_factory=dict)
    # How long a conversation keeps retrying a participant whose node is offline.
    conversation_node_wait_s: int = 3600

    # Modules imported at startup (see plugins.py). Importing one registers its
    # agents, memory providers, notifiers or transports; its `setup(ctx)`, if it
    # has one, attaches it to the running node.
    plugins: list[str] = []
    # module name -> that plugin's own settings, handed to its setup as ctx.settings
    plugin_settings: dict[str, dict[str, Any]] = {}
    # Where pairing stores what it learns (managed.toml beside the config). Set by
    # load_config; None means "keep it in memory only" (tests, embedded use).
    state_file: Path | None = Field(None, exclude=True)

    @model_validator(mode="after")
    def _unique_names(self) -> "Config":
        names = [p.name for p in self.peers] + [self.node_name]
        if len(set(names)) != len(names):
            raise ValueError("node_name and peer names must be unique")
        if "auto" in names:
            raise ValueError("'auto' is reserved and cannot be a node name")
        for up in self.uplinks:  # an uplink is also a normal peer for outbound requests
            if self.peer(up.name) is None:
                self.peers.append(PeerConfig(name=up.name, url=up.url, token_env=up.token_env))
        return self

    def peer(self, name: str) -> PeerConfig | None:
        return next((p for p in self.peers if p.name == name), None)


def config_path(explicit: str | os.PathLike[str] | None = None) -> Path:
    return Path(explicit or os.environ.get("FLEET_CONFIG") or DEFAULT_CONFIG)


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Read fleet.toml and merge in what pairing and Settings added (managed.toml)."""
    from . import state  # late import: state builds on the models above

    p = config_path(path)
    with open(p, "rb") as f:
        cfg = Config.model_validate(tomllib.load(f))
    cfg.state_file = p.parent / state.MANAGED_FILE
    managed = state.load(cfg.state_file)
    # fleet.toml wins when both define the same name.
    cfg.auth.tokens += [t for t in managed.tokens if all(t.name != x.name for x in cfg.auth.tokens)]
    cfg.peers += [m for m in managed.peers if cfg.peer(m.name) is None and m.name != cfg.node_name]
    kinds = {ac.kind for ac in cfg.agents.values()}  # an agent of that kind in fleet.toml already offers it
    cfg.agents.update({n: ac for n, ac in state.managed_agents(managed).items() if n not in cfg.agents and ac.kind not in kinds})
    return cfg


def toml_str(s: str) -> str:
    """Quote a string as a TOML basic string."""
    return json.dumps(s, ensure_ascii=False).replace("\x7f", "\\u007f")  # TOML's escapes are JSON's, plus DEL


# Written after bind_host by a setup that found no ZeroTier. Without it, 127.0.0.1 is the
# owner's choice and nothing may open the node to other computers on its own.
UNTIL_ZEROTIER = "  # until ZeroTier is set up"

INIT_TEMPLATE = """\
# a2a-fleet node configuration. See docs/CONFIG.md for every option.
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

# [agents.antigravity]
# kind = "antigravity"
# extra_args = ["--mode", "accept-edits"]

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

# Memory references (mem://namespace/key) are off until you add a [[memory]] block.
# [[memory]]
# namespace = "*"
# kind = "file"
# root = "C:/memory"

# personal-memory-hub wiki pages (mem://<wiki>/<page>). Off by default.
# [[memory]]
# namespace = "*"
# kind = "memory-hub"
# enabled = true
# [memory.options]
# team_id = "team-..."
# user_id = "usr-..."

# [notifiers.phone]
# kind = "telegram"
# bot_token_env = "FLEET_TELEGRAM_TOKEN"
# chat_id = "123456"

# [[peers]]
# name = "win-laptop"
# url = "http://10.147.0.2:8765"
# token_env = "LAPTOP_TOKEN"

# Phone control of this computer (served at /remote/). Status is read-only;
# add features to allow more: actions, clipboard, files, screenshot, media, power.
[remote]
enabled = true
features = ["status"]
# file_roots = ["C:/Users/me/Documents"]
# inbox_dir = "C:/Users/me/Downloads/from-phone"
# power = ["lock", "sleep"]
# [remote.actions]
# gpu = ["nvidia-smi"]
"""
