"""Operating-system access. Each function is small and has one platform switch,
so adding a platform (or swapping an implementation) touches one place."""
from __future__ import annotations

import io
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil

WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if WIN else {}


class Unsupported(Exception):
    """This feature has no implementation on this operating system."""


def _run(argv: list[str], input_text: str | None = None, timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=input_text, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **_NO_WINDOW)


# ---- status ----
def _gpus() -> list[dict[str, Any]]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = _run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits"], timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 5:
            num = lambda s: float(s) if s.replace(".", "", 1).isdigit() else None  # noqa: E731
            gpus.append({"name": parts[0], "util_percent": num(parts[1]), "memory_used_mb": num(parts[2]),
                         "memory_total_mb": num(parts[3]), "temperature_c": num(parts[4])})
    return gpus


STATUS_TTL_S = 2.0
_status_cache: tuple[float, dict[str, Any]] | None = None
_status_lock = threading.Lock()


def status() -> dict[str, Any]:
    """Machine status. Sampling walks every process and waits 0.3s, so the result
    is shared for a couple of seconds: several open pages cost one sample."""
    global _status_cache
    with _status_lock:
        if _status_cache and time.monotonic() - _status_cache[0] < STATUS_TTL_S:
            return _status_cache[1]
        fresh = _sample_status()
        _status_cache = (time.monotonic(), fresh)
        return fresh


def _sample_status() -> dict[str, Any]:
    psutil.cpu_percent(interval=None)
    for p in psutil.process_iter():
        try:
            p.cpu_percent(None)  # prime per-process counters
        except psutil.Error:
            pass
    time.sleep(0.3)
    cpu = psutil.cpu_percent(interval=None)
    cores = psutil.cpu_count() or 1
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            if p.info["pid"] == 0:
                continue
            procs.append({"pid": p.info["pid"], "name": p.info["name"] or "?",
                          "cpu_percent": round(p.cpu_percent(None) / cores, 1),
                          "memory_mb": round((p.info["memory_info"].rss if p.info["memory_info"] else 0) / 2**20)})
        except psutil.Error:
            continue
    procs.sort(key=lambda x: (x["cpu_percent"], x["memory_mb"]), reverse=True)
    mem = psutil.virtual_memory()
    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append({"mount": part.mountpoint, "total_gb": round(u.total / 2**30, 1),
                      "used_gb": round(u.used / 2**30, 1), "percent": u.percent})
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    return {
        "hostname": platform.node(), "platform": platform.system(), "release": platform.release(),
        "uptime_s": int(time.time() - psutil.boot_time()),
        "cpu": {"percent": cpu, "cores": cores},
        "memory": {"total_gb": round(mem.total / 2**30, 1), "used_gb": round(mem.used / 2**30, 1),
                   "percent": mem.percent},
        "disks": disks,
        "battery": ({"percent": round(battery.percent), "plugged": bool(battery.power_plugged)}
                    if battery else None),
        "gpus": _gpus(),
        "top_processes": procs[:8],
    }


# ---- clipboard ----
_PS = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]


def clipboard_get() -> str:
    if WIN:
        # Out.Write, not the pipeline: the pipeline would append a line break.
        r = _run([*_PS, "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                        "[Console]::Out.Write((Get-Clipboard -Raw))"])
    elif MAC:
        r = _run(["pbpaste"])
    elif shutil.which("wl-paste"):
        r = _run(["wl-paste", "--no-newline"])
    elif shutil.which("xclip"):
        r = _run(["xclip", "-selection", "clipboard", "-o"])
    else:
        raise Unsupported("no clipboard tool found (install wl-clipboard or xclip)")
    return r.stdout


def clipboard_set(text: str) -> None:
    if WIN:
        # Set-Clipboard rejects an empty value, so empty text clears the clipboard instead.
        r = _run([*_PS, "[Console]::InputEncoding=[Text.Encoding]::UTF8; $t=[Console]::In.ReadToEnd(); "
                        "if ($t.Length) { Set-Clipboard -Value $t } else { "
                        "Add-Type -AssemblyName System.Windows.Forms; [Windows.Forms.Clipboard]::Clear() }"],
                 input_text=text)
    elif MAC:
        r = _run(["pbcopy"], input_text=text)
    elif shutil.which("wl-copy"):
        r = _run(["wl-copy"], input_text=text)
    elif shutil.which("xclip"):
        r = _run(["xclip", "-selection", "clipboard"], input_text=text)
    else:
        raise Unsupported("no clipboard tool found (install wl-clipboard or xclip)")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "could not set the clipboard")


# ---- screenshot ----
def screenshot_jpeg(scale: float = 0.5, quality: int = 70) -> bytes:
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab()
    except Exception as e:  # no display, Wayland without portal, ...
        raise Unsupported(f"screen capture is not available here: {e}") from e
    scale = min(max(scale, 0.1), 1.0)
    if scale < 1:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality)
    return buf.getvalue()


# ---- media keys ----
MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "vol_up": 0xAF, "vol_down": 0xAE, "mute": 0xAD}


def media_key(key: str) -> None:
    if key not in MEDIA_KEYS:
        raise KeyError(key)
    if not WIN:
        raise Unsupported("media keys are implemented for Windows only so far")
    import ctypes

    vk = MEDIA_KEYS[key]
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk, 0, 2, 0)  # key up


# ---- power ----
def power_command(action: str) -> list[str]:
    table = {
        "win32": {"lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
                  "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                  "restart": ["shutdown", "/r", "/t", "30"], "shutdown": ["shutdown", "/s", "/t", "30"]},
        "darwin": {"lock": ["pmset", "displaysleepnow"], "sleep": ["pmset", "sleepnow"],
                   "restart": ["shutdown", "-r", "+1"], "shutdown": ["shutdown", "-h", "+1"]},
    }.get(sys.platform, {"lock": ["loginctl", "lock-session"], "sleep": ["systemctl", "suspend"],
                         "restart": ["shutdown", "-r", "+1"], "shutdown": ["shutdown", "-h", "+1"]})
    return table[action]


def power(action: str) -> None:
    subprocess.Popen(power_command(action), **_NO_WINDOW)


# ---- actions ----
def run_action(argv: list[str], timeout: int) -> dict[str, Any]:
    head = shutil.which(argv[0]) or argv[0]
    full = ["cmd.exe", "/d", "/c", head, *argv[1:]] if WIN and head.lower().endswith((".cmd", ".bat")) \
        else [head, *argv[1:]]
    try:
        r = _run(full, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "output": f"timed out after {timeout}s"}
    return {"exit_code": r.returncode, "output": (r.stdout + r.stderr)[-8000:]}


# ---- files ----
def resolve_under(path: str, roots: list[str]) -> Path:
    """Resolve `path` and require it to be inside one of the roots."""
    p = Path(path).resolve()
    for root in roots:
        r = Path(root).resolve()
        if p == r or p.is_relative_to(r):
            return p
    raise PermissionError("path is outside the shared folders")


def list_dir(p: Path, limit: int = 500) -> list[dict[str, Any]]:
    entries = []
    for child in p.iterdir():
        try:
            st = child.stat()
        except OSError:
            continue
        entries.append({"name": child.name, "path": str(child), "is_dir": child.is_dir(),
                        "size": st.st_size, "modified": st.st_mtime})
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return entries[:limit]
