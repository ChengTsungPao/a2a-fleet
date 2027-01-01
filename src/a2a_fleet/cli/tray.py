"""The Windows notification-area icon: runs the node in the background and keeps it running.

It starts `fleet serve` without a window, starts it again if it ends, and offers the few
things that otherwise need a terminal. A node that is already running (for example from
`fleet autostart`) is left alone and only shown.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import webbrowser
from importlib.resources import files
from pathlib import Path

import httpx

from .. import __version__, state
from ..config import UNTIL_ZEROTIER, Config, config_path, load_config
from ..host import updates
from ..net import discovery

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CHECK_EVERY_S = 5
UPDATE_EVERY_S = 24 * 3600
LOG_LIMIT = 5_000_000
PROGRAMS = {"fleet.exe", "fleet-tray.exe"}
RUN_KEY, RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "a2a-fleet"


def fleet_argv() -> list[str]:
    """How to run `fleet` itself: the console program next to this one, or this Python."""
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).with_name("fleet.exe"))]
    return [sys.executable, "-m", "a2a_fleet.cli.main"]


# ---- the node ----
class Node:
    """Keeps one node running for a config file."""

    def __init__(self, path: Path):
        self.path = path
        self.log = path.parent / "serve.log"
        self.child: subprocess.Popen | None = None
        self.running = False

    def config(self) -> Config:
        return load_config(self.path)

    def url(self) -> str:
        cfg = self.config()
        return f"http://{cfg.bind_host}:{cfg.port}"

    def answers(self) -> bool:
        try:
            r = httpx.get(self.url() + "/healthz", timeout=2, trust_env=False)
            return r.json().get("node") == self.config().node_name
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    def setup(self) -> None:
        """Write the config, or bring it up to date with this computer (a ZeroTier address, new agents)."""
        r = subprocess.run([*fleet_argv(), "--config", str(self.path), "setup", "--no-zerotier"],
                           stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
        if not self.path.is_file():
            raise RuntimeError((r.stderr or r.stdout or "setup failed").strip()[-400:])

    def tick(self) -> None:
        """Start the node unless it runs already, here or started by something else."""
        self.running = self.answers()
        if self.running or (self.child and self.child.poll() is None):
            return
        if self.log.is_file() and self.log.stat().st_size > LOG_LIMIT:
            self.log.replace(self.log.with_name("serve.old.log"))
        with open(self.log, "ab") as out:
            self.child = subprocess.Popen(
                [*fleet_argv(), "--config", str(self.path), "serve", "--log-level", "warning"],
                stdin=subprocess.DEVNULL, stdout=out, stderr=out, creationflags=NO_WINDOW)

    def waits_for_zerotier(self) -> bool:
        """Set up without ZeroTier, so it listens on this computer only for now."""
        return UNTIL_ZEROTIER in self.path.read_text(encoding="utf-8")

    def move_to_zerotier(self) -> bool:
        """Once ZeroTier gave this computer an address, listen there. Only for a node this program
        started and that has no work: one started elsewhere cannot be restarted from here."""
        if not (self.running and self.child and self.child.poll() is None):
            return False
        if not self.waits_for_zerotier() or not discovery.overlay_address() or self.busy():
            return False
        self.setup()
        self.stop()
        self.running = False
        return not self.waits_for_zerotier()

    def busy(self) -> int:
        """How many tasks this node is running or has waiting."""
        headers = {"Authorization": f"Bearer {state.read_admin_token(self.path)}"}
        r = httpx.get(self.url() + "/api/v1/nodes", headers=headers, timeout=20, trust_env=False)
        r.raise_for_status()
        me = next(n for n in r.json() if n.get("self"))
        return (me.get("running") or 0) + (me.get("queued") or 0)

    def stop(self) -> None:
        if self.child and self.child.poll() is None:
            kill_tree(self.child.pid)


def kill_tree(pid: int) -> None:
    import psutil

    try:
        parent = psutil.Process(pid)
        procs = [*parent.children(recursive=True), parent]
    except psutil.NoSuchProcess:
        return
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=5)


def stop_all(folder: Path) -> int:
    """End the fleet programs running from `folder`, so the installer can replace or remove them.
    The uninstaller runs from the same folder and must live.
    Only a node takes its children (running agents) along: the installer may be a child of the tray."""
    import psutil

    count = 0
    for p in psutil.process_iter(["pid", "exe", "cmdline"]):
        exe = p.info["exe"]
        if p.pid == os.getpid() or not exe or Path(exe).parent != folder or Path(exe).name.lower() not in PROGRAMS:
            continue
        count += 1
        if "serve" in (p.info["cmdline"] or []):
            kill_tree(p.pid)
            continue
        try:
            p.kill()
            p.wait(5)
        except psutil.Error:
            pass
    return count


# ---- start at login ----
def starts_at_login() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
        return True
    except FileNotFoundError:
        return False


def set_start_at_login(on: bool) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, f'"{sys.executable}"')
        elif starts_at_login():
            winreg.DeleteValue(k, RUN_NAME)


def refuse_while_busy(node: Node) -> None:
    """Installing restarts the node, which would interrupt its tasks."""
    if node.path.is_file() and node.answers() and (n := node.busy()):
        raise updates.UpdateError(f"{n} task(s) are running or waiting. Try again when they are done.")


# ---- the icon ----
class Tray:
    def __init__(self, node: Node):
        import pystray
        from PIL import Image

        self.node = node
        self.update: updates.Release | None = None
        self.quitting = threading.Event()
        item, sep = pystray.MenuItem, pystray.Menu.SEPARATOR
        frozen = bool(getattr(sys, "frozen", False))
        with (files("a2a_fleet") / "web" / "icon-192.png").open("rb") as f:
            image = Image.open(f).copy()
        self.icon = pystray.Icon("a2a-fleet", image, "a2a-fleet", pystray.Menu(
            item(lambda _: self.status(), None, enabled=False),
            sep,
            item("Open", lambda: self.open(), default=True),
            item("Copy sign-in token", lambda: self.copy_token()),
            item("Start at login", lambda: set_start_at_login(not starts_at_login()),
                 checked=lambda _: starts_at_login(), visible=frozen),
            item(lambda _: f"Install version {self.update.version}" if self.update else "Check for updates",
                 lambda: self.in_background(self.on_update), visible=frozen),
            sep,
            item("Quit (stops the node)", lambda: self.quit())))

    def status(self) -> str:
        return f"a2a-fleet {__version__}: " + ("running" if self.node.running else "starting...")

    def tell(self, text: str) -> None:
        self.icon.notify(text[:250], "a2a-fleet")

    def in_background(self, fn, *args) -> None:
        threading.Thread(target=fn, args=args, daemon=True).start()

    def open(self) -> None:
        webbrowser.open(self.node.url() + "/")

    def copy_token(self) -> None:
        token = state.read_admin_token(self.node.path)
        if not token:
            return self.tell("No saved token on this computer. Create one with: fleet token new --name me --role admin")
        subprocess.run(["clip"], input=token.encode("ascii"), creationflags=NO_WINDOW, check=True)
        self.tell("Sign-in token copied. Paste it into the web page. It gives full control: do not share it.")

    def quit(self) -> None:
        self.quitting.set()
        self.node.stop()
        self.icon.stop()

    def check(self) -> None:
        self.update = updates.find_update()
        self.icon.update_menu()

    def on_update(self) -> None:
        try:
            if not self.update:
                self.check()
                return self.tell(f"Version {self.update.version} is available." if self.update
                                 else f"Version {__version__} is the latest.")
            name = updates.asset_name()
            if not name:
                raise updates.UpdateError("This copy was not installed with the setup program; see the install guide.")
            self.tell(f"Downloading version {self.update.version}...")
            file = updates.download(self.update, name)
            refuse_while_busy(self.node)  # after the download: closest to the restart
            updates.install(file, starts_at_login())
        except (updates.UpdateError, httpx.HTTPError, OSError) as e:
            return self.tell(str(e))
        self.quit()

    def watch(self) -> None:
        """Background thread: the node every few seconds, new versions once a day."""
        first, moved = not self.node.path.is_file(), False
        since_check = UPDATE_EVERY_S
        while not self.quitting.is_set():
            try:
                if not self.node.path.is_file():
                    self.node.setup()
                before = self.node.running
                self.node.tick()
                moved = self.node.move_to_zerotier() or moved
                if before != self.node.running:
                    self.icon.title = self.status()
                    self.icon.update_menu()
                if first and self.node.running:
                    first = False
                    self.open()
                    self.tell("Your node is running. To sign in: right-click this icon, Copy sign-in token."
                              + (" To reach other computers, set up ZeroTier on the Settings page."
                                 if self.node.waits_for_zerotier() else ""))
                elif moved and self.node.running:
                    moved = False
                    self.open()  # the page at the old address is gone
                    self.tell("ZeroTier is ready: your other computers can reach this one now. "
                              "If Windows asks about fleet.exe, choose Allow.")
            except Exception as e:  # a broken config or a full disk: say so and keep trying
                self.icon.title = f"a2a-fleet: {e}"[:120]
            since_check += CHECK_EVERY_S
            if getattr(sys, "frozen", False) and since_check >= UPDATE_EVERY_S:
                since_check = 0
                try:
                    self.check()
                    if self.update:
                        self.tell(f"Version {self.update.version} is available. Right-click this icon to install it.")
                except updates.UpdateError:
                    pass  # offline: tomorrow again
            self.quitting.wait(CHECK_EVERY_S)

    def run(self) -> None:
        def ready(icon) -> None:  # called once the icon exists: only then can it show anything
            icon.visible = True
            self.in_background(self.watch)

        self.icon.run(setup=ready)


def only_one() -> bool:
    """Claim the per-user lock; False when another tray already runs. Windows frees it on exit."""
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    only_one.handle = k.CreateMutexW(None, False, "Local\\a2a-fleet-tray")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def cmd_tray(a: argparse.Namespace) -> None:
    if sys.platform != "win32":
        sys.exit("The tray icon is for Windows only. Use `fleet autostart` to run the node in the background.")
    if a.stop:
        print(f"Stopped {stop_all(Path(sys.executable).parent)} program(s).")
        return
    node = Node(config_path(a.config))
    if only_one():
        Tray(node).run()
    elif node.path.is_file():  # started again from the Start menu: the user wants to see it
        webbrowser.open(node.url() + "/")


def cmd_upgrade(a: argparse.Namespace) -> None:
    try:
        release = updates.find_update()
        if not release:
            return print(f"{__version__} is the latest version.")
        print(f"Version {release.version} is available (this is {__version__}).")
        if a.check:
            return
        name = updates.asset_name()
        if not name:
            sys.exit("This copy is not updated by itself. Installed from source: run `git pull` and the install\n"
                     "script again. Single file on Windows: stop the node and run get.ps1 again.")
        file = updates.download(release, name)
        if sys.platform == "win32":
            refuse_while_busy(Node(config_path(a.config)))
            updates.install(file, starts_at_login())
        else:  # the running node keeps the old program until it is restarted
            updates.install(file)
    except (updates.UpdateError, httpx.HTTPError) as e:
        sys.exit(str(e))
    print("The installer is running; it restarts the node." if sys.platform == "win32"
          else "Updated. Restart the node to use it.")


def register(sub: argparse._SubParsersAction) -> None:
    s = sub.add_parser("tray", help="Windows: run the node in the background with a notification-area icon")
    s.add_argument("--stop", action="store_true",
                   help="end every fleet program running from this folder (the installer uses this)")
    s.set_defaults(fn=cmd_tray)
    s = sub.add_parser("upgrade", help="install the latest version of the downloaded program")
    s.add_argument("--check", action="store_true", help="only say whether there is one")
    s.set_defaults(fn=cmd_upgrade)
