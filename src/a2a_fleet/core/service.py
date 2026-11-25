"""The local node: accepts delegations, governs them, runs them, records everything.

Transport-agnostic. REST, MCP and the CLI all go through `FleetService`
(wrapped by `fleet.Fleet` for multi-node routing).
"""
from __future__ import annotations

import logging
import os
import platform
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .. import __version__
from ..agents import load_adapters
from ..auth import Principal, originator
from ..config import AgentConfig, Config
from ..models import TERMINAL, Approval, ApprovalDecision, DelegationPacket, LogChunk, Task, TaskStatus
from .errors import Conflict, NotFound, Refused
from .memory import MemoryResolver
from .notify import NotificationHub
from .policy import PolicyEngine
from .process import CANCELLED, TIMED_OUT, run_process
from .store import open_store

log = logging.getLogger("a2a_fleet.core.service")

MAX_LOG_CHUNK = 1_000_000
# Prompts go to agents as UTF-8 and their output is read as UTF-8. A Python-based
# agent on Windows would otherwise use the ANSI code page and garble non-ASCII text.
# These are defaults: the node's own environment or the agent's `env` can override them.
UTF8_ENV = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
STOP_REASONS = {CANCELLED: TaskStatus.CANCELLED, TIMED_OUT: TaskStatus.TIMED_OUT}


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


