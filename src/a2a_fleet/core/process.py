"""Running an agent as a child process: start it, feed it, and stop its whole tree.

Everything operating-system specific about task execution lives here, so the
service only deals in outcomes.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

CANCELLED, TIMED_OUT = "cancelled", "timed_out"  # why run_process stopped the process


def kill_tree(proc: subprocess.Popen) -> None:
    """Agents spawn children (node, shells, test runners); kill the whole tree."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=15)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        proc.kill()


def _feed(proc: subprocess.Popen, text: str) -> None:
    try:
        proc.stdin.write(text.encode("utf-8"))
        proc.stdin.close()
    except OSError:
        pass  # the agent exited without reading its prompt


def run_process(argv: list[str], stdin: str | None, cwd: str | None, env: dict[str, str], out: Path, err: Path,
                timeout: float, cancel: threading.Event) -> tuple[str | None, int]:
    """Run to the end, or stop the process tree on cancel / timeout.

    Returns (CANCELLED, TIMED_OUT or None if it ended by itself; exit code).
    Output goes straight to the two files, so it never passes through memory.
    """
    own_group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
                 if sys.platform == "win32" else {"start_new_session": True})  # so the whole tree can be killed
    with open(out, "wb") as fo, open(err, "wb") as fe:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=fo, stderr=fe, env=env,
                                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, **own_group)
        if stdin is not None:  # on a thread: a large prompt must not block while the agent is still starting
            threading.Thread(target=_feed, args=(proc, stdin), daemon=True).start()
        deadline = time.time() + timeout
        while True:
            try:
                proc.wait(timeout=0.25)
                return None, proc.returncode
            except subprocess.TimeoutExpired:
                why = CANCELLED if cancel.is_set() else TIMED_OUT if time.time() > deadline else None
                if why:
                    kill_tree(proc)
                    proc.wait(timeout=30)
                    return why, proc.returncode
