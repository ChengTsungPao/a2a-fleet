"""Find other fleet nodes on the overlay network (ZeroTier).

There is no directory service and nothing leaves your network: this node
looks at its own ZeroTier interface, walks the addresses of that subnet and
asks each one, on the fleet port, "are you a fleet node?" (`GET /pair/hello`).

Only overlay interfaces are scanned by default, never the physical LAN or the
internet. Other subnets can be named explicitly.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Any

import httpx
import psutil

from ..core.errors import Refused

MAX_HOSTS = 4094  # refuse to walk anything larger than a /20
DEFAULT_PORT = 8765
# Setup takes the first free one of these (8765 is often taken, e.g. by Docker Desktop), and
# discovery probes all of them, so a node on another port is still found without --host.
SCAN_PORTS = (8765, 8766, 8767)


@dataclass(frozen=True)
class OverlayNet:
    interface: str
    address: str
    network: ipaddress.IPv4Network


def _is_overlay(interface: str) -> bool:
    """ZeroTier interfaces: "ZeroTier One [...]" on Windows, zt* on Linux, feth* on macOS.
    (Tailscale hands out /32 addresses, so it has no subnet to walk; name such hosts
    explicitly when pairing.)"""
    name = interface.lower()
    return "zerotier" in name or name.startswith("zt") or name.startswith("feth")


def overlay_networks() -> list[OverlayNet]:
    """IPv4 networks of this machine's ZeroTier interfaces."""
    nets = []
    for interface, addrs in psutil.net_if_addrs().items():
        if not _is_overlay(interface):
            continue
        for a in addrs:
            if a.family != socket.AF_INET or not a.netmask:
                continue
            net = ipaddress.ip_network(f"{a.address}/{a.netmask}", strict=False)
            if net.prefixlen < 32:
                nets.append(OverlayNet(interface, a.address, net))
    return nets


def overlay_address() -> str | None:
    """The address this machine should listen on to be reachable by its peers."""
    nets = overlay_networks()
    return nets[0].address if nets else None


def hosts_of(subnets: list[str] | None = None) -> list[str]:
    """Addresses to probe: the given subnets, or every ZeroTier subnet."""
    try:
        networks = ([ipaddress.ip_network(s, strict=False) for s in subnets] if subnets
                    else [n.network for n in overlay_networks()])
    except ValueError as e:
        raise Refused(f"not a subnet: {e}") from e
    hosts: list[str] = []
    for net in networks:
        if net.num_addresses - 2 > MAX_HOSTS:
            raise Refused(f"{net} is too large to scan; name a subnet of /20 or smaller")
        hosts += [str(h) for h in (net.hosts() if net.prefixlen < 31 else net)]
    return list(dict.fromkeys(hosts))


async def probe(client: httpx.AsyncClient, host: str, port: int) -> dict[str, Any] | None:
    try:
        r = await client.get(f"http://{host}:{port}/pair/hello")
        data = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    if r.status_code != 200 or not isinstance(data, dict) or not data.get("fleet"):
        return None
    return {"host": host, "port": port, "url": f"http://{host}:{port}", "node": data.get("node"),
            "version": data.get("version"), "pairing_open": bool(data.get("pairing_open"))}


async def scan(subnets: list[str] | None = None, ports: list[int] | None = None,
               timeout: float = 1.0, concurrency: int = 128) -> list[dict[str, Any]]:
    """Probe every address; return the fleet nodes that answered."""
    targets = [(h, p) for h in hosts_of(subnets) for p in (ports or SCAN_PORTS)]
    gate = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency)
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=timeout), limits=limits) as client:
        async def one(host: str, port: int):
            async with gate:
                return await probe(client, host, port)

        found = await asyncio.gather(*(one(h, p) for h, p in targets))
    return sorted((f for f in found if f), key=lambda f: (f["node"] or "", f["url"]))
