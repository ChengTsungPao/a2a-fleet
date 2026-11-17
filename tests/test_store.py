"""The storage seam: one factory, a registry of backends, and cost metering for every agent."""
import time

import pytest
from conftest import PY, make_config, wait_done

from a2a_fleet.agents import REGISTRY, AgentResult
from a2a_fleet.agents.builtin import CommandAdapter
from a2a_fleet.auth import Principal
from a2a_fleet.core.service import FleetService
from a2a_fleet.core.store import STORES, SqliteStore, open_store
from a2a_fleet.models import AuditEvent, DelegationPacket, Task, TaskStatus


class MemoryStore:
    """A second backend, kept in memory: everything `Store` asks for and nothing else."""

    def __init__(self):
        self.tasks, self.conversations, self.events = {}, {}, []

    def close(self):
        pass

    def insert_task(self, task):
        self.tasks[task.id] = task.model_copy(deep=True)

    save_task = insert_task

    def get_task(self, task_id):
        found = self.tasks.get(task_id)
        return found and found.model_copy(deep=True)

    def find_idempotent(self, requester, key):
        return next((t for t in self.tasks.values()
                     if t.requester == requester and t.packet.idempotency_key == key), None)

    def list_tasks(self, statuses=None, limit=50, before=None):
        wanted = set(statuses or TaskStatus)
        rows = [t for t in self.tasks.values() if t.status in wanted and (before is None or t.created_at < before)]
        return sorted(rows, key=lambda t: t.created_at, reverse=True)[:limit]

    def count_by_status(self):
        counts = {}
        for t in self.tasks.values():
            counts[t.status.value] = counts.get(t.status.value, 0) + 1
        return counts

    def delete_tasks_before(self, ts):
        return []

    def usage(self, since):
        return []

    def save_conversation(self, conv_id, status, created_at, data):
        self.conversations[conv_id] = data

    def get_conversation(self, conv_id):
        return self.conversations.get(conv_id)

    def list_conversations(self, status=None, limit=50):
        return list(self.conversations.values())[:limit]

    def audit(self, actor, action, task_id=None, /, **detail):
        self.events.append(AuditEvent(seq=len(self.events) + 1, ts=time.time(), actor=actor, action=action,
                                      task_id=task_id, detail=detail, prev_hash="", hash=""))

    def list_audit(self, limit=100, before_seq=None, task_id=None):
        return self.events[::-1][:limit]

    def verify_audit(self):
        return {"ok": True, "events": len(self.events)}


def test_the_factory_opens_sqlite_by_default_and_rejects_an_unknown_kind(tmp_path):
    store = open_store(make_config(tmp_path))
    try:
        assert isinstance(store, SqliteStore) and (tmp_path / "data" / "fleet.db").is_file()
    finally:
        store.close()
    with pytest.raises(ValueError, match=r"\[store\] unknown kind 'postgres' \(known: \['sqlite'\]\)"):
        open_store(make_config(tmp_path, store={"kind": "postgres"}))


def test_a_registered_backend_is_the_one_the_service_uses(tmp_path, monkeypatch, operator):
    backend = MemoryStore()
    monkeypatch.setitem(STORES, "memory", lambda cfg: backend)
    svc = FleetService(make_config(tmp_path, store={"kind": "memory"}))
    svc.start()
    try:
        assert svc.store is backend
        done = wait_done(svc, svc.submit(DelegationPacket(agent="echo", instruction="hello"), operator).id)
        assert done.status is TaskStatus.SUCCEEDED and done.summary == "HELLO"
        assert backend.tasks[done.id].status is TaskStatus.SUCCEEDED
        assert "task.finished" in [e.action for e in backend.events]
        assert svc.node_info()["running"] == 0
    finally:
        svc.stop()
    assert not (tmp_path / "data" / "fleet.db").exists()  # nothing fell back to SQLite


class PricedAdapter(CommandAdapter):
    """Stands for any harness that is not Claude Code and reports what a run cost."""

    def parse(self, stdout, stderr, exit_code):
        return AgentResult(ok=exit_code == 0, summary="done", cost_usd=0.5)


def test_usage_sums_the_cost_any_agent_reports_and_still_counts_older_tasks(tmp_path, monkeypatch):
    monkeypatch.setitem(REGISTRY, "priced", PricedAdapter)
    cfg = make_config(tmp_path, agents={"other": {"kind": "priced", "argv": [PY, "-c", "print('ok')"]}})
    svc = FleetService(cfg)
    svc.start()
    try:
        for _ in range(2):
            task = wait_done(svc, svc.submit(DelegationPacket(agent="other", instruction="x"),
                                             Principal("phone", "operator")).id)
            assert task.cost_usd == 0.5
        # A task stored before `cost_usd` existed: only Claude Code's own field name, inside meta.
        old = Task(node="n", status=TaskStatus.SUCCEEDED, requester="phone",
                   packet=DelegationPacket(agent="claude", instruction="x"), meta={"total_cost_usd": 1.25})
        svc.store.insert_task(old)
        cost = {row["agent"]: row["cost_usd"] for row in svc.store.usage(0)}
        assert cost == {"other": 1.0, "claude": 1.25}
    finally:
        svc.stop()
