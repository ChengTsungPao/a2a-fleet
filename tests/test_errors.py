"""Each error type answers its own status through the real app; anything unexpected is a 500."""
import pytest
from conftest import ADMIN, OPERATOR, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app


def H(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def client(tmp_path):
    cfg = make_config(tmp_path, pool={"window_days": 1, "quotas": {"desktop": {"tasks": 1}}})
    with TestClient(create_app(cfg), raise_server_exceptions=False) as c:
        yield c


def test_each_error_type_answers_its_status(client):
    task = client.post("/api/v1/tasks", headers=H(ADMIN), json={"agent": "echo", "instruction": "deploy"}).json()

    def status(method, path, token=ADMIN, **kw):
        r = client.request(method, path, headers=H(token), **kw)
        assert r.json()["detail"], r.text  # always a message for the caller
        return r.status_code

    assert status("GET", "/api/v1/tasks/t_missing") == 404  # NotFound
    client.post(f"/api/v1/tasks/{task['id']}/cancel", headers=H(ADMIN))
    assert status("POST", f"/api/v1/tasks/{task['id']}/approval", json={"decision": "approve"}) == 409  # Conflict
    assert status("POST", "/api/v1/tasks", json={"agent": "nope", "instruction": "x"}) == 422  # Refused (policy)
    assert status("POST", "/api/v1/tasks", json={"agent": "echo", "instruction": "x",
                                                 "memory_ref": ["mem://bad"]}) == 422  # MemoryRefError
    assert status("GET", "/api/v1/tasks", params={"status": "bogus"}) == 422  # a bad argument
    body = {"agent": "echo", "instruction": "x"}
    assert client.post("/api/v1/tasks", headers=H(OPERATOR), json=body).status_code == 201  # its one task
    assert status("POST", "/api/v1/tasks", OPERATOR, json=body) == 429  # QuotaExceeded
    assert status("POST", "/api/v1/tasks", json={**body, "target_node": "auto", "requires": ["gpu"]}) == 503  # NoCapacity
    assert status("GET", "/api/v1/pair/status", OPERATOR) == 403  # PermissionError


def test_an_unexpected_value_error_is_a_server_error_not_a_client_error(client, monkeypatch):
    def broken():
        raise ValueError("a bug, not the caller's fault")

    monkeypatch.setattr(client.app.fleet.local, "node_info", broken)
    assert client.get("/api/v1/node", headers=H(ADMIN)).status_code == 500


def test_mcp_shows_the_reason_to_the_agent(client):
    def call(args):
        r = client.post("/mcp", headers={**H(OPERATOR), "Accept": "application/json, text/event-stream"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "start_task", "arguments": args}})
        return r.json()["result"]

    call({"instruction": "x", "agent": "echo"})
    quota = call({"instruction": "x", "agent": "echo"})
    assert quota["isError"] and "quota reached for 'desktop'" in quota["content"][0]["text"]
