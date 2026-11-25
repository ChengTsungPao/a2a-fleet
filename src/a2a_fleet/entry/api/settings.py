"""Settings: what is installed on each computer (ZeroTier first, then the agent CLIs), and
installing it on this one.

Reading works for any node (`?node=`). Installing and joining act only on the node that
receives the request and need its admin token: a peer is called with the operator token it
issued at pairing, so one machine never installs software on another. To install on another
computer, open that computer's own page (before it is on ZeroTier: http://127.0.0.1:<port>
on that computer).
"""
from __future__ import annotations

import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from ... import __version__
from ...auth import caller
from ...core.errors import Conflict, Refused
from ...host import agents as host_agents
from ...host import zerotier
from ...host.jobs import Jobs
from ...net.fleet import Fleet

INSTALLABLE = ("zerotier", *host_agents.AGENT_COMMANDS)


class InstallBody(BaseModel):
    what: str


class JoinBody(BaseModel):
    network: str


def routes(r: APIRouter, fleet: Fleet) -> None:
    cfg, service = fleet.cfg, fleet.local
    jobs = Jobs(Path(cfg.data_dir) / "setup")

    def here(node: str | None) -> None:
        if not fleet.is_local(node):
            raise Refused(f"installing acts on the computer you are signed in to; open {node}'s own page to change it")

    def local_settings() -> dict[str, Any]:
        configured = {ac.kind for ac in service.cfg.agents.values()}
        return {
            "node": {"name": cfg.node_name, "version": __version__, "platform": platform.system(),
                     "hostname": platform.node(), "bind_host": cfg.bind_host, "port": cfg.port,
                     "url": cfg.public_url or f"http://{cfg.bind_host}:{cfg.port}",
                     "on_overlay": cfg.bind_host not in ("127.0.0.1", "localhost")},
            "zerotier": zerotier.status(),
            "agents": host_agents.status(configured),
            "jobs": jobs.all(),
        }

    @r.get("/settings")
    async def get_settings(node: str | None = None) -> dict[str, Any]:
        """ZeroTier, agent CLIs and running installs on a node."""
        p = caller()
        p.require("read")
        if fleet.is_local(node):
            return local_settings()
        return await fleet.forward(node, p, "GET", "/settings")

    @r.post("/settings/install")
    async def install(body: InstallBody, node: str | None = None) -> dict[str, Any]:
        """Run the official installer of ZeroTier or an agent CLI on this computer, in the background.
        ZeroTier needs administrator rights: Windows shows its permission prompt on this computer."""
        p = caller()
        p.require("admin")
        here(node)
        if body.what not in INSTALLABLE:
            raise Refused(f"can install {', '.join(INSTALLABLE)}; not '{body.what}'")
        if body.what == "zerotier":
            workdir = Path(cfg.data_dir) / "setup"
            workdir.mkdir(parents=True, exist_ok=True)
            steps, done = zerotier.install_steps(platform.system(), workdir, bool(shutil.which("brew"))), None
        else:
            kind = body.what
            steps = [host_agents.install_command(kind, sys.platform)]

            def done() -> None:  # the CLI is here now: offer it on this node without a restart
                if kind in host_agents.installed_agents():
                    host_agents.remember(cfg.state_file, kind)
                    service.add_agent(kind)
        try:
            job = jobs.start(body.what, steps, done)
        except RuntimeError as e:
            raise Conflict(str(e)) from e
        service.store.audit(p.name, "settings.install", what=body.what)
        return job

    @r.post("/settings/agents/{kind}/enable")
    async def enable_agent(kind: str, node: str | None = None) -> dict[str, Any]:
        """Offer an agent whose CLI is installed but which this node does not offer yet."""
        p = caller()
        p.require("admin")
        here(node)
        if kind not in host_agents.installed_agents():
            raise Refused(f"the {kind} CLI is not installed on this computer")
        host_agents.remember(cfg.state_file, kind)
        service.add_agent(kind)
        service.store.audit(p.name, "settings.agent_enabled", agent=kind)
        return local_settings()

    @r.post("/settings/zerotier/join")
    async def join(body: JoinBody, node: str | None = None) -> dict[str, Any]:
        """Join a ZeroTier network through the local service, as ZeroTier's own app does."""
        p = caller()
        p.require("admin")
        here(node)
        network = body.network.strip().lower()
        if not zerotier.valid_network(network):
            raise Refused("a ZeroTier network ID is 16 hex characters")
        if not zerotier.join_via_api(network):
            raise Conflict("ZeroTier did not accept the join. Is it installed and running? "
                           "Join from the ZeroTier app instead: Join New Network > " + network)
        service.store.audit(p.name, "settings.zerotier_join", network=network)
        return local_settings()