class FleetService:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.started_at = time.time()  # reported, so a peer can tell whether this node was restarted
        self.log_dir = Path(cfg.data_dir) / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.store = open_store(cfg)
        self.policy = PolicyEngine(cfg)
        self.memory = MemoryResolver(cfg.memory)
        self.notify = NotificationHub(cfg)
        self.adapters = load_adapters(cfg.agents)
        # Extra conditions a request must meet, added by optional features. Each is
        # called with (packet, caller) and refuses by raising PolicyError (or another
        # `Refused`, such as QuotaExceeded). Core knows nothing about what they check.
        self.admission_checks: list[Callable[[DelegationPacket, Principal], None]] = []
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.RLock()
        self._cancel: dict[str, threading.Event] = {}
        # One task at a time per agent session: two runs resuming the same session both
        # "succeed", but the agent keeps only one of the two turns (seen with Claude Code).
        self._session_holder: dict[tuple[str, str], str] = {}  # (agent, session) -> running task
        self._session_waiting: dict[tuple[str, str], list[str]] = {}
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
        self.store.audit("system", "node.started", version=__version__)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:  # with _claim's check of _stop, no task can start after this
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
            for check in self.admission_checks:  # optional features (quotas, ...) may refuse here
                check(packet, caller)
        except Refused as e:  # policy, memory_ref, quota: each keeps its own status
            self.store.audit(caller.name, "task.refused", agent=packet.agent,
                             workdir=packet.workdir, reason=str(e))
            raise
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
            raise Refused("stream must be 'stdout' or 'stderr'")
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
        # While the task runs, the file's current end may split a character the agent
        # is still writing; only a finished task's file really ends there.
        at_end = task.status in TERMINAL and offset + len(data) >= size
        skipped, data = whole_characters(data, at_start_of_file=offset == 0, at_end_of_file=at_end)
        nxt = offset + skipped + len(data)
        return LogChunk(task_id=task_id, stream=stream, offset=offset, next_offset=nxt,
                        eof=task.status in TERMINAL and nxt >= size,
                        text=data.decode("utf-8", errors="replace"))

    # The pc_remote features this node serves. Set by whoever mounts pc_remote
    # (app.py); core itself knows nothing about that package.
    remote_features: list[str] = []

    def add_agent(self, kind: str) -> None:
        """Offer an agent kind from now on, with its defaults (Settings, after installing its CLI).
        An agent of that kind configured already is left as it is."""
        with self._lock:
            if any(ac.kind == kind for ac in self.cfg.agents.values()):
                return
            agents = {**self.cfg.agents, kind: AgentConfig(kind=kind)}
            self.adapters = load_adapters(agents)  # replaced whole: a running task keeps the adapter it has
            self.cfg.agents = agents
        self.store.audit("system", "agent.added", agent=kind)

    def node_info(self) -> dict[str, Any]:
        counts = self.store.count_by_status()
        return {
            "name": self.cfg.node_name, "version": __version__, "online": True, "started_at": self.started_at,
            "kind": self.cfg.node_kind, "url": self.cfg.public_url,
            "labels": sorted({*self.cfg.labels, platform.system().lower(), self.cfg.node_kind}),
            "cloud": self.cfg.cloud.model_dump() if self.cfg.cloud else None,
            "remote": self.remote_features,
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
        out, err = self._log_path(task_id, "stdout"), self._log_path(task_id, "stderr")
        try:
            # inside the try: an agent removed from the config since the task was queued must
            # fail the task (and free its session), not leave it running forever
            adapter = self.adapters[task.packet.agent]
            timeout = task.packet.timeout_s or adapter.cfg.timeout_s or self.cfg.default_timeout_s
            prompt = self.memory.build_prompt(task.packet.instruction, task.packet.memory_ref)
            inv = adapter.build(task, prompt)
            env = {**UTF8_ENV, **self._agent_environ(), **inv.env, "FLEET_TASK_ID": task.id, "FLEET_NODE": task.node}
            why, task.exit_code = run_process(inv.argv, inv.stdin, task.workdir, env, out, err, timeout, cancel)
            stopped = STOP_REASONS[why] if why else None
            if stopped is TaskStatus.CANCELLED and self._stop.is_set():
                stopped = TaskStatus.INTERRUPTED  # the node is shutting down; the caller did not cancel
            if stopped is None:
                result = adapter.parse(out, err, task.exit_code)
                outcome = TaskStatus.SUCCEEDED if result.ok else TaskStatus.FAILED
                task.summary = result.summary[: self.cfg.summary_max_chars]
                task.session_id = result.session_id
                task.cost_usd = result.cost_usd
                task.meta.update(result.meta)
                if not result.ok:  # exit code 0 and still not done: refused a permission, or an error event
                    task.error = (f"agent exited with code {task.exit_code}" if task.exit_code
                                  else "the agent stopped without finishing; see the result")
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
            self._release_session(task)

    def _secret_env_names(self) -> set[str]:
        """Environment variables that hold this node's own credentials."""
        cfg = self.cfg
        names = {"FLEET_TOKEN"}
        names.update(p.token_env for p in cfg.peers)
        names.update(u.token_env for u in cfg.uplinks)
        names.update(m.token_env for m in cfg.memory)
        for n in cfg.notifiers.values():
            names.update((n.secret_env, n.bot_token_env))
        return {x for x in names if x}

    def _agent_environ(self) -> dict[str, str]:
        """The node's environment minus its credentials.

        Agents need PATH, HOME, APPDATA and the like, so everything else is passed
        on. This only keeps the node's tokens out of the agent's environment: the
        agent still runs as the same OS user and can read whatever that user can.
        """
        fold = str.upper if os.name == "nt" else str  # Windows variable names ignore case
        secret = {fold(x) for x in self._secret_env_names()}
        return {k: v for k, v in os.environ.items() if fold(k) not in secret}

    def _claim(self, task_id: str) -> tuple[Task, threading.Event] | None:
        """Move a queued task to running and register its cancel signal.

        Once the node is stopping nothing new starts: queued tasks stay queued
        and run after the next start."""
        with self._lock:
            if self._stop.is_set():
                return None
            task = self.store.get_task(task_id)
            if task is None or task.status is not TaskStatus.QUEUED:
                return None
            key = self._session_key(task)
            if key:
                holder = self._session_holder.get(key)
                if holder and holder != task_id:  # stays queued; started again when the holder ends
                    self._session_waiting.setdefault(key, []).append(task_id)
                    if task.meta.get("waiting_for") != holder:
                        task.meta["waiting_for"] = holder
                        self.store.save_task(task)
                    return None
                self._session_holder[key] = task_id
                task.meta.pop("waiting_for", None)
            cancel = self._cancel[task_id] = threading.Event()
            task.status, task.started_at = TaskStatus.RUNNING, time.time()
            self.store.save_task(task)
            self.store.audit("system", "task.started", task.id)
        return task, cancel

    @staticmethod
    def _session_key(task: Task) -> tuple[str, str] | None:
        s = task.packet.resume_session
        return (task.packet.agent, s) if s else None

    def _release_session(self, task: Task) -> None:
        """Called with the lock held when a task ends: let the tasks waiting for its session
        try again (all of them, so one cancelled meanwhile cannot strand the rest)."""
        key = self._session_key(task)
        if key and self._session_holder.get(key) == task.id:
            del self._session_holder[key]
            for waiting in self._session_waiting.pop(key, []):
                self._queue.put(waiting)

    @staticmethod
    def thread_key(task: Task) -> str:
        """The thread a task belongs to: its agent session, or the task alone when the agent
        reported none (yet). A session is started by a task without `resume_session` (its id
        is known once the agent reports it) and continued by tasks that pass that id back; a
        continuing turn stays with the session it continued (the same key the session lock uses)."""
        sid = task.packet.resume_session or task.session_id
        return f"{task.packet.agent}:{sid}" if sid else f"task:{task.id}"

    def _thread_tasks(self, limit: int) -> dict[str, list[Task]]:
        """This node's last `limit` tasks by thread, newest first. A conversation's turns are
        left out: the conversation (on the node hosting it) is their thread."""
        out: dict[str, list[Task]] = {}
        for t in self.store.list_tasks(None, limit):  # newest first
            if not t.packet.labels.get("conversation"):
                out.setdefault(self.thread_key(t), []).append(t)
        return out

    def threads(self, limit: int = 500) -> list[dict[str, Any]]:
        """One row per thread: who ran what, how many turns, the latest result, and whether a
        turn is running or waiting for an approval."""
        rows = []
        for key, tasks in self._thread_tasks(limit).items():
            last, first = tasks[0], tasks[-1]
            statuses = {t.status for t in tasks}
            requesters = list(dict.fromkeys(t.requester for t in reversed(tasks)))
            rows.append({
                "key": key, "node": self.cfg.node_name, "agent": last.packet.agent,
                "session_id": next((t.session_id or t.packet.resume_session for t in tasks
                                    if t.session_id or t.packet.resume_session), None),
                "workdir": last.workdir, "title": first.packet.instruction[:200], "turns": len(tasks),
                "first_at": first.created_at, "last_at": last.created_at, "last_task": last.id,
                "last_status": last.status.value, "last_summary": (last.summary or last.error or "")[:300],
                "requesters": requesters,
                "in_use": bool(statuses & {TaskStatus.RUNNING, TaskStatus.QUEUED}),
                "pending_approval": [t.id for t in tasks if t.status is TaskStatus.PENDING_APPROVAL]})
        return rows

    def thread(self, key: str, limit: int = 500) -> tuple[str, list[Task]]:
        """The turns of one thread, oldest first, with the thread's current key: a task that
        was alone ("task:<id>") moves to its session's thread once the agent reports one."""
        threads = self._thread_tasks(limit)
        if key not in threads and key.startswith("task:"):
            task = self.store.get_task(key[5:])
            key = self.thread_key(task) if task else key
        if key not in threads:
            raise NotFound(f"no thread '{key}' on node '{self.cfg.node_name}'")
        return key, threads[key][::-1]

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
