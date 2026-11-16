"""Quotas for a shared node: optional, per caller, judged by originator."""
import time

import pytest
from conftest import ADMIN, OPERATOR, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal
from a2a_fleet.core.policy import PolicyError
from a2a_fleet.core.service import FleetService
from a2a_fleet.models import DelegationPacket
from a2a_fleet.pool import enable


def H(t):
    return {"Authorization": f"Bearer {t}"}


def P():
    return DelegationPacket(agent="echo", instruction="x")


def finish_all(svc):
    for _ in range(400):
        if not any(t.status.value in ("queued", "running") for t in svc.list(limit=100)):
            return
        time.sleep(0.02)
    raise AssertionError("tasks still queued or running after 8 s")


def test_without_configuration_nothing_is_limited_or_even_loaded(tmp_path):
    cfg = make_config(tmp_path)
    svc = FleetService(cfg)
    try:
        assert enable(cfg, svc) is None and svc.admission_checks == []
    finally:
        svc.store.close()
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/v1/pool/quota", headers=H(OPERATOR)).json() == {"enabled": False}


def test_task_quota_refuses_the_next_request_and_says_why(tmp_path):
    cfg = make_config(tmp_path, pool={"window_days": 1, "quotas": {"desktop": {"tasks": 2}}})
    with TestClient(create_app(cfg)) as c:
        body = {"agent": "echo", "instruction": "x"}
        assert [c.post("/api/v1/tasks", headers=H(OPERATOR), json=body).status_code for _ in range(3)] == [201, 201, 422]
        refused = c.post("/api/v1/tasks", headers=H(OPERATOR), json=body).json()["detail"]
        assert "quota reached for 'desktop': 2 of 2 tasks in the last 1 day(s)" == refused
        assert c.post("/api/v1/tasks", headers=H(ADMIN), json=body).status_code == 201  # others are unaffected
        report = c.get("/api/v1/pool/quota", headers=H(OPERATOR)).json()
        assert report["enabled"] and report["caller"] == "desktop" and report["used"]["tasks"] == 2
        assert report["limit"] == {"tasks": 2, "run_minutes": None, "cost_usd": None}
        assert c.get("/api/v1/pool/quota", headers=H(ADMIN)).json()["limit"] is None
        refusals = [e for e in c.get("/api/v1/audit", headers=H(ADMIN)).json() if e["action"] == "task.refused"]
        assert len(refusals) == 2 and "quota reached" in refusals[0]["detail"]["reason"]  # refusals are on record


def test_the_same_person_is_counted_once_however_they_arrive(tmp_path):
    cfg = make_config(tmp_path, pool={"quotas": {"phone": {"tasks": 2}, "*": {"tasks": 100}}})
    svc = FleetService(cfg)
    enable(cfg, svc)
    try:
        svc.submit(P(), Principal("phone", "operator"))
        svc.submit(P(), Principal("desktop>phone", "operator"))  # the phone again, relayed by the desktop
        with pytest.raises(PolicyError, match="quota reached for 'phone'"):
            svc.submit(P(), Principal("laptop>phone", "operator"))
        svc.submit(P(), Principal("desktop>tablet", "operator"))  # someone else, under the "*" allowance
        assert len(svc.list()) == 3
    finally:
        svc.store.close()


def test_run_time_and_cost_quotas_and_the_window(tmp_path):
    cfg = make_config(tmp_path, pool={"window_days": 1, "quotas": {"desktop": {"run_minutes": 0.5, "cost_usd": 1.0}}})
    svc = FleetService(cfg)
    check = enable(cfg, svc)
    svc.start()
    who = Principal("desktop", "operator")
    try:
        task = svc.submit(P(), who)
        finish_all(svc)
        assert check.used("desktop")["tasks"] == 1
        done = svc.get(task.id)
        done.started_at, done.finished_at = done.finished_at - 40, done.finished_at  # as if it had run 40 seconds
        svc.store.save_task(done)
        with pytest.raises(PolicyError, match="minutes of run time"):
            svc.submit(P(), who)

        done.started_at = done.finished_at - 5
        done.meta["total_cost_usd"] = 1.25
        svc.store.save_task(done)
        with pytest.raises(PolicyError, match="1.25 of 1 USD of model cost"):
            svc.submit(P(), who)

        check.cfg.window_days = 0.0000001  # the old task falls out of the window
        time.sleep(0.05)
        assert svc.submit(P(), who).status.value == "queued"
    finally:
        svc.stop()
