"""Persistence: tasks, conversations and the hash-chained audit log.

`Store` is the interface the rest of the code depends on; `SqliteStore` is the
one backend today. A store is always opened with `open_store(cfg)`, which picks
the backend named by `[store] kind`, so another backend is a new class plus
`@register_store("kind")` and no caller changes.

Tasks are stored as a JSON document plus a few indexed columns, so adding a
field to `Task` never needs a migration.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from ..config import Config
from ..models import AuditEvent, Task, TaskStatus

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    requester TEXT NOT NULL,
    idempotency_key TEXT,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS tasks_created ON tasks(created_at);
CREATE UNIQUE INDEX IF NOT EXISTS tasks_idem ON tasks(requester, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    task_id TEXT,
    detail TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_task ON audit(task_id);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    data TEXT NOT NULL
);
"""

GENESIS = "0" * 64


def _audit_hash(prev: str, ts: float, actor: str, action: str, task_id: str | None, detail: str) -> str:
    payload = json.dumps([prev, ts, actor, action, task_id, detail], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


class Store(Protocol):
    """What a storage backend provides: exactly the calls the rest of the code makes."""

    def close(self) -> None: ...

    # ---- tasks ----
    def insert_task(self, task: Task) -> None: ...
    def save_task(self, task: Task) -> None: ...
    def get_task(self, task_id: str) -> Task | None: ...
    def find_idempotent(self, requester: str, key: str) -> Task | None: ...
    def list_tasks(self, statuses: Iterable[TaskStatus] | None = None, limit: int = 50,
                   before: float | None = None) -> list[Task]: ...
    def count_by_status(self) -> dict[str, int]: ...
    def delete_tasks_before(self, ts: float) -> list[str]: ...
    def usage(self, since: float) -> list[dict[str, Any]]: ...

    # ---- conversations (JSON documents, like tasks) ----
    def save_conversation(self, conv_id: str, status: str, created_at: float, data: str) -> None: ...
    def get_conversation(self, conv_id: str) -> str | None: ...
    def list_conversations(self, status: str | None = None, limit: int = 50) -> list[str]: ...

    # ---- audit (append-only, hash-chained) ----
    def audit(self, actor: str, action: str, task_id: str | None = None, /, **detail: Any) -> None: ...
    def list_audit(self, limit: int = 100, before_seq: int | None = None,
                   task_id: str | None = None) -> list[AuditEvent]: ...
    def verify_audit(self) -> dict[str, Any]: ...


StoreFactory = Callable[[Config], Store]
STORES: dict[str, StoreFactory] = {}


def register_store(kind: str) -> Callable[[StoreFactory], StoreFactory]:
    """Make a backend selectable with `[store] kind = "<kind>"`. The factory gets the whole config."""
    def deco(factory: StoreFactory) -> StoreFactory:
        STORES[kind] = factory
        return factory
    return deco


def open_store(cfg: Config) -> Store:
    """The one place a store is created from the config."""
    for module in cfg.plugins:  # a backend may live in a plugin, and the CLI opens a store without a service
        importlib.import_module(module)
    if cfg.store.kind not in STORES:
        raise ValueError(f"[store] unknown kind '{cfg.store.kind}' (known: {sorted(STORES)})")
    return STORES[cfg.store.kind](cfg)


class SqliteStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._lock = threading.RLock()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- tasks ----
    def insert_task(self, task: Task) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO tasks VALUES (?,?,?,?,?,?)",
                (task.id, task.status.value, task.created_at, task.requester,
                 task.packet.idempotency_key, task.model_dump_json()),
            )

    def save_task(self, task: Task) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE tasks SET status=?, data=? WHERE id=?",
                (task.status.value, task.model_dump_json(), task.id),
            )

    def get_task(self, task_id: str) -> Task | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM tasks WHERE id=?", (task_id,)).fetchone()
        return Task.model_validate_json(row["data"]) if row else None

    def find_idempotent(self, requester: str, key: str) -> Task | None:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM tasks WHERE requester=? AND idempotency_key=?", (requester, key)
            ).fetchone()
        return Task.model_validate_json(row["data"]) if row else None

    def list_tasks(self, statuses: Iterable[TaskStatus] | None = None, limit: int = 50,
                   before: float | None = None) -> list[Task]:
        q, args = "SELECT data FROM tasks WHERE 1=1", []
        if statuses:
            vals = [s.value for s in statuses]
            q += f" AND status IN ({','.join('?' * len(vals))})"
            args += vals
        if before is not None:
            q += " AND created_at < ?"
            args.append(before)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        return [Task.model_validate_json(r["data"]) for r in rows]

    def count_by_status(self) -> dict[str, int]:
        with self._lock:
            rows = self._db.execute("SELECT status, COUNT(*) c FROM tasks GROUP BY status").fetchall()
        return {r["status"]: r["c"] for r in rows}

    def delete_tasks_before(self, ts: float) -> list[str]:
        terminal = [s.value for s in TaskStatus if s not in
                    (TaskStatus.PENDING_APPROVAL, TaskStatus.QUEUED, TaskStatus.RUNNING)]
        marks = ",".join("?" * len(terminal))
        with self._lock:
            rows = self._db.execute(
                f"SELECT id FROM tasks WHERE created_at < ? AND status IN ({marks})", [ts, *terminal]
            ).fetchall()
            ids = [r["id"] for r in rows]
            self._db.executemany("DELETE FROM tasks WHERE id=?", [(i,) for i in ids])
        return ids

    def usage(self, since: float) -> list[dict[str, Any]]:
        """Metering: what each caller consumed on this node, per agent.

        Aggregated by SQLite straight from the JSON documents, so the (long)
        instructions and summaries are never loaded. Cost is the task's `cost_usd`,
        whichever agent ran it; tasks stored before that field existed only have
        Claude Code's `meta.total_cost_usd`, which still counts.
        """
        query = """
            SELECT requester,
                   json_extract(data, '$.packet.agent') AS agent,
                   COUNT(*) AS tasks,
                   SUM(status = 'succeeded') AS succeeded,
                   SUM(MAX(0, COALESCE(json_extract(data, '$.finished_at') - json_extract(data, '$.started_at'), 0))) AS run_seconds,
                   SUM(COALESCE(json_extract(data, '$.cost_usd'), json_extract(data, '$.meta.total_cost_usd'), 0)) AS cost_usd
            FROM tasks WHERE created_at >= ?
            GROUP BY requester, agent ORDER BY run_seconds DESC, requester, agent"""
        with self._lock:
            rows = self._db.execute(query, (since,)).fetchall()
        return [{"requester": r["requester"], "agent": r["agent"], "tasks": r["tasks"], "succeeded": r["succeeded"],
                 "run_seconds": round(r["run_seconds"], 1), "cost_usd": round(r["cost_usd"], 4)} for r in rows]

    # ---- conversations (JSON documents, like tasks) ----
    def save_conversation(self, conv_id: str, status: str, created_at: float, data: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO conversations VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status, data=excluded.data",
                (conv_id, status, created_at, data))

    def get_conversation(self, conv_id: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM conversations WHERE id=?", (conv_id,)).fetchone()
        return row["data"] if row else None

    def list_conversations(self, status: str | None = None, limit: int = 50) -> list[str]:
        q, args = "SELECT data FROM conversations", []
        if status:
            q += " WHERE status = ?"
            args.append(status)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            return [r["data"] for r in self._db.execute(q, args).fetchall()]

    # ---- audit (append-only, hash-chained) ----
    def audit(self, actor: str, action: str, task_id: str | None = None, /, **detail: Any) -> None:
        # Positional-only, so a detail key may be called "action" or "actor".
        d = json.dumps(detail, sort_keys=True, default=str, ensure_ascii=False)
        ts = time.time()
        with self._lock:
            row = self._db.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev = row["hash"] if row else GENESIS
            h = _audit_hash(prev, ts, actor, action, task_id, d)
            self._db.execute(
                "INSERT INTO audit (ts, actor, action, task_id, detail, prev_hash, hash) VALUES (?,?,?,?,?,?,?)",
                (ts, actor, action, task_id, d, prev, h),
            )

    def list_audit(self, limit: int = 100, before_seq: int | None = None,
                   task_id: str | None = None) -> list[AuditEvent]:
        q, args = "SELECT * FROM audit WHERE 1=1", []
        if before_seq is not None:
            q += " AND seq < ?"
            args.append(before_seq)
        if task_id:
            q += " AND task_id = ?"
            args.append(task_id)
        q += " ORDER BY seq DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        return [AuditEvent(**{**dict(r), "detail": json.loads(r["detail"])}) for r in rows]

    def verify_audit(self) -> dict[str, Any]:
        """Walk the chain; report the first row whose hash does not add up."""
        prev, n = GENESIS, 0
        with self._lock:
            rows = self._db.execute("SELECT * FROM audit ORDER BY seq").fetchall()
        for r in rows:
            expect = _audit_hash(prev, r["ts"], r["actor"], r["action"], r["task_id"], r["detail"])
            if r["prev_hash"] != prev or r["hash"] != expect:
                return {"ok": False, "events": n, "broken_at_seq": r["seq"]}
            prev, n = r["hash"], n + 1
        return {"ok": True, "events": n, "head": prev}


@register_store("sqlite")
def _sqlite_store(cfg: Config) -> SqliteStore:
    return SqliteStore(Path(cfg.data_dir) / "fleet.db")
