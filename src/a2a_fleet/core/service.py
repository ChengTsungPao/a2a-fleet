"""The local node: accepts delegations, governs them, runs them, records everything.

Transport-agnostic. REST, MCP and the CLI all go through `FleetService`
(wrapped by `fleet.Fleet` for multi-node routing).
"""
from __future__ import annotations

import importlib
import logging
import os
import platform
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .. import __version__
from ..agents import Invocation, load_adapters
from ..auth import Principal
from ..bots import build_bots, start_polling
from ..config import Config
from ..models import TERMINAL, Approval, ApprovalDecision, DelegationPacket, LogChunk, Task, TaskStatus
from .memory import MemoryError_, MemoryResolver
from .notify import NotificationHub
from .policy import PolicyEngine, PolicyError
from .store import Store

log = logging.getLogger("a2a_fleet.core.service")

MAX_LOG_CHUNK = 1_000_000
# Prompts go to agents as UTF-8 and their output is read as UTF-8. A Python-based
# agent on Windows would otherwise use the ANSI code page and garble non-ASCII text.
# These are defaults: the node's own environment or the agent's `env` can override them.
UTF8_ENV = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def originator(name: str) -> str:
    """Who a request really came from: the last hop of "node>...>originator"."""
    return name.rsplit(">", 1)[-1]


def whole_characters(data: bytes, at_start_of_file: bool, at_end_of_file: bool) -> tuple[int, bytes]:
    """Trim a byte slice of UTF-8 text to whole characters.

    A chunk boundary can fall inside a multi-byte character (every CJK character
    is three bytes). Returns (bytes skipped at the front, the trimmed slice): a
    partial character at the front belongs to the previous chunk, one at the end
    is left for the next chunk.
    """
    skipped = 0
    if not at_start_of_file:
        while skipped < min(3, len(data)) and 0x80 <= data[skipped] <= 0xBF:  # continuation bytes
            skipped += 1
    data = data[skipped:]
    if not at_end_of_file:
        for cut in range(1, min(4, len(data)) + 1):  # look back for a lead byte with too few followers
            lead = data[-cut]
            if lead >= 0xC0:
                needed = 2 if lead < 0xE0 else 3 if lead < 0xF0 else 4
                if cut < needed:
                    data = data[:-cut]
                break
            if lead < 0x80:
                break
    return skipped, data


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


