import json
import time

import pytest
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app

from conftest import ADMIN, OPERATOR, VIEWER


def H(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(cfg):
    with TestClient(create_app(cfg)) as c:
        yield c


def wait_api(client, task_id, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        t = client.get(f"/api/v1/tasks/{task_id}", headers=H(OPERATOR)).json()
        if t["status"] not in ("queued", "running", "pending_approval"):
            return t
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def test_auth_required(client):
    assert client.get("/api/v1/tasks").status_code == 401
    assert client.get("/api/v1/tasks", headers=H("wrong")).status_code == 401
    assert client.post("/mcp", json={}).status_code == 401
    assert client.get("/healthz").status_code == 200
    assert client.get("/").status_code == 200  # the UI shell holds no data


def test_viewer_is_read_only(client):
    assert client.get("/api/v1/tasks", headers=H(VIEWER)).status_code == 200
    r = client.post("/api/v1/tasks", headers=H(VIEWER), json={"agent": "echo", "instruction": "x"})
    assert r.status_code == 403


def test_task_lifecycle_over_rest(client):
    r = client.post("/api/v1/tasks", headers=H(OPERATOR), json={"agent": "echo", "instruction": "hi"})
    assert r.status_code == 201
    t = wait_api(client, r.json()["id"])
    assert t["status"] == "succeeded" and t["summary"] == "HI" and t["requester"] == "desktop"
    log = client.get(f"/api/v1/tasks/{t['id']}/log", headers=H(OPERATOR)).json()
    assert "HI" in log["text"] and log["eof"]
    assert client.get("/api/v1/audit/verify", headers=H(VIEWER)).json()["ok"]


def test_errors_map_to_status_codes(client, tmp_path):
    h = H(OPERATOR)
    assert client.get("/api/v1/tasks/t_missing", headers=h).status_code == 404
    r = client.post("/api/v1/tasks", headers=h,
                    json={"agent": "echo", "instruction": "x", "workdir": str(tmp_path)})
    assert r.status_code == 422
    r = client.post("/api/v1/tasks", headers=h,
                    json={"agent": "echo", "instruction": "x", "target_node": "ghost"})
    assert r.status_code == 404


def test_approval_over_rest(client):
    r = client.post("/api/v1/tasks", headers=H(OPERATOR), json={"agent": "echo", "instruction": "deploy"})
    task_id = r.json()["id"]
    assert r.json()["status"] == "pending_approval"
    body = {"decision": "approve"}
    assert client.post(f"/api/v1/tasks/{task_id}/approval", headers=H(OPERATOR), json=body).status_code == 403
    assert client.post(f"/api/v1/tasks/{task_id}/approval", headers=H(ADMIN), json=body).status_code == 200
    assert wait_api(client, task_id)["status"] == "succeeded"
    assert client.post(f"/api/v1/tasks/{task_id}/approval", headers=H(ADMIN), json=body).status_code == 409


def test_quick_action(client):
    r = client.post("/api/v1/quick/hello", headers=H(OPERATOR))
    assert r.status_code == 201
    assert "hi from action" in wait_api(client, r.json()["id"])["summary"]


def test_on_behalf_of_is_recorded(client):
    h = {**H(OPERATOR), "X-Fleet-On-Behalf-Of": "phone"}
    r = client.post("/api/v1/tasks", headers=h, json={"agent": "echo", "instruction": "x"})
    assert r.json()["requester"] == "desktop>phone"
    # tokens that are not forwarders cannot rename themselves
    h = {**H(ADMIN), "X-Fleet-On-Behalf-Of": "someone-else"}
    r = client.post("/api/v1/tasks", headers=h, json={"agent": "echo", "instruction": "x"})
    assert r.json()["requester"] == "admin"


def _mcp(client, token, method, params=None):
    r = client.post("/mcp", headers={**H(token), "Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _tool(client, token, name, args):
    res = _mcp(client, token, "tools/call", {"name": name, "arguments": args})
    return res, (json.loads(res["content"][0]["text"]) if not res.get("isError") else None)


def test_mcp_tools(client):
    names = {t["name"] for t in _mcp(client, OPERATOR, "tools/list")["tools"]}
    assert {"list_nodes", "start_task", "get_status", "wait_task", "get_log", "cancel_task"} <= names
    assert not any("approv" in n for n in names)  # approval is human-only

    _, started = _tool(client, OPERATOR, "start_task", {"instruction": "from mcp", "agent": "echo"})
    assert started["status"] in ("queued", "running")
    _, done = _tool(client, OPERATOR, "wait_task", {"task_id": started["task_id"], "timeout_s": 20})
    assert done["status"] == "succeeded" and done["summary"] == "FROM MCP"
    # the MCP caller identity comes from the same bearer token
    t = client.get(f"/api/v1/tasks/{started['task_id']}", headers=H(OPERATOR)).json()
    assert t["requester"] == "desktop"


def test_mcp_respects_scopes(client):
    res, _ = _tool(client, VIEWER, "start_task", {"instruction": "x", "agent": "echo"})
    assert res["isError"]


def test_every_mcp_tool_answers(client):
    """Each tool is a thin wrapper; call all of them once through the real MCP endpoint."""
    def call(name, **args):
        res, data = _tool(client, OPERATOR, name, args)
        assert not res.get("isError"), (name, res)
        structured = res.get("structuredContent") or {}
        return structured["result"] if "result" in structured else data  # lists arrive as structured content

    assert call("list_nodes")[0]["name"] == "test-node"
    task = call("start_task", instruction="mcp sweep", agent="echo", target_node="auto", idempotency_key="sweep")
    assert call("wait_task", task_id=task["task_id"], timeout_s=20)["status"] == "succeeded"
    assert call("get_status", task_id=task["task_id"])["summary"] == "MCP SWEEP"
    assert "MCP SWEEP" in call("get_log", task_id=task["task_id"])["text"]
    assert call("list_tasks", status=["succeeded"])[0]["task_id"] == task["task_id"]
    slow = call("start_task", instruction="x", agent="sleep")
    call("cancel_task", task_id=slow["task_id"])
    assert call("wait_task", task_id=slow["task_id"], timeout_s=20)["status"] == "cancelled"

    asked = call("ask_agent", message="direct", agent="echo", wait_s=20)
    assert asked["status"] == "replied" and "DIRECT" in asked["reply"]
    assert call("get_reply", thread_id=asked["thread_id"], wait_s=1)["status"] == "replied"
    room = call("start_conversation", topic="t", max_turns=4,
                participants=[{"name": "a", "agent": "sleep"}, {"name": "b", "agent": "echo"}])
    assert call("post_message", conversation_id=room["conversation_id"], text="hello")["messages"][-1]["author"] == "human:desktop"
    assert call("stop_conversation", conversation_id=room["conversation_id"])["status"] == "stopped"
    kinds = {c["conversation_id"]: c["kind"] for c in call("list_conversations")}
    assert kinds == {asked["thread_id"]: "direct", room["conversation_id"]: "room"}
    # errors come back as tool errors, not as crashes
    res, _ = _tool(client, OPERATOR, "get_status", {"task_id": "t_missing"})
    assert res["isError"]
