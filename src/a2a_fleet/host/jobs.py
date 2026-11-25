"""Installs that run in the background while the Settings page watches: one per name at a time,
with their output kept so the page can show what happened."""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Callable


class Jobs:
    def __init__(self, log_dir: Path):
        self.log_dir = log_dir
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def start(self, name: str, steps: list[list[str]], on_success: Callable[[], None] | None = None) -> dict:
        """Run the commands one after another, stopping at the first failure; refuse while a job of
        the same name runs. `on_success` runs when every step exited with 0."""
        with self._lock:
            if self._jobs.get(name, {}).get("state") == "running":
                raise RuntimeError(f"{name} is already running")
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log = self.log_dir / f"{name}.log"
            log.write_text("", encoding="utf-8")
            job = self._jobs[name] = {"name": name, "state": "running", "started_at": time.time(),
                                      "finished_at": None, "exit_code": None, "log": str(log)}
        threading.Thread(target=self._run, args=(job, steps, log, on_success), daemon=True).start()
        return self.get(name)

    def _run(self, job: dict, steps: list[list[str]], log: Path, on_success) -> None:
        code = 0
        try:
            with open(log, "ab") as out:
                for argv in steps:
                    code = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                          timeout=1800).returncode
                    if code != 0:
                        break
            if code == 0 and on_success:
                on_success()
        except Exception as e:  # a missing shell, a timeout, a failing on_success: shown on the page
            code = -1
            with open(log, "a", encoding="utf-8") as out:
                out.write(f"\n{type(e).__name__}: {e}\n")
        with self._lock:
            job.update(state="succeeded" if code == 0 else "failed", exit_code=code, finished_at=time.time())

    def get(self, name: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(name)
            if job is None:
                return None
            out = dict(job)
        text = Path(out.pop("log")).read_text(encoding="utf-8", errors="replace")
        out["output"] = text[-4000:]
        return out

    def all(self) -> list[dict]:
        return [j for j in (self.get(n) for n in list(self._jobs)) if j]
