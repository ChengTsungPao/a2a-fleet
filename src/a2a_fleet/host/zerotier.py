"""Install ZeroTier and join a network, so a new computer needs nothing done by hand.

    fleet zerotier                      # install ZeroTier if missing (asks first)
    fleet zerotier 8056c2e21c000001     # ...and join that network, then wait for an address
    fleet setup --zerotier <network>    # the same, as part of setting up
    Settings page in the web UI         # status, install and join, per machine

Installing and joining need administrator rights: Windows shows its usual
permission prompt (UAC), macOS and Linux ask for your password through sudo.
Nothing here runs without being asked: `fleet setup` only offers it when it
finds no ZeroTier address and someone is at the keyboard.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..net import discovery

WIN_MSI = "https://download.zerotier.com/dist/ZeroTier%20One.msi"
MAC_PKG = "https://download.zerotier.com/dist/ZeroTier%20One.pkg"
LINUX_SCRIPT = "https://install.zerotier.com"
_NETWORK_ID = re.compile(r"[0-9a-fA-F]{16}")


def central_url(network: str) -> str:
    return f"https://my.zerotier.com/network/{network}"


def valid_network(network: str) -> bool:
    return bool(_NETWORK_ID.fullmatch(network))


def cli_command() -> list[str] | None:
    """How to run zerotier-cli here, or None when ZeroTier is not installed."""
    if os.name == "nt":
        data = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "ZeroTier" / "One"
        for exe in ("zerotier-one_x64.exe", "zerotier-one_x86.exe"):
            if (data / exe).exists():
                return [str(data / exe), "-q"]
        return None
    found = shutil.which("zerotier-cli") or next(
        (p for p in ("/usr/sbin/zerotier-cli", "/usr/local/bin/zerotier-cli",
                     "/Library/Application Support/ZeroTier/One/zerotier-cli") if Path(p).exists()), None)
    return [found] if found else None


def _elevated_windows(exe: str, args: list[str]) -> list[str]:
    """Run `exe args` as administrator: Windows shows the permission prompt and we wait for it."""
    def q(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    script = (f"$p = Start-Process -FilePath {q(exe)} -ArgumentList {','.join(map(q, args))} -Verb RunAs -Wait -PassThru; "
              "exit $p.ExitCode")
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]


def install_steps(system: str, workdir: Path, have_brew: bool) -> list[list[str]]:
    """The commands that install ZeroTier on `system` ("Windows", "Darwin", "Linux")."""
    if system == "Windows":
        msi = str(workdir / "ZeroTierOne.msi")
        quoted_msi = msi.replace("'", "''")
        return [["powershell", "-NoProfile", "-Command", f"Invoke-WebRequest '{WIN_MSI}' -OutFile '{quoted_msi}'"],
                _elevated_windows("msiexec.exe", ["/i", msi, "/qb", "/norestart"])]
    if system == "Darwin":
        if have_brew:
            return [["brew", "install", "--cask", "zerotier-one"]]
        pkg = str(workdir / "ZeroTierOne.pkg")
        return [["curl", "-fL", MAC_PKG, "-o", pkg], ["sudo", "installer", "-pkg", pkg, "-target", "/"]]
    if system == "Linux":
        script = str(workdir / "zerotier-install.sh")
        return [["curl", "-fsSL", LINUX_SCRIPT, "-o", script], ["sudo", "bash", script]]
    raise RuntimeError(f"no ZeroTier installer known for {system}; see https://www.zerotier.com/download/")


API = "http://127.0.0.1:9993"


def token_files() -> list[Path]:
    """Where the service's API token can be read. The first is the copy ZeroTier's own app keeps
    for the signed-in user, so joining works without administrator rights; the second is the
    service's original, readable only when we already run as administrator or root."""
    home = Path.home()
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
        return [local / "ZeroTier" / "authtoken.secret", data / "ZeroTier" / "One" / "authtoken.secret"]
    if sys.platform == "darwin":
        return [home / "Library/Application Support/ZeroTier/One/authtoken.secret",
                Path("/Library/Application Support/ZeroTier/One/authtoken.secret")]
    return [home / ".zeroTierOneAuthToken", Path("/var/lib/zerotier-one/authtoken.secret")]


def join_via_api(network: str) -> bool:
    """Join through the service's local API, as ZeroTier's own app does: no administrator rights."""
    import httpx

    for f in token_files():
        try:
            token = f.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        try:
            r = httpx.post(f"{API}/network/{network}", json={}, headers={"X-ZT1-Auth": token}, timeout=10)
        except httpx.HTTPError:
            return False  # the service is not answering: no other token will help
        if r.status_code == 200:
            return True
    return False


