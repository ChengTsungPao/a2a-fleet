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


_PS = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]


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


STATUS_TTL_S = 2.0  # several open pages share one sample
PROCESS_TTL_S = 20.0  # how stale the process ranking may get before it is re-sampled
_status_cache: tuple[float, dict[str, Any]] | None = None
_status_lock = threading.Lock()


def status() -> dict[str, Any]:
    """Machine status: load, memory, disks, battery, GPUs, and the busiest processes."""
    global _status_cache
    with _status_lock:
        if _status_cache and time.monotonic() - _status_cache[0] < STATUS_TTL_S:
            return _status_cache[1]
        fresh = _sample_status()
        _status_cache = (time.monotonic(), fresh)
        return fresh


def _snapshot_processes() -> list[tuple[int, str, float | None, int]]:
    """Every process as (pid, name, CPU seconds used so far or None, resident bytes).

    On Windows this asks PowerShell in a child process. Querying each process
    through psutil there takes milliseconds apiece *while holding the
    interpreter lock*, which froze the whole server for seconds on a machine
    with ~900 processes; a child process costs under a second and blocks nothing.
    """
    if WIN:
        script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $inv=[Globalization.CultureInfo]::InvariantCulture; "
                  "Get-Process | ForEach-Object { $c = if ($null -ne $_.CPU) { $_.CPU.ToString($inv) } else { '' }; "
                  "'{0}|{1}|{2}|{3}' -f $_.Id, $_.ProcessName, $c, $_.WorkingSet64 }")
        rows = []
        for line in _run([*_PS, script], timeout=60).stdout.splitlines():
            pid, _, rest = line.partition("|")
            name, cpu, rss = (rest.rsplit("|", 2) + ["", ""])[:3]
            if pid.isdigit() and int(pid):
                rows.append((int(pid), name or "?", float(cpu) if cpu else None, int(rss) if rss.isdigit() else 0))
        return rows
    rows = []
    for proc in psutil.process_iter(["pid", "name", "cpu_times", "memory_info"]):
        info = proc.info
        if info["pid"]:
            times = info["cpu_times"]
            rows.append((info["pid"], info["name"] or "?", times.user + times.system if times else None,
                         info["memory_info"].rss if info["memory_info"] else 0))
    return rows


class ProcessRanking:
    """The busiest processes, measured off the request path.

    One background pass at a time takes a snapshot of CPU seconds per process
    and compares it with the previous snapshot. Requests get the last finished
    ranking immediately; until a second pass can measure CPU, the ranking is
    by memory.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._previous: dict[int, float] = {}  # pid -> CPU seconds at the last pass
        self._previous_at = 0.0
        self._ranking: list[dict[str, Any]] = []
        self._ranked_at: float | None = None
        self._sampling = False

    def get(self) -> tuple[list[dict[str, Any]], float | None]:
        """(ranking, its age in seconds or None if no pass has finished). Never waits for sampling."""
        with self._lock:
            age = None if self._ranked_at is None else time.monotonic() - self._ranked_at
            if not self._sampling and (age is None or age > PROCESS_TTL_S):
                self._sampling = True
                threading.Thread(target=self._sample, name="pc-remote-processes", daemon=True).start()
            return self._ranking, age

    def _sample(self) -> None:
        try:
            now, cores = time.monotonic(), psutil.cpu_count() or 1
            elapsed, current, rows = now - self._previous_at, {}, []
            for pid, name, used, rss in _snapshot_processes():
                before = self._previous.get(pid)
                cpu = 0.0
                if used is not None:
                    current[pid] = used
                    if before is not None and elapsed > 0:
                        cpu = max(0.0, used - before) / elapsed / cores * 100
                rows.append({"pid": pid, "name": name, "cpu_percent": round(cpu, 1), "memory_mb": round(rss / 2**20)})
            rows.sort(key=lambda r: (r["cpu_percent"], r["memory_mb"]), reverse=True)
            with self._lock:
                self._previous, self._previous_at = current, now
                self._ranking, self._ranked_at = rows[:8], time.monotonic()
        except Exception:  # a failed pass keeps the previous ranking; the next request retries
            pass
        finally:
            with self._lock:
                self._sampling = False


_processes = ProcessRanking()


def _sample_status() -> dict[str, Any]:
    cores = psutil.cpu_count() or 1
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
    top, age = _processes.get()
    return {
        "hostname": platform.node(), "platform": platform.system(), "release": platform.release(),
        "uptime_s": int(time.time() - psutil.boot_time()),
        # measured over a short fixed window, so it means the same on every request
        "cpu": {"percent": psutil.cpu_percent(interval=0.2), "cores": cores},
        "memory": {"total_gb": round(mem.total / 2**30, 1), "used_gb": round(mem.used / 2**30, 1),
                   "percent": mem.percent},
        "disks": disks,
        "battery": ({"percent": round(battery.percent), "plugged": bool(battery.power_plugged)}
                    if battery else None),
        "gpus": _gpus(),
        "top_processes": top,
        "top_processes_age_s": None if age is None else round(age, 1),  # None: the first sample is still running
    }


# ---- clipboard ----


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


def _copy(argv: list[str], text: str, timeout: int = 15) -> None:
    """Feed text to a clipboard copy tool. Its output is not captured: xclip and wl-copy
    fork a child that keeps owning the selection and would hold captured pipes open."""
    try:
        r = subprocess.run(argv, input=text, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"{argv[0]} timed out setting the clipboard") from e
    if r.returncode != 0:
        raise RuntimeError(f"{argv[0]} failed to set the clipboard (exit code {r.returncode})")


def clipboard_set(text: str) -> None:
    if WIN:
        # Set-Clipboard rejects an empty value, so empty text clears the clipboard instead.
        try:
            r = _run([*_PS, "[Console]::InputEncoding=[Text.Encoding]::UTF8; $t=[Console]::In.ReadToEnd(); "
                            "if ($t.Length) { Set-Clipboard -Value $t } else { "
                            "Add-Type -AssemblyName System.Windows.Forms; [Windows.Forms.Clipboard]::Clear() }"],
                     input_text=text)
        except subprocess.TimeoutExpired as e:
            raise RuntimeError("powershell timed out setting the clipboard") from e
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "could not set the clipboard")
    elif MAC:
        _copy(["pbcopy"], text)
    elif shutil.which("wl-copy"):
        _copy(["wl-copy"], text)
    elif shutil.which("xclip"):
        _copy(["xclip", "-selection", "clipboard"], text)
    else:
        raise Unsupported("no clipboard tool found (install wl-clipboard or xclip)")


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
