"""New versions of the downloaded program: find one on GitHub, check it, install it.

The files are not code-signed. SHA256SUMS proves a download is complete and is the file
in the release; who made the release is only vouched for by GitHub and HTTPS.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import __version__

LATEST = "https://api.github.com/repos/ChengTsungPao/a2a-fleet/releases/latest"
INSTALLER = "fleet-windows-x86_64-setup.exe"
SUMS = "SHA256SUMS"


class UpdateError(Exception):
    """The update could not be found, checked or installed; the message is for the user."""


@dataclass
class Release:
    version: str
    assets: dict[str, str]  # file name -> download address


def is_newer(version: str, than: str = __version__) -> bool:
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in v.split("."))

    try:
        return parts(version) > parts(than)
    except ValueError:  # a pre-release or an unusual tag is never offered
        return False


def find_update(client: httpx.Client | None = None) -> Release | None:
    """The latest release if it is newer than this program, else None."""
    try:
        r = (client or httpx).get(LATEST, timeout=15, follow_redirects=True)
        r.raise_for_status()
        data = r.json()
        release = Release(data["tag_name"].removeprefix("v"),
                          {x["name"]: x["browser_download_url"] for x in data["assets"]})
    except (httpx.HTTPError, ValueError, KeyError) as e:
        raise UpdateError(f"Could not check for updates: {e}") from e
    return release if is_newer(release.version) else None


def asset_name() -> str | None:
    """The release file that replaces this program, or None when it was installed another way."""
    if not getattr(sys, "frozen", False):
        return None  # from source, with uv
    if sys.platform == "win32":
        return INSTALLER if installed_by_setup() else None
    return "fleet-macos-arm64" if sys.platform == "darwin" else "fleet-linux-x86_64"


def installed_by_setup() -> bool:
    return (Path(sys.executable).parent / "unins000.exe").is_file()


def download(release: Release, name: str, client: httpx.Client | None = None) -> Path:
    """Fetch one file of a release and compare it with the release's SHA256SUMS."""
    if name not in release.assets or SUMS not in release.assets:
        raise UpdateError(f"Release {release.version} has no {name} with a checksum.")
    http = client or httpx
    target = Path(tempfile.mkdtemp(prefix="a2a-fleet-update-")) / name
    digest = hashlib.sha256()
    try:
        sums = http.get(release.assets[SUMS], timeout=30, follow_redirects=True)
        sums.raise_for_status()
        with http.stream("GET", release.assets[name], timeout=60, follow_redirects=True) as r, open(target, "wb") as f:
            r.raise_for_status()
            for chunk in r.iter_bytes():
                digest.update(chunk)
                f.write(chunk)
    except (httpx.HTTPError, OSError) as e:
        raise UpdateError(f"Download failed: {e}") from e
    expected = {p[1].lstrip("*"): p[0].lower() for p in (line.split() for line in sums.text.splitlines()) if len(p) == 2}
    if expected.get(name) != digest.hexdigest():
        target.unlink()
        raise UpdateError(f"{name} does not match its checksum; nothing was installed.")
    return target


def install(file: Path, start_at_login: bool = True) -> None:
    """Replace this program. On Windows the installer takes over: it stops the node, replaces the
    files and starts the tray again, so the caller should exit."""
    if sys.platform == "win32":
        task = "autostart" if start_at_login else "!autostart"  # keep the user's present choice
        subprocess.Popen([str(file), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/MERGETASKS={task}"])
        return
    exe = Path(sys.executable)
    new = exe.with_name(exe.name + ".new")
    try:
        new.write_bytes(file.read_bytes())
        new.chmod(0o755)
        os.replace(new, exe)
    except OSError as e:
        new.unlink(missing_ok=True)
        raise UpdateError(f"Could not replace {exe}: {e}") from e
