"""`fleet zerotier [network]`: install ZeroTier and join a network (see host/zerotier.py)."""
from __future__ import annotations

import sys

from ..host.zerotier import ensure, valid_network


def cmd_zerotier(a) -> None:
    if a.network and not valid_network(a.network):
        sys.exit(f"'{a.network}' is not a ZeroTier network ID (16 hex characters).")
    if not ensure(a.network, a.yes):
        sys.exit(1)
    print("If this node was set up before it had this address, run `fleet setup` to see how to switch it.")


def register(sub) -> None:
    s = sub.add_parser("zerotier", help="install ZeroTier and join a network (asks for administrator rights)")
    s.add_argument("network", nargs="?", help="network ID to join (16 hex characters)")
    s.add_argument("-y", "--yes", action="store_true", help="install without asking")
    s.set_defaults(fn=cmd_zerotier)
