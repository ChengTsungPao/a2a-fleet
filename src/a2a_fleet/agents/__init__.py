"""Agent adapters: how a configured agent becomes a subprocess and a result.

To support a new CLI agent, subclass `AgentAdapter`, decorate it with
`@register("kind")`, and reference the kind from `[agents.<name>]` in the
config. Code outside this package does the same from a module listed in
`plugins`.
"""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import AgentConfig
from ..models import Task


@dataclass
class Invocation:
    argv: list[str]
    stdin: str | None = None  # prompts travel on stdin: no shell quoting, any language
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class AgentResult:
    ok: bool
    summary: str
    session_id: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    # Model cost of this run in USD, taken from the agent's own output. None when
    # the agent does not report one; such tasks are metered by time only.
    cost_usd: float | None = None


class AgentAdapter:
    def __init__(self, name: str, cfg: AgentConfig):
        self.name, self.cfg = name, cfg

    def build(self, task: Task, prompt: str) -> Invocation:
        raise NotImplementedError

    def parse(self, stdout: Path, stderr: Path, exit_code: int) -> AgentResult:
        """Default: success by exit code, summary is the tail of the output."""
        text = tail(stdout if stdout.stat().st_size else stderr)
        return AgentResult(ok=exit_code == 0, summary=text)

    def available(self) -> bool:
        """Whether the underlying executable can be found on this node."""
        return True


REGISTRY: dict[str, type[AgentAdapter]] = {}


def register(kind: str) -> Callable[[type[AgentAdapter]], type[AgentAdapter]]:
    def deco(cls: type[AgentAdapter]) -> type[AgentAdapter]:
        REGISTRY[kind] = cls
        return cls
    return deco


def load_adapters(agents: dict[str, AgentConfig]) -> dict[str, AgentAdapter]:
    from . import builtin  # noqa: F401  (registers the built-in kinds)

    out = {}
    for name, cfg in agents.items():
        if cfg.kind not in REGISTRY:
            raise ValueError(f"agent '{name}': unknown kind '{cfg.kind}' (known: {sorted(REGISTRY)})")
        out[name] = REGISTRY[cfg.kind](name, cfg)
    return out


def tail(path: Path, max_bytes: int = 16000) -> str:
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - max_bytes))
        return f.read().decode("utf-8", errors="replace").strip()


def known_locations(command: str) -> list[Path]:
    """Where an agent CLI's own installer puts it. A terminal opened before the install, and so
    a node started from it, does not have that folder on PATH yet."""
    home = Path.home()
    if sys.platform != "win32":
        return {"claude": [home / ".local" / "bin" / "claude"]}.get(command, [])
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    return {"agy": [local / "agy" / "bin" / "agy.exe"],
            "claude": [home / ".local" / "bin" / "claude.exe"],
            "codex": [local / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"]}.get(command, [])


def resolve_command(command: str) -> list[str] | None:
    """Find an executable for non-interactive use.

    On Windows, npm-installed CLIs are `.cmd` shims that CreateProcess cannot
    start directly, so they are launched through cmd.exe. Arguments we pass are
    fixed flags; user text never appears on the command line.
    """
    path = shutil.which(command) or next((str(p) for p in known_locations(command) if p.is_file()), None)
    if path is None:
        return None
    if sys.platform == "win32" and path.lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/d", "/c", path]
    return [path]
