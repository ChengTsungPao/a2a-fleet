import socket
import sys
import threading
import time

import httpx
import pytest
import uvicorn

from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal, hash_token
from a2a_fleet.config import Config, load_config, toml_str
from a2a_fleet.core.service import FleetService
from a2a_fleet.models import TERMINAL

ADMIN, OPERATOR, VIEWER = "tok-admin", "tok-operator", "tok-viewer"
PY = sys.executable


@pytest.fixture(autouse=True)
def setup_sees_free_ports_and_no_installed_agents(monkeypatch):
    """`fleet setup` looks at this computer (busy ports, installed agent CLIs, the Antigravity app);
    tests get a fixed picture instead, and tests about those checks fake their own."""
    from a2a_fleet import agents
    from a2a_fleet.cli import setup

    monkeypatch.setattr(setup, "port_in_use", lambda host, port: False)
    monkeypatch.setattr(setup, "installed_agents", lambda: [])
    monkeypatch.setattr(setup, "antigravity_hint", lambda: None)
    monkeypatch.setattr(agents, "known_locations", lambda command: [])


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


# ---- nodes served over real HTTP (pairing and the CLI need both directions) ----
def H(t):
    return {"Authorization": f"Bearer {t}"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_config(home, name, port):
    """A real config file on disk, so pairing has somewhere to remember things."""
    work = home / "work"
    work.mkdir(parents=True)
    wd = str(work).replace("\\", "/")
    echo = f'[{toml_str(PY)}, "-c", "import sys; print(sys.stdin.read().upper())"]'
    (home / "fleet.toml").write_text(f'''
node_name = "{name}"
port = {port}
data_dir = {toml_str(str(home / "data").replace(chr(92), "/"))}
allowed_workdirs = ["{wd}/**"]
default_workdir = "{wd}"

[agents.echo]
kind = "command"
argv = {echo}

[agents.sleep]
kind = "command"
argv = [{toml_str(PY)}, "-c", "import time; time.sleep(60)"]

[[policy.rules]]
name = "risky"
effect = "require_approval"
instruction_regex = "(?i)deploy"

[[auth.tokens]]
name = "admin"
role = "admin"
token_sha256 = "{hash_token(ADMIN)}"

[[auth.tokens]]
name = "desktop"
role = "operator"
token_sha256 = "{hash_token(OPERATOR)}"

[[auth.tokens]]
name = "viewer"
role = "viewer"
token_sha256 = "{hash_token(VIEWER)}"
''', encoding="utf-8")
    return home / "fleet.toml"


class Node:
    """A node served over real HTTP on localhost, as pairing needs both directions."""

    def __init__(self, home, name):
        self.port = free_port()
        self.config = write_config(home, name, self.port)
        self.url = f"http://127.0.0.1:{self.port}"
        self.start()

    def start(self):
        cfg = load_config(self.config)
        name = cfg.node_name
        self.app = create_app(cfg)
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(200):
            if not self.thread.is_alive():  # e.g. the port was taken between free_port() and bind
                raise AssertionError(f"node {name} stopped while starting (port {self.port})")
            try:
                r = httpx.get(self.url + "/healthz", timeout=1)
                if r.status_code == 200 and r.json().get("node") == name:
                    return
                if r.status_code == 200:  # someone else answers on our port
                    self.stop()
                    raise AssertionError(f"port {self.port} is served by another node: {r.text}")
            except httpx.HTTPError:
                pass
            time.sleep(0.05)
        self.stop()
        raise AssertionError(f"node {name} did not start on port {self.port}")

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=20)

    def api(self, method, path, token=ADMIN, **kw):
        return httpx.request(method, self.url + "/api/v1" + path, headers=H(token), timeout=30, **kw)


@pytest.fixture
def two(tmp_path):
    a = Node(tmp_path / "a", "desk")
    try:
        b = Node(tmp_path / "b", "lap")
    except BaseException:
        a.stop()
        raise
    yield a, b
    a.stop()
    b.stop()


def pair(a, b):
    code = a.api("POST", "/pair/open").json()["code"]
    r = b.api("POST", "/pair/join", json={"url": a.url, "code": code})
    assert r.status_code == 200, r.text
    return code


def run_remote(src, target):
    r = src.api("POST", "/tasks", json={"target_node": target, "agent": "echo", "instruction": "paired"})
    assert r.status_code == 201, r.text
    task = r.json()
    for _ in range(400):
        if task["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
        task = src.api("GET", f"/tasks/{task['id']}", params={"node": target}).json()
    return task