class FleetService:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        for module in cfg.plugins:
            importlib.import_module(module)
        self.log_dir = Path(cfg.data_dir) / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.store = Store(Path(cfg.data_dir) / "fleet.db")
        self.policy = PolicyEngine(cfg)
        self.memory = MemoryResolver(cfg.memory)
        self.bots = build_bots(self)  # chat platforms that notify and take approvals
        self.notify = NotificationHub(cfg, self.bots)
        self.adapters = load_adapters(cfg.agents)
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.RLock()
        self._cancel: dict[str, threading.Event] = {}
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()

    # ---- lifecycle ----
    def start(self) -> None:
        for t in self.store.list_tasks([TaskStatus.RUNNING], limit=1000):
            self._finish(t, TaskStatus.INTERRUPTED, error="daemon restarted while the task was running")
        for t in reversed(self.store.list_tasks([TaskStatus.QUEUED], limit=1000)):
            self._queue.put(t.id)
        for i in range(self.cfg.max_concurrent_tasks):
            self._spawn(self._worker, f"fleet-worker-{i}")
        self._spawn(self._janitor, "fleet-janitor")
        start_polling(self.bots)
        self.store.audit("system", "node.started", version=__version__)

    def stop(self) -> None:
        self._stop.set()
        for bot in self.bots.values():
            bot.stop()
        for ev in list(self._cancel.values()):
            ev.set()
        for _ in self._threads:
            self._queue.put(None)
        for t in self._threads:
            t.join(timeout=20)
        self.store.close()

    def _spawn(self, target, name: str) -> None:
        t = threading.Thread(target=target, name=name, daemon=True)
        t.start()
        self._threads.append(t)

    # ---- commands ----
    def submit(self, packet: DelegationPacket, caller: Principal) -> Task:
        caller.require("run")
        with self._lock:  # the idempotency check and the insert below must not interleave
            return self._submit(packet, caller)

    def _submit(self, packet: DelegationPacket, caller: Principal) -> Task:
        if packet.idempotency_key:
            existing = self.store.find_idempotent(caller.name, packet.idempotency_key)
            if existing:
                return existing
        try:
            workdir = self.policy.resolve_workdir(packet)
            self.memory.validate(packet.memory_ref)  # a typo is a 422 now, not a failed task later
        except (PolicyError, MemoryError_) as e:
            self.store.audit(caller.name, "task.refused", agent=packet.agent,
                             workdir=packet.workdir, reason=str(e))
            raise PolicyError(str(e)) from e
        decision = self.policy.evaluate(packet, caller.name, workdir)
        status = {"allow": TaskStatus.QUEUED, "deny": TaskStatus.REJECTED,
                  "require_approval": TaskStatus.PENDING_APPROVAL}[decision.effect]
        task = Task(node=self.cfg.node_name, status=status, packet=packet, workdir=workdir,
                    requester=caller.name, policy_rule=decision.rule)
        if status is TaskStatus.REJECTED:
            task.error = f"denied by policy rule '{decision.rule}'"
            task.finished_at = time.time()
        if status is TaskStatus.PENDING_APPROVAL:
            task.approval_expires_at = time.time() + self.cfg.policy.approval_ttl_s
        self.store.insert_task(task)
        self.store.audit(caller.name, "task.submitted", task.id, agent=packet.agent, workdir=workdir,
                         effect=decision.effect, rule=decision.rule,
                         instruction=packet.instruction[:500], memory_ref=packet.memory_ref)
        if status is TaskStatus.QUEUED:
            self._queue.put(task.id)
        elif status is TaskStatus.PENDING_APPROVAL:
            self._emit("approval.requested", task)
        return task

    def get(self, task_id: str) -> Task:
        task = self.store.get_task(task_id)
        if task is None:
            raise NotFound(f"no task '{task_id}' on node '{self.cfg.node_name}'")
        return task

    def list(self, statuses: list[TaskStatus] | None = None, limit: int = 50,
             before: float | None = None) -> list[Task]:
        return self.store.list_tasks(statuses, min(max(limit, 1), 500), before)

    def decide(self, task_id: str, decision: ApprovalDecision, caller: Principal) -> Task:
        caller.require("approve")
        with self._lock:
            task = self.get(task_id)
            if task.status is not TaskStatus.PENDING_APPROVAL:
                raise Conflict(f"task is '{task.status.value}', not pending approval")
            if task.approval_expires_at and task.approval_expires_at < time.time():
                # the janitor sweeps every 30s; do not let a decision slip through that gap
                self._finish(task, TaskStatus.EXPIRED, error="approval did not arrive in time")
                raise Conflict("the approval window for this task has expired")
            # Compare originators: "desktop>phone" and "phone" are the same requester.
            if originator(task.requester) == originator(caller.name) and not self.cfg.auth.allow_self_approval:
                self.store.audit(caller.name, "approval.refused", task.id, reason="self-approval")
                raise PermissionError("a requester cannot approve their own task")
            task.approval = Approval(decision=decision.decision, decided_by=caller.name,
                                     decided_at=time.time(), reason=decision.reason)
            if decision.decision == "approve":
                task.status = TaskStatus.QUEUED
            else:
                task.status, task.finished_at = TaskStatus.REJECTED, time.time()
                task.error = f"rejected by {caller.name}" + (f": {decision.reason}" if decision.reason else "")
            self.store.save_task(task)
            action = "task.approved" if decision.decision == "approve" else "task.rejected"
            self.store.audit(caller.name, action, task.id, reason=decision.reason)
        if task.status is TaskStatus.QUEUED:
            self._queue.put(task.id)
        else:
            self._emit("task.finished", task)
        return task

    def cancel(self, task_id: str, caller: Principal) -> Task:
        caller.require("run")
        with self._lock:
            task = self.get(task_id)
            if task.requester != caller.name and "admin" not in caller.scopes:
                raise PermissionError("only the requester or an admin can cancel this task")
            if task.status in TERMINAL:
                return task
            self.store.audit(caller.name, "task.cancel_requested", task.id)
            if task.status is TaskStatus.RUNNING:
                signal_ = self._cancel.get(task.id)  # gone if the task finished a moment ago
                if signal_:
                    signal_.set()
                return task
            return self._finish(task, TaskStatus.CANCELLED, error=f"cancelled by {caller.name}")

    def read_log(self, task_id: str, offset: int = 0, limit: int = 65536,
                 stream: str = "stdout") -> LogChunk:
        task = self.get(task_id)
        if stream not in ("stdout", "stderr"):
            raise ValueError("stream must be 'stdout' or 'stderr'")
        path = self._log_path(task_id, stream)
        size = path.stat().st_size if path.exists() else 0
        limit = min(max(limit, 1), MAX_LOG_CHUNK)
        if offset < 0:  # negative offset = tail
            offset = max(0, size + offset)
        offset = min(offset, size)
        data = b""
        if size:
            with open(path, "rb") as f:
                f.seek(offset)
                data = f.read(limit)
        skipped, data = whole_characters(data, at_start_of_file=offset == 0, at_end_of_file=offset + len(data) >= size)
        nxt = offset + skipped + len(data)
        return LogChunk(task_id=task_id, stream=stream, offset=offset, next_offset=nxt,
                        eof=task.status in TERMINAL and nxt >= size,
                        text=data.decode("utf-8", errors="replace"))

    def node_info(self) -> dict[str, Any]:
        counts = self.store.count_by_status()
        return {
            "name": self.cfg.node_name, "version": __version__, "online": True,
            "kind": self.cfg.node_kind, "url": self.cfg.public_url,
            "labels": sorted({*self.cfg.labels, platform.system().lower(), self.cfg.node_kind}),
            "cloud": self.cfg.cloud.model_dump() if self.cfg.cloud else None,
            "remote": list(self.cfg.remote.features) if self.cfg.remote.enabled else [],
            "platform": platform.system(), "hostname": platform.node(),
            "max_concurrent_tasks": self.cfg.max_concurrent_tasks,
            "running": counts.get("running", 0), "queued": counts.get("queued", 0),
            "pending_approval": counts.get("pending_approval", 0),
            "default_workdir": self.cfg.default_workdir,
            "agents": [{"name": n, "kind": a.cfg.kind, "available": a.available(),
                        **({"actions": sorted(a.cfg.actions)} if a.cfg.actions else {})}
                       for n, a in self.adapters.items()],
        }

    # ---- execution ----
    def _log_path(self, task_id: str, stream: str) -> Path:
        return self.log_dir / f"{task_id}.{'out' if stream == 'stdout' else 'err'}"

    def _emit(self, event: str, task: Task) -> None:
        threading.Thread(target=self.notify.emit, args=(event, task), daemon=True).start()

    def _finish(self, task: Task, status: TaskStatus, **fields: Any) -> Task:
        task.status, task.finished_at = status, time.time()
        for k, v in fields.items():
            setattr(task, k, v)
        self.store.save_task(task)
        self.store.audit("system", "task.finished", task.id, status=status.value,
                         exit_code=task.exit_code, session_id=task.session_id)
        self._emit("task.finished", task)
        return task

    def _worker(self) -> None:
        while True:
            task_id = self._queue.get()
            if task_id is None:
                return
            try:
                self._run(task_id)
            except Exception:
                log.exception("worker crashed on %s", task_id)

    def _run(self, task_id: str) -> None:
        """One task, start to finish: claim it, run the agent, record the outcome."""
        claimed = self._claim(task_id)
        if claimed is None:
            return  # cancelled while queued
        task, cancel = claimed
        adapter = self.adapters[task.packet.agent]
        out, err = self._log_path(task_id, "stdout"), self._log_path(task_id, "stderr")
        timeout = task.packet.timeout_s or adapter.cfg.timeout_s or self.cfg.default_timeout_s
        try:
            prompt = self.memory.build_prompt(task.packet.instruction, task.packet.memory_ref)
            stopped, task.exit_code = self._execute(task, adapter.build(task, prompt), out, err, timeout, cancel)
            if stopped is None:
                result = adapter.parse(out, err, task.exit_code)
                outcome = TaskStatus.SUCCEEDED if result.ok else TaskStatus.FAILED
                task.summary = result.summary[: self.cfg.summary_max_chars]
                task.session_id = result.session_id
                task.meta.update(result.meta)
                if not result.ok:
                    task.error = f"agent exited with code {task.exit_code}"
            else:
                outcome = stopped
                task.error = {TaskStatus.TIMED_OUT: f"timed out after {timeout}s",
                              TaskStatus.CANCELLED: "cancelled",
                              TaskStatus.INTERRUPTED: "daemon stopped"}[stopped]
        except Exception as e:  # bad memory ref, missing executable, unreadable output, ...
            outcome, task.error = TaskStatus.FAILED, f"{type(e).__name__}: {e}"
        finally:
            self._cancel.pop(task_id, None)
        with self._lock:
            self._finish(task, outcome)

    def _claim(self, task_id: str) -> tuple[Task, threading.Event] | None:
        """Move a queued task to running and register its cancel signal."""
        with self._lock:
            task = self.store.get_task(task_id)
            if task is None or task.status is not TaskStatus.QUEUED:
                return None
            cancel = self._cancel[task_id] = threading.Event()
            task.status, task.started_at = TaskStatus.RUNNING, time.time()
            self.store.save_task(task)
            self.store.audit("system", "task.started", task.id)
        return task, cancel

    def _execute(self, task: Task, inv: Invocation, out: Path, err: Path, timeout: float,
                 cancel: threading.Event) -> tuple[TaskStatus | None, int]:
        """Run the agent process to the end, or stop it on cancel / timeout.

        Returns (why it was stopped, or None if it ended by itself; exit code).
        Output goes straight to the log files, so it never passes through memory.
        """
        own_group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
                     if sys.platform == "win32" else {"start_new_session": True})  # so the whole tree can be killed
        with open(out, "wb") as fo, open(err, "wb") as fe:
            proc = subprocess.Popen(
                inv.argv, cwd=task.workdir, stdout=fo, stderr=fe,
                stdin=subprocess.PIPE if inv.stdin is not None else subprocess.DEVNULL,
                env={**UTF8_ENV, **os.environ, **inv.env, "FLEET_TASK_ID": task.id, "FLEET_NODE": task.node}, **own_group)
            if inv.stdin is not None:
                threading.Thread(target=_feed, args=(proc, inv.stdin), daemon=True).start()
            deadline = time.time() + timeout
            while True:
                try:
                    proc.wait(timeout=0.25)
                    return None, proc.returncode
                except subprocess.TimeoutExpired:
                    if cancel.is_set():
                        stopped = TaskStatus.INTERRUPTED if self._stop.is_set() else TaskStatus.CANCELLED
                    elif time.time() > deadline:
                        stopped = TaskStatus.TIMED_OUT
                    else:
                        continue
                    kill_tree(proc)
                    proc.wait(timeout=30)
                    return stopped, proc.returncode

    # ---- housekeeping ----
    def sweep(self, now: float | None = None) -> None:
        now = now or time.time()
        with self._lock:
            for t in self.store.list_tasks([TaskStatus.PENDING_APPROVAL], limit=1000):
                if t.approval_expires_at and t.approval_expires_at < now:
                    self._finish(t, TaskStatus.EXPIRED, error="approval did not arrive in time")
        for task_id in self.store.delete_tasks_before(now - self.cfg.retention_days * 86400):
            for stream in ("stdout", "stderr"):
                self._log_path(task_id, stream).unlink(missing_ok=True)

    def _janitor(self) -> None:
        while not self._stop.wait(30):
            try:
                self.sweep()
            except Exception:
                log.exception("sweep failed")


def _feed(proc: subprocess.Popen, text: str) -> None:
    try:
        proc.stdin.write(text.encode("utf-8"))
        proc.stdin.close()
    except OSError:
        pass  # the agent exited without reading its prompt
