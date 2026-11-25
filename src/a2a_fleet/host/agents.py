"""The agent CLIs fleet can run, whether each is on this computer, and their official installers."""
from __future__ import annotations

import sys
from pathlib import Path

from .. import state
from ..agents import resolve_command

# agent kind -> the CLI fleet runs for it
AGENT_COMMANDS = {"claude": "claude", "codex": "codex", "antigravity": "agy"}

# The vendors' own install scripts (no Node.js needed), from their install pages:
#   https://code.claude.com/docs/en/setup
#   https://github.com/openai/codex
#   https://antigravity.google/docs/getting-started?tab=cli
INSTALL_SCRIPTS = {
    "claude": ("https://claude.ai/install.ps1", "curl -fsSL https://claude.ai/install.sh | bash"),
    "codex": ("https://chatgpt.com/codex/install.ps1", "curl -fsSL https://chatgpt.com/codex/install.sh | sh"),
    "antigravity": ("https://antigravity.google/cli/install.ps1", "curl -fsSL https://antigravity.google/cli/install.sh | bash"),
}


def installed_agents() -> list[str]:
    """Agent kinds whose CLI is on this computer (on PATH or in its installer's folder)."""
    return [kind for kind, command in AGENT_COMMANDS.items() if resolve_command(command)]


def install_command(kind: str, platform: str = sys.platform) -> list[str]:
    """The command line that installs one agent CLI. Fixed per kind: never built from a request."""
    windows, unix = INSTALL_SCRIPTS[kind]
    if platform == "win32":
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"irm {windows} | iex"]
    return ["sh", "-c", unix]


def status(configured: set[str]) -> list[dict]:
    """Each agent kind: is its CLI here, where, and does this node offer it (has an [agents] entry)."""
    out = []
    for kind, command in AGENT_COMMANDS.items():
        found = resolve_command(command)
        out.append({"kind": kind, "command": command, "installed": found is not None,
                    "path": found[-1] if found else None, "configured": kind in configured,
                    "install": install_command(kind)[-1]})
    return out


def remember(state_file: Path, kind: str) -> None:
    """Keep offering this agent after a restart (managed.toml; fleet.toml is never rewritten)."""
    state.enable_agent(state_file, kind)
