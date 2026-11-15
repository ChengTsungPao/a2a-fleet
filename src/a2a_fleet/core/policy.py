"""Governance: decide whether a delegation is allowed, denied, or needs a human."""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..config import Config, Effect
from ..models import DelegationPacket


class PolicyError(Exception):
    """The request can never run on this node (bad agent, workdir outside the allowlist)."""


@dataclass(frozen=True)
class Decision:
    effect: Effect
    rule: str  # rule name, or "default"


def _norm(path: str) -> str:
    return os.path.normcase(str(Path(path).resolve())).replace("\\", "/")


def _glob_match(path: str, patterns: list[str]) -> bool:
    p = _norm(path)
    for pat in patterns:  # patterns are absolute; "C:/Project/**" covers the dir and everything below
        norm_pat = os.path.normcase(pat).replace("\\", "/")
        if fnmatch.fnmatchcase(p, norm_pat) or fnmatch.fnmatchcase(p + "/", norm_pat):
            return True
    return False


class PolicyEngine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._compiled = {
            r.name: re.compile(r.instruction_regex) for r in cfg.policy.rules if r.instruction_regex
        }

    def resolve_workdir(self, packet: DelegationPacket) -> str:
        """Hard constraints, independent of rules. Returns the absolute workdir."""
        if packet.agent not in self.cfg.agents:
            raise PolicyError(f"unknown agent '{packet.agent}'; available: {sorted(self.cfg.agents)}")
        workdir = packet.workdir or self.cfg.default_workdir
        if not workdir:
            raise PolicyError("no workdir given and no default_workdir configured")
        if not Path(workdir).is_dir():
            raise PolicyError(f"workdir does not exist on this node: {workdir}")
        if not _glob_match(workdir, self.cfg.allowed_workdirs):
            raise PolicyError(f"workdir is outside allowed_workdirs: {workdir}")
        return str(Path(workdir).resolve())

    def evaluate(self, packet: DelegationPacket, caller: str, workdir: str) -> Decision:
        # A forwarded caller reads "node>...>originator". A rule naming any hop applies:
        # "phone" matches the phone whether it called directly or through the desktop.
        hops = {caller, *caller.split(">")}
        for r in self.cfg.policy.rules:
            if r.agents and packet.agent not in r.agents:
                continue
            if r.callers and hops.isdisjoint(r.callers):
                continue
            if r.workdirs and not _glob_match(workdir, r.workdirs):
                continue
            rx = self._compiled.get(r.name)
            if rx and not rx.search(packet.instruction):
                continue
            return Decision(r.effect, r.name)
        return Decision(self.cfg.policy.default_effect, "default")
