import sys
import time

import pytest

from a2a_fleet.auth import Principal, hash_token
from a2a_fleet.config import Config
from a2a_fleet.models import TERMINAL
from a2a_fleet.service import FleetService

ADMIN, OPERATOR, VIEWER = "tok-admin", "tok-operator", "tok-viewer"
PY = sys.executable


def make_config(tmp_path, **overrides) -> Config:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    (tmp_path / "mem" / "proj").mkdir(parents=True, exist_ok=True)
    (tmp_path / "mem" / "proj" / "spec.md").write_text("the spec says hello", encoding="utf-8")
    base = {
        "node_name": "test-node",
        "data_dir": tmp_path / "data",
        "allowed_workdirs": [str(work).replace("\\", "/") + "/**"],
        "default_workdir": str(work),
        "max_concurrent_tasks": 2,
        "auth": {"tokens": [
            {"name": "admin", "role": "admin", "token_sha256": hash_token(ADMIN)},
            {"name": "desktop", "role": "operator", "token_sha256": hash_token(OPERATOR), "forwarder": True},
            {"name": "watcher", "role": "viewer", "token_sha256": hash_token(VIEWER)},
        ]},
        "agents": {
            "echo": {"kind": "command", "argv": [PY, "-c", "import sys; print(sys.stdin.read().upper())"]},
            "sleep": {"kind": "command", "argv": [PY, "-c", "import time; time.sleep(60)"]},
            "fail": {"kind": "command", "argv": [PY, "-c", "import sys; print('boom'); sys.exit(3)"]},
            "action": {"kind": "action", "actions": {"hello": [PY, "-c", "print('hi from action')"]}},
        },
        "policy": {"rules": [
            {"name": "no-secrets", "effect": "deny", "instruction_regex": "(?i)secret"},
            {"name": "risky", "effect": "require_approval", "instruction_regex": "(?i)deploy"},
        ]},
        "memory": [{"namespace": "*", "kind": "file", "root": str(tmp_path / "mem")}],
    }
    base.update(overrides)
    return Config.model_validate(base)


@pytest.fixture
def cfg(tmp_path):
    return make_config(tmp_path)


@pytest.fixture
def svc(cfg):
    s = FleetService(cfg)
    s.start()
    yield s
    s.stop()


@pytest.fixture
def admin():
    return Principal("admin", "admin")


@pytest.fixture
def operator():
    return Principal("desktop", "operator")


def wait_done(svc, task_id, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        t = svc.get(task_id)
        if t.status in TERMINAL:
            return t
        time.sleep(0.05)
    raise AssertionError(f"task {task_id} still {svc.get(task_id).status}")


def wait_status(svc, task_id, status, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if svc.get(task_id).status == status:
            return
        time.sleep(0.05)
    raise AssertionError(f"task {task_id} never reached {status}")