def _api_get(path: str):
    """GET from the local service's API with the first token that works; None if it cannot be asked."""
    import httpx

    for f in token_files():
        try:
            token = f.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        try:
            r = httpx.get(f"{API}{path}", headers={"X-ZT1-Auth": token}, timeout=5)
        except httpx.HTTPError:
            return None
        if r.status_code == 200:
            return r.json()
    return None


def status() -> dict:
    """What the Settings page shows, step by step: installed, service answering, networks joined
    (and whether each is approved yet), and the address this node can listen on."""
    installed = cli_command() is not None
    networks = _api_get("/network") if installed else None
    return {
        "installed": installed,
        "service": networks is not None,
        # status: OK, REQUESTING_CONFIGURATION (not approved in Central yet), ACCESS_DENIED, NOT_FOUND
        "networks": [{"id": n.get("id") or n.get("nwid"), "name": n.get("name") or "", "status": n.get("status"),
                      "addresses": n.get("assignedAddresses") or [], "central": central_url(n.get("id") or n.get("nwid") or "")}
                     for n in networks or []],
        "overlay_address": discovery.overlay_address(),
    }


def manual_join_help(network: str) -> str:
    admin = (f'  or in a PowerShell opened with "Run as administrator":\n'
             f'    & "C:\\Program Files (x86)\\ZeroTier\\One\\zerotier-cli.bat" join {network}\n'
             if os.name == "nt" else f"  or in a terminal:  sudo zerotier-cli join {network}\n")
    return ("Could not join automatically: that needs administrator rights, and this terminal cannot ask\n"
            "for them (an agent's terminal, for example). Join it yourself, it takes ten seconds:\n"
            f"  ZeroTier app (tray icon / menu bar) > Join New Network > {network} > Join\n" + admin)


def join_step(cli: list[str], network: str) -> list[str]:
    if os.name == "nt":
        return _elevated_windows(cli[0], [*cli[1:], "join", network])
    return ["sudo", *cli, "join", network]


def _run(steps: list[list[str]]) -> bool:
    for cmd in steps:
        try:
            if subprocess.run(cmd).returncode != 0:
                return False
        except FileNotFoundError:
            return False
    return True


def install() -> bool:
    print("Installing ZeroTier (this asks for administrator rights)...")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            steps = install_steps(platform.system(), Path(tmp), bool(shutil.which("brew")))
        except RuntimeError as e:
            print(e)
            return False
        ok = _run(steps)
    for _ in range(20):  # the service needs a moment to write its files
        if cli_command():
            print("ZeroTier is installed.")
            return True
        time.sleep(1)
    print("ZeroTier was not installed" + ("" if ok else " (the installer failed, was cancelled, or this terminal\n"
          "cannot ask for administrator rights, as with an agent's terminal)") +
          ".\nInstall it yourself from https://www.zerotier.com/download/ and run this again.")
    return False


def wait_for_address(network: str, timeout_s: float = 300, poll_s: float = 3) -> str | None:
    print(f"Network {network}: authorize this computer: open {central_url(network)},\n"
          "find it in the Members list and tick Auth. Waiting for an address (Ctrl+C to stop)...")
    deadline = time.monotonic() + timeout_s
    try:
        while time.monotonic() < deadline:
            address = discovery.overlay_address()
            if address:
                print(f"ZeroTier address: {address}")
                return address
            time.sleep(poll_s)
    except KeyboardInterrupt:
        pass
    print("No address yet. Once this computer is authorized, run `fleet setup` again.")
    return None


def ensure(network: str | None, assume_yes: bool) -> str | None:
    """Install ZeroTier if needed (asking unless `assume_yes`), join `network`, return the address."""
    address = discovery.overlay_address()
    if address and not network:
        print(f"ZeroTier is already set up here: {address}")
        return address
    cli = cli_command()
    if not cli:
        if not assume_yes and not ask("ZeroTier is not installed. Install it now?", default=True):
            return None
        if not install():
            return None
        cli = cli_command()
    if not network:
        if not sys.stdin.isatty():
            print("Join your network with `fleet zerotier <network id>`.")
            return None
        network = input("ZeroTier network ID to join (16 characters, from my.zerotier.com; empty to skip): ").strip()
        if not network:
            return None
    if not valid_network(network):
        print(f"'{network}' is not a ZeroTier network ID (16 hex characters).")
        return None
    assert cli is not None
    # without administrator rights first; then the permission prompt; then a person does it by hand,
    # and we wait for the address all the same, so whoever runs this can simply leave it running
    if not join_via_api(network) and not _run([join_step(cli, network)]):
        print(manual_join_help(network))
    return wait_for_address(network)


def ask(question: str, default: bool) -> bool:
    answer = input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    return default if not answer else answer in ("y", "yes")
