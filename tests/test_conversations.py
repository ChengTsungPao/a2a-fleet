import time

import pytest
from conftest import ADMIN, OPERATOR, PY, VIEWER, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.conversations import Conversation, ConversationStatus, Participant

# Stand-ins for real agents: each reads its prompt on stdin and prints a reply.
AGENTS = {
    # replies with the number of the turn it can infer from how often "[" authors appear
    "talker": {"kind": "command", "argv": [PY, "-c", "import sys; t=sys.stdin.read(); print('I read', t.count('[bob]') + t.count('[alice]'), 'messages')"]},
    "closer": {"kind": "command", "argv": [PY, "-c", "print('all good [[DONE]]')"]},
    "fail": {"kind": "command", "argv": [PY, "-c", "import sys; sys.exit(2)"]},
    "sleep": {"kind": "command", "argv": [PY, "-c", "import time; time.sleep(60)"]},
}


def H(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def client(tmp_path):
    cfg = make_config(tmp_path, agents=AGENTS)
    app = create_app(cfg)
    app.conversations.poll_interval = 0.05
    with TestClient(app) as c:
        yield c


def start(client, participants, token=OPERATOR, **kw):
    body = {"topic": kw.pop("topic", "agree on a plan"), "participants": participants, **kw}
    r = client.post("/api/v1/conversations", headers=H(token), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def wait_conv(client, conv_id, until=lambda c: c["status"] != "running", timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        c = client.get(f"/api/v1/conversations/{conv_id}", headers=H(OPERATOR)).json()
        if until(c):
            return c
        time.sleep(0.05)
    raise AssertionError(f"conversation stuck: {c['status']} {c['current']}")


TWO = [{"name": "alice", "agent": "talker", "role": "planner"}, {"name": "bob", "agent": "talker"}]


def test_participants_take_turns_until_the_limit(client):
    c = wait_conv(client, start(client, TWO, max_turns=4)["id"])
    assert c["status"] == "completed" and c["reason"] == "reached the turn limit"
    assert [m["author"] for m in c["messages"]] == ["alice", "bob", "alice", "bob"]
    # each turn is an ordinary, audited task
    task = client.get(f"/api/v1/tasks/{c['messages'][1]['task_id']}", headers=H(OPERATOR)).json()
    assert task["packet"]["labels"]["conversation"] == c["id"]
    assert "[alice]" in task["packet"]["instruction"] and "agree on a plan" in task["packet"]["instruction"]
    # without an agent session, each participant is sent the whole transcript
    assert c["messages"][3]["text"] == "I read 3 messages"


def test_stop_token_ends_the_conversation(client):
    c = wait_conv(client, start(client, [TWO[0], {"name": "bob", "agent": "closer"}], max_turns=10)["id"])
    assert c["status"] == "completed" and "bob marked the goal as done" in c["reason"]
    assert len(c["messages"]) == 2


def test_failed_turn_fails_the_conversation(client):
    c = wait_conv(client, start(client, [TWO[0], {"name": "bob", "agent": "fail"}])["id"])
    assert c["status"] == "failed" and "bob's turn ended as failed" in c["reason"]


def test_human_can_join_and_reopen(client):
    c = wait_conv(client, start(client, TWO, max_turns=2)["id"])
    r = client.post(f"/api/v1/conversations/{c['id']}/messages", headers=H(OPERATOR),
                    json={"text": "one more round please", "more_turns": 2})
    assert r.status_code == 200
    c = wait_conv(client, c["id"])
    assert [m["author"] for m in c["messages"]] == ["alice", "bob", "human:desktop", "alice", "bob"]
    task = client.get(f"/api/v1/tasks/{c['messages'][3]['task_id']}", headers=H(OPERATOR)).json()
    assert "one more round please" in task["packet"]["instruction"]


def test_stop_cancels_the_turn_in_flight(client):
    conv = start(client, [{"name": "alice", "agent": "sleep"}, TWO[1]])
    c = wait_conv(client, conv["id"], until=lambda c: (c["current"] or {}).get("state") == "running")
    assert client.post(f"/api/v1/conversations/{c['id']}/stop", headers=H(VIEWER)).status_code == 403
    assert client.post(f"/api/v1/conversations/{c['id']}/stop", headers=H(OPERATOR)).status_code == 200
    task_id = c["current"]["task_id"]
    end = time.time() + 15
    while time.time() < end:
        t = client.get(f"/api/v1/tasks/{task_id}", headers=H(OPERATOR)).json()
        if t["status"] == "cancelled":
            break
        time.sleep(0.05)
    assert t["status"] == "cancelled"
    assert client.get(f"/api/v1/conversations/{c['id']}", headers=H(OPERATOR)).json()["status"] == "stopped"


def test_every_turn_goes_through_policy_and_approval(client):
    conv = start(client, TWO, topic="deploy the release", max_turns=1)
    c = wait_conv(client, conv["id"], until=lambda c: (c["current"] or {}).get("state") == "pending_approval")
    r = client.post(f"/api/v1/tasks/{c['current']['task_id']}/approval", headers=H(ADMIN), json={"decision": "approve"})
    assert r.status_code == 200
    assert wait_conv(client, conv["id"])["status"] == "completed"


def test_validation(client):
    h = H(OPERATOR)
    one = client.post("/api/v1/conversations", headers=h, json={"topic": "x", "participants": TWO[:1]})
    dup = client.post("/api/v1/conversations", headers=h, json={"topic": "x", "participants": [TWO[0], TWO[0]]})
    assert one.status_code == 422 and dup.status_code == 422
    assert client.post("/api/v1/conversations", headers=H(VIEWER), json={"topic": "x", "participants": TWO}).status_code == 403
    assert client.get("/api/v1/conversations/c_missing", headers=h).status_code == 404


def test_running_conversations_resume_after_restart(tmp_path):
    cfg = make_config(tmp_path, agents=AGENTS)
    app = create_app(cfg)
    conv = Conversation(host_node=cfg.node_name, topic="pick up where we left off", max_turns=2,
                        strategy="round_robin", stop_token="[[DONE]]", requester="desktop", requester_role="operator",
                        participants=[Participant(name="alice", agent="talker"), Participant(name="bob", agent="talker")])
    app.conversations._save(conv)  # as if the node had stopped while this was running
    app.conversations.poll_interval = 0.05
    with TestClient(app) as client:
        c = wait_conv(client, conv.id)
    assert c["status"] == "completed" and len(c["messages"]) == 2


def test_mcp_conversation_tools(client):
    import json

    def tool(name, args):
        r = client.post("/mcp", headers={**H(OPERATOR), "Accept": "application/json, text/event-stream"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        res = r.json()["result"]
        assert not res.get("isError"), res
        return json.loads(res["content"][0]["text"])

    started = tool("start_conversation", {"topic": "say hi", "participants": TWO, "max_turns": 2})
    wait_conv(client, started["conversation_id"])
    got = tool("get_conversation", {"conversation_id": started["conversation_id"], "since_seq": 1})
    assert got["status"] == "completed" and [m["author"] for m in got["messages"]] == ["bob"]


def test_conversation_status_is_stored_as_the_same_strings():
    """Rows written before ConversationStatus existed load, and new rows are written the same way."""
    old_row = ('{"host_node": "n", "status": "stopped", "topic": "t", "participants": [], "max_turns": 1,'
               ' "strategy": "round_robin", "stop_token": "", "requester": "me", "requester_role": "operator"}')
    conv = Conversation.model_validate_json(old_row)
    assert conv.status is ConversationStatus.STOPPED
    assert '"status":"stopped"' in conv.model_dump_json()
