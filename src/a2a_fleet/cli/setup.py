"""Getting a machine into the fleet: setup, discover, pair, connect a harness, autostart.

These commands are meant to be the whole onboarding of a new computer:

    fleet up               # first run: setup (config, ZeroTier address, admin token); then serve
    fleet zerotier <net>   # install ZeroTier and join the network (setup offers this too)
    fleet autostart       # optional: start at every login
    fleet pair             # on a machine already in the fleet: shows a code
    fleet pair 482-913     # on the new machine: finds the other one and pairs
    fleet connect claude   # register the fleet's MCP server with a harness
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from .. import state
from ..agents import resolve_command
from ..config import INIT_TEMPLATE, UNTIL_ZEROTIER, config_path, load_config, toml_str
from ..core.errors import Refused
from ..host import zerotier
from ..host.agents import installed_agents
from ..net import discovery
from . import zerotier as zerotier_cli
from .main import _append_token, _call, _client, local_endpoint

MCP_NAME = "fleet"


# ---- setup ----
def antigravity_hint() -> str | None:
    """The Antigravity app and its command-line tool `agy` install separately; fleet runs `agy`."""
    if resolve_command("agy"):
        return None
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    apps = [local / "Programs" / "Antigravity", Path("/Applications/Antigravity.app")]
    if not any(p.exists() for p in apps):
        return None
    return ("The Antigravity app is installed, but not its command-line tool `agy`, which is what fleet\n"
            "runs. Install the agy CLI, then run `fleet setup` again to offer it here.")


def port_in_use(host: str, port: int) -> bool:
    """Something already answers there, or we could not listen there."""
    with socket.socket() as s:
        s.settimeout(0.5)
        if s.connect_ex((host, port)) == 0:
            return True
    try:
        with socket.socket() as s:
            s.bind((host, port))
    except OSError:
        return True
    return False


def pick_port(host: str, wanted: int | None) -> int:
    """The given port, or the first free one that discovery scans (8765 is often taken, e.g. by Docker)."""
    if wanted:
        return wanted
    for port in discovery.SCAN_PORTS:
        if not port_in_use(host, port):
            if port != discovery.DEFAULT_PORT:
                print(f"Port {discovery.DEFAULT_PORT} is taken on {host}; using {port}.")
            return port
    sys.exit(f"Ports {', '.join(map(str, discovery.SCAN_PORTS))} are all taken on {host}; pass --port.")


def repair(path: Path) -> list[str]:
    """Bring an existing node up to date with this computer: what a first setup would have done
    had ZeroTier and the agent CLIs been here then. Keeps a backup; returns what changed."""
    cfg = load_config(path)
    text = path.read_text(encoding="utf-8")
    changes = []
    overlay = discovery.overlay_address() if cfg.bind_host == "127.0.0.1" else None
    if overlay:
        url = f"public_url = {toml_str(f'http://{overlay}:{cfg.port}')}"
        text = re.sub(r"(?m)^bind_host\s*=.*$", lambda m: f"bind_host = {toml_str(overlay)}", text, count=1)
        if re.search(r"(?m)^public_url\s*=", text):
            text = re.sub(r"(?m)^public_url\s*=.*$", lambda m: url, text, count=1)
        else:
            text = re.sub(r"(?m)^(port\s*=.*)$", lambda m: m.group(1) + "\n" + url, text, count=1)
        changes.append(f"listen on the ZeroTier address {overlay} instead of 127.0.0.1")
    configured = {ac.kind for ac in cfg.agents.values()}
    for kind in installed_agents():
        if kind in configured:
            continue
        block, commented = f'[agents.{kind}]\nkind = "{kind}"\n', f'# [agents.{kind}]\n# kind = "{kind}"\n'
        # switch on the template's commented-out block, or add one at the end
        text = text.replace(commented, block, 1) if commented in text else text.rstrip("\n") + "\n\n" + block
        changes.append(f"offer the {kind} agent (its CLI is installed here)")
    if changes:
        backup = path.with_name(path.name + f".bak-{time.strftime('%Y%m%d-%H%M%S')}")
        backup.write_bytes(path.read_bytes())
        path.write_text(text, encoding="utf-8")
        try:
            load_config(path)
        except Exception:
            path.write_bytes(backup.read_bytes())
            raise
        changes.append(f"the previous file is kept as {backup.name}")
    return changes


def cmd_setup(a: argparse.Namespace) -> None:
    path = config_path(a.config)
    hint = antigravity_hint()
    if path.exists():  # run again (the install script does): catch up with what changed on this computer
        changes = repair(path)
        cfg = load_config(path)
        print(f"Already set up: node '{cfg.node_name}' at http://{cfg.bind_host}:{cfg.port}  ({path})")
        if changes:
            print("Updated the config to match this computer:\n" + "".join(f"  - {c}\n" for c in changes) +
                  "Restart the node to use it (stop `fleet serve` and start it again).")
        elif cfg.bind_host == "127.0.0.1":
            print("It listens on 127.0.0.1 only: run `fleet zerotier <network id>`, then `fleet setup` again.")
        else:
            print("Start it with `fleet serve`, then pair with `fleet pair`.")
        if hint:
            print(hint)
        return
    bind = a.bind or discovery.overlay_address()
    # no ZeroTier yet: offer to install and join it, but only to someone at the keyboard (or when asked)
    if not bind and not a.no_zerotier and (a.zerotier or sys.stdin.isatty()):
        bind = zerotier.ensure(a.zerotier, assume_yes=bool(a.zerotier))
        print()
    fallback = not bind
    if fallback:
        bind = "127.0.0.1"
        print("No ZeroTier interface found: listening on 127.0.0.1 only, so other machines cannot reach\n"
              "this node. Run `fleet zerotier <network id>` to install ZeroTier and join, then\n"
              "`fleet setup` again to see how to switch; or pass --bind.\n")
    port = pick_port(bind, a.port)
    workdir = Path(a.workdir or Path.home() / "fleet-work").resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    wd = str(workdir).replace("\\", "/")
    name = a.node_name or platform.node().lower() or "node"
    text = INIT_TEMPLATE.format(node_name=toml_str(name), bind_host=toml_str(bind) + (UNTIL_ZEROTIER if fallback else ""),
                                workdir=toml_str(wd), workdir_glob=toml_str(wd + "/**"))
    text = text.replace("port = 8765\n", f"port = {port}\npublic_url = {toml_str(f'http://{bind}:{port}')}\n", 1)
    agents = installed_agents()
    if "antigravity" in agents:  # in the template but commented out: switch it on when agy is here
        text = text.replace('# [agents.antigravity]\n# kind = "antigravity"\n', '[agents.antigravity]\nkind = "antigravity"\n', 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    token = _append_token(path, "admin", "admin")
    cfg = load_config(path)  # validate what we wrote
    state.save_admin_token(path, token)

    print(f"Node '{cfg.node_name}' is set up.\n"
          f"  config      {path}\n"
          f"  address     http://{bind}:{port}\n"
          f"  work folder {wd}\n"
          f"  agents here {', '.join(agents) or 'none found (install claude, codex or agy to run tasks here)'}\n"
          f"  admin token {token}\n"
          "              (also saved for the local `fleet` command; use it to sign in from your phone)\n\n"
          "Next:\n"
          "  1. fleet serve                 start the node   (fleet autostart: start at every login)\n"
          "  2. fleet pair                  on a machine already in the fleet, to get a code\n"
          "     fleet pair <code>           here, to join it\n"
          "  3. fleet connect claude        let Claude Code (or codex, antigravity, ...) use the fleet")
    if hint:
        print("\n" + hint)


def cmd_up(a: argparse.Namespace) -> None:
    """Everything a newcomer needs in one command: set up if this is the first run, then serve."""
    from .main import cmd_serve

    path = config_path(a.config)
    if not path.exists():
        cmd_setup(a)
        print()
    cfg = load_config(path)
    url = f"http://{cfg.bind_host}:{cfg.port}/"
    print(f"Starting node '{cfg.node_name}'. Open {url} in a browser (computer or phone) and sign in with the\n"
          f"admin token. To add another computer: run `fleet pair` there or in a second terminal here.\n"
          "Press Ctrl+C to stop.\n")
    if a.open:
        import webbrowser

        webbrowser.open(url)
    cmd_serve(argparse.Namespace(config=a.config, host=None, port=None, allow_any_interface=False, log_level="warning"))


# ---- discover ----
def _scan(a: argparse.Namespace) -> list[dict]:
    ports = a.port or list(discovery.SCAN_PORTS)
    try:
        return asyncio.run(discovery.scan(a.subnet or None, ports))
    except Refused as e:
        sys.exit(str(e))


def cmd_discover(a: argparse.Namespace) -> None:
    nets = discovery.overlay_networks()
    if not a.subnet and not nets:
        sys.exit("No ZeroTier interface found. Join a ZeroTier network, or pass --subnet 10.0.0.0/24.")
    for n in nets if not a.subnet else []:
        print(f"scanning {n.network} ({n.interface}, this machine is {n.address})", file=sys.stderr)
    found = _scan(a)
    if not found:
        print("No fleet nodes answered. Is `fleet serve` running there, bound to its ZeroTier address?")
        return
    for f in found:
        print(f"{f['node']:<20} {f['url']:<28} v{f['version']}  {'PAIRING OPEN' if f['pairing_open'] else ''}")


# ---- pair ----
def cmd_pair(a: argparse.Namespace) -> None:
    c = _client(a)
    if not a.code:  # this machine shows a code and waits
        w = _call(c, "POST", "/pair/open", json={"role": a.role})
        print(f"\n  Pairing code:  {w['code']}\n\nOn the other computer run:  fleet pair {w['code']}\n"
              "Waiting (the code works once, for 10 minutes)...", flush=True)
        while True:
            time.sleep(2)
            s = _call(c, "GET", "/pair/status")
            if s["last_paired"]:
                return print(f"Paired with '{s['last_paired']}'.")
            if not s["open"]:
                sys.exit("The code expired or was locked after wrong attempts. Run `fleet pair` again.")

    url = a.host
    if url and not url.startswith("http"):
        url = "http://" + (url if ":" in url else f"{url}:{discovery.DEFAULT_PORT}")
    if not url:  # find the machine that is showing a code
        own = _call(c, "GET", "/node")["name"]
        candidates = [f for f in _scan(a) if f["pairing_open"] and f["node"] != own]
        if not candidates:
            sys.exit("Found no machine with pairing open on the ZeroTier network.\n"
                     "Run `fleet pair` on the other machine first, or name it: fleet pair <code> --host <ip>")
        if len(candidates) > 1:
            listing = "\n".join(f"  {f['node']}  --host {f['host']}:{f['port']}" for f in candidates)
            sys.exit(f"Several machines have pairing open; pick one with --host:\n{listing}")
        url = candidates[0]["url"]
        print(f"Found '{candidates[0]['node']}' at {url}")
    r = _call(c, "POST", "/pair/join", json={"url": url, "code": a.code, "role": a.role})
    print(f"Paired with '{r['node']}'. Try:  fleet nodes")


def cmd_unpair(a: argparse.Namespace) -> None:
    _call(_client(a), "DELETE", f"/peers/{a.name}")
    print(f"Removed '{a.name}'. Run `fleet unpair` on that machine too.")


# ---- connect a harness ----
def _fleet_command() -> str:
    """How another program should start `fleet` on this machine."""
    if getattr(sys, "frozen", False):  # the standalone executable: it is its own path
        return sys.executable
    return shutil.which("fleet") or "fleet"


def harness_commands(harness: str, url: str, token: str) -> list[list[str]] | None:
    """The command(s) that register the fleet's MCP server with a harness, or None
    when the harness is configured by editing a JSON file instead."""
    if harness == "claude":
        return [["claude", "mcp", "add", "--transport", "http", "--scope", "user", MCP_NAME, f"{url}/mcp",
                 "--header", f"Authorization: Bearer {token}"]]
    if harness == "codex":
        return [["codex", "mcp", "add", MCP_NAME, "--env", f"FLEET_TOKEN={token}", "--",
                 _fleet_command(), "--url", url, "mcp-stdio"]]
    if harness == "antigravity":  # the Antigravity CLI is `agy`; its flags must precede the name
        return [["agy", "mcp", "add", "--header", f"Authorization: Bearer {token}", MCP_NAME, f"{url}/mcp"]]
    return None


def stdio_config(url: str, token: str) -> dict:
    """The generic stdio entry understood by every MCP-capable harness."""
    return {"mcpServers": {MCP_NAME: {"command": _fleet_command(), "args": ["--url", url, "mcp-stdio"],
                                      "env": {"FLEET_TOKEN": token}}}}


def cmd_connect(a: argparse.Namespace) -> None:
    url, _ = local_endpoint(a)
    if a.print:  # show only: issue no token
        token = "<TOKEN>"
        print(f"# A real run first creates a {a.role} token named '{a.name or a.harness}' and puts it where"
              " <TOKEN> is.", file=sys.stderr)
    else:
        token = _call(_client(a), "POST", "/tokens", json={"name": a.name or a.harness, "role": a.role})["token"]
    commands = harness_commands(a.harness, url, token)
    if commands is None:
        print(f"Add this to {a.harness}'s MCP configuration, then restart it:\n")
        return print(json.dumps(stdio_config(url, token), indent=2))
    for cmd in commands:
        if a.print:
            print(subprocess.list2cmdline(cmd))
            continue
        exe = shutil.which(cmd[0])
        if not exe:
            sys.exit(f"'{cmd[0]}' was not found on PATH. Install it, or run with --print and apply by hand.")
        full = ["cmd.exe", "/d", "/c", exe, *cmd[1:]] if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")) \
            else [exe, *cmd[1:]]
        r = subprocess.run(full)
        if r.returncode != 0:
            sys.exit(f"{a.harness} refused the registration (exit {r.returncode}).")
    if not a.print:
        print(f"{a.harness} can now use the fleet. In it, try: \"list the fleet nodes\".")


# ---- autostart ----
def autostart_plan(config: Path) -> tuple[list[list[str]], Path | None, str | None]:
    """How to start `fleet serve` at login on this OS: commands to run, and a file to write."""
    exe, cfg = _fleet_command(), str(config)
    if sys.platform == "win32":
        def q(s: str) -> str:
            return "'" + s.replace("'", "''") + "'"

        run = f'--config "{cfg}" serve'
        # Not `schtasks`: its log-on tasks need administrator rights and are ended after 72 hours.
        return [["powershell", "-NoProfile", "-Command",
                 "$ErrorActionPreference = 'Stop'; Register-ScheduledTask -TaskName a2a-fleet -Force "
                 f"-Action (New-ScheduledTaskAction -Execute {q(exe)} -Argument {q(run)}) "
                 '-Trigger (New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\\$env:USERNAME") '
                 "-Settings (New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) "
                 "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries) | Out-Null"]], None, None
    if sys.platform == "darwin":
        plist = Path.home() / "Library/LaunchAgents/dev.a2a-fleet.plist"
        body = ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
                "<key>Label</key><string>dev.a2a-fleet</string><key>ProgramArguments</key><array>"
                f"<string>{exe}</string><string>--config</string><string>{cfg}</string><string>serve</string>"
                "</array><key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>\n")
        return [["launchctl", "load", "-w", str(plist)]], plist, body
    unit = Path.home() / ".config/systemd/user/a2a-fleet.service"
    body = ("[Unit]\nDescription=a2a-fleet node\nAfter=network-online.target\n\n[Service]\n"
            f'ExecStart="{exe}" --config "{cfg}" serve\nRestart=on-failure\n\n[Install]\nWantedBy=default.target\n')
    return [["systemctl", "--user", "enable", "--now", "a2a-fleet.service"]], unit, body


def cmd_autostart(a: argparse.Namespace) -> None:
    commands, file, body = autostart_plan(config_path(a.config))
    if a.print:
        if file:
            print(f"# write {file}:\n{body}")
        for cmd in commands:
            print(subprocess.list2cmdline(cmd))
        return
    if file:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8")
    for cmd in commands:
        if subprocess.run(cmd).returncode != 0:
            sys.exit("Could not register autostart; run with --print to see the commands.")
    print("The node will start at login.")


def register(sub: argparse._SubParsersAction) -> None:
    def setup_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--node-name")
        p.add_argument("--workdir", help="folder tasks may work in (default: ~/fleet-work)")
        p.add_argument("--bind", help="IP to listen on (default: this machine's ZeroTier address)")
        p.add_argument("--port", type=int, help="port to listen on (default: the first free of 8765-8767)")
        z = p.add_mutually_exclusive_group()
        z.add_argument("--zerotier", metavar="NETWORK_ID",
                       help="install ZeroTier if missing and join this network, without asking")
        z.add_argument("--no-zerotier", action="store_true", help="do not offer to install ZeroTier")

    s = sub.add_parser("setup", help="set this computer up as a node (config, ZeroTier address, admin token)")
    setup_args(s)
    s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("up", help="the one command to start: sets up on first run, then serves")
    setup_args(s)
    s.add_argument("--open", action="store_true", help="open the web page in the default browser")
    s.set_defaults(fn=cmd_up)

    def scan_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--subnet", action="append", help="scan this subnet instead of the ZeroTier one (repeatable)")
        p.add_argument("--port", type=int, action="append", help="port to probe (default 8765-8767; repeatable)")

    zerotier_cli.register(sub)

    s = sub.add_parser("discover", help="find fleet nodes on the ZeroTier network")
    scan_args(s)
    s.set_defaults(fn=cmd_discover)

    s = sub.add_parser("pair", help="pair with another computer: no code shows one, a code joins")
    s.add_argument("code", nargs="?")
    s.add_argument("--host", help="address of the machine showing the code (skips discovery)")
    s.add_argument("--role", choices=["viewer", "operator", "admin"], default="operator",
                   help="what the other machine may do here")
    scan_args(s)
    s.set_defaults(fn=cmd_pair)

    s = sub.add_parser("unpair", help="forget a paired computer")
    s.add_argument("name")
    s.set_defaults(fn=cmd_unpair)

    s = sub.add_parser("connect", help="register the fleet's MCP server with a harness on this computer")
    s.add_argument("harness", help="claude, codex, antigravity, or any other name (prints a stdio config to paste)")
    s.add_argument("--name", help="token name (default: the harness name)")
    s.add_argument("--role", choices=["viewer", "operator"], default="operator")
    s.add_argument("--print", action="store_true", help="show the command instead of running it")
    s.set_defaults(fn=cmd_connect)

    s = sub.add_parser("autostart", help="start the node at login")
    s.add_argument("--print", action="store_true", help="show what would be done")
    s.set_defaults(fn=cmd_autostart)
