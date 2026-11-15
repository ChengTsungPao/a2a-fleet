"""Direct line: one harness talks to an agent on another node, turn by turn."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.mcp_stdio import forward

from conftest import OPERATOR, PY, VIEWER, make_config

# Replies with how many messages it was shown, so tests can see what context arrived.
AGENTS = {
    "counter": {"kind": "command", "argv": [PY, "-c", "import sys; t=sys.stdin.read(); print('seen', t.count('[agent:') + t.count('[human:'))"]},
    "sleep": {"kind": "command", "argv": [PY, "-c", "import time; time.sleep(60)"]},
    "talker": {"kind": "command", "argv": [PY, "-c", "print('hi')"]},
}


def H(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def client(tmp_path):
    app = create_app(make_config(tmp_path, agents=AGENTS))
    app.conversations.poll_interval = 0.05
    with TestClient(app) as c:
        yield c


def test_ask_then_continue_the_thread(client):
    first = client.post("/api/v1/ask", headers=H(OPERATOR), json={"message": "hello", "agent": "counter"}).json()
    assert first["status"] == "replied" and first["reply"] == "seen 1" and first["agent"] == "counter"
    second = client.post("/api/v1/ask", headers=H(OPERATOR),
                         json={"message": "and again", "thread_id": first["thread_id"]}).json()
    assert second["thread_id"] == first["thread_id"] and second["reply"] == "seen 2"
    conv = client.get(f"/api/v1/conversations/{first['thread_id']}", headers=H(OPERATOR)).json()
    assert conv["kind"] == "direct"
    assert [m["author"] for m in conv["messages"]] == ["human:desktop", "counter", "human:desktop", "counter"]
    # the answering turn is an ordinary governed task
    task = client.get(f"/api/v1/tasks/{first['task_id']}", headers=H(OPERATOR)).json()
    assert task["packet"]["labels"]["conversation"] == first["thread_id"] and "hello" in task["packet"]["instruction"]


def test_slow_answers_are_collected_later(client):
    r = client.post("/api/v1/ask", headers=H(OPERATOR), json={"message": "x", "agent": "sleep", "wait_s": 0.3}).json()
    assert r["status"] == "working"
    again = client.get(f"/api/v1/ask/{r['thread_id']}", params={"wait_s": 0.2}, headers=H(OPERATOR)).json()
    assert again["status"] == "working"
    busy = client.post("/api/v1/ask", headers=H(OPERATOR), json={"message": "y", "thread_id": r["thread_id"]})
    assert busy.status_code == 409
    client.post(f"/api/v1/conversations/{r['thread_id']}/stop", headers=H(OPERATOR))


def test_ask_rules(client):
    assert client.post("/api/v1/ask", headers=H(VIEWER), json={"message": "x", "agent": "counter"}).status_code == 403
    bad = client.post("/api/v1/ask", headers=H(OPERATOR), json={"message": "x", "agent": "nope"}).json()
    assert bad["status"] == "failed" and "unknown agent" in bad["detail"]
    room = client.post("/api/v1/conversations", headers=H(OPERATOR), json={
        "topic": "t", "max_turns": 1,
        "participants": [{"name": "a", "agent": "talker"}, {"name": "b", "agent": "talker"}]}).json()
    r = client.post("/api/v1/ask", headers=H(OPERATOR), json={"message": "x", "thread_id": room["id"]})
    assert r.status_code == 422


def _rpc(method, params=None, msg_id=1):
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})


def test_any_harness_can_ask_through_the_stdio_bridge(client):
    """What `fleet mcp-stdio` does for a harness: one JSON-RPC line in, one line out."""
    client.headers.update({**H(OPERATOR), "Content-Type": "application/json",
                           "Accept": "application/json, text/event-stream"})
    tools = json.loads(forward(client, _rpc("tools/list")))["result"]["tools"]
    assert {"ask_agent", "get_reply", "list_conversations", "start_task", "start_conversation"} <= {t["name"] for t in tools}
    out = json.loads(forward(client, _rpc("tools/call", {"name": "ask_agent", "arguments": {"message": "from codex", "agent": "counter"}})))
    reply = json.loads(out["result"]["content"][0]["text"])
    assert reply["status"] == "replied" and reply["reply"] == "seen 1"
    conv = client.get(f"/api/v1/conversations/{reply['thread_id']}").json()
    assert conv["messages"][0]["author"] == "agent:desktop"  # a harness, not a person
    # notifications produce no output line
    assert forward(client, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})) is None
    assert json.loads(forward(client, "not json"))["error"]


def test_bridge_reports_a_bad_token(client):
    client.headers.update({**H("wrong"), "Content-Type": "application/json", "Accept": "application/json"})
    assert "token" in json.loads(forward(client, _rpc("tools/list")))["error"]["message"]
