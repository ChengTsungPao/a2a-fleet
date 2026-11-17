"""Regression tests for defects found in review. Each test names the defect it pins down."""
import asyncio
import threading
import time

import pytest
from conftest import OPERATOR, PY, make_config, wait_done
from fastapi.testclient import TestClient

import pc_remote.system as system
from a2a_fleet.agents import load_adapters
from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal, originator
from a2a_fleet.config import AgentConfig
from a2a_fleet.conversations import ConversationSpec
from a2a_fleet.core.policy import PolicyError
from a2a_fleet.core.service import Conflict, whole_characters
from a2a_fleet.models import ApprovalDecision, DelegationPacket, TaskStatus


def P(**kw):
    kw.setdefault("agent", "echo")
    return DelegationPacket(**kw)


APPROVE = ApprovalDecision(decision="approve")


# ---- forwarded identities ("node>...>originator") ----
def test_self_approval_is_judged_by_the_originator_not_the_route(svc):
    """The phone asked through the desktop; the phone may not then approve it directly."""
    assert originator("hub>desk>phone") == "phone" and originator("phone") == "phone"
    task = svc.submit(P(instruction="deploy it"), Principal("desk>phone", "operator"))
    with pytest.raises(PermissionError, match="own task"):
        svc.decide(task.id, APPROVE, Principal("phone", "admin"))
    with pytest.raises(PermissionError, match="own task"):
        svc.decide(task.id, APPROVE, Principal("laptop>phone", "admin"))
    assert svc.decide(task.id, APPROVE, Principal("boss", "admin")).approval.decided_by == "boss"


def test_policy_rules_see_every_hop_of_a_forwarded_caller(tmp_path):
    from a2a_fleet.core.policy import PolicyEngine

    cfg = make_config(tmp_path, policy={"rules": [{"name": "no-phone", "effect": "deny", "callers": ["phone"]},
                                                 {"name": "via-hub", "effect": "require_approval", "callers": ["hub"]}]})
    engine, work = PolicyEngine(cfg), cfg.default_workdir
    for caller in ("phone", "desk>phone", "hub>desk>phone"):  # the originator, however it arrived
        assert engine.evaluate(P(instruction="x"), caller, work).rule == "no-phone", caller
    assert engine.evaluate(P(instruction="x"), "hub>desk", work).rule == "via-hub"  # anything relayed by the hub
    assert engine.evaluate(P(instruction="x"), "desk>laptop", work).rule == "default"
    assert engine.evaluate(P(instruction="x"), "smartphone", work).rule == "default"  # whole names, not substrings


# ---- approvals ----
def test_an_expired_request_cannot_be_approved_before_the_janitor_runs(svc, operator, admin):
    task = svc.submit(P(instruction="deploy it"), operator)
    stale = svc.get(task.id)
    stale.approval_expires_at = time.time() - 1
    svc.store.save_task(stale)
    with pytest.raises(Conflict, match="expired"):
        svc.decide(task.id, APPROVE, admin)
    assert svc.get(task.id).status is TaskStatus.EXPIRED


# ---- submission ----
def test_same_idempotency_key_from_many_threads_makes_one_task(svc, operator):
    ids, errors = [], []

    def submit():
        try:
            ids.append(svc.submit(P(instruction="x", idempotency_key="same"), operator).id)
        except Exception as e:  # before the fix: sqlite3.IntegrityError from the unique index
            errors.append(e)

    threads = [threading.Thread(target=submit) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(set(ids)) == 1 and len(svc.list()) == 1


def test_a_malformed_memory_reference_is_refused_at_submission(svc, operator):
    for bad in ("mem://proj", "http://example.com/x", "mem://proj/../etc"):
        with pytest.raises(PolicyError, match="invalid memory_ref"):
            svc.submit(P(instruction="x", memory_ref=bad), operator)
    assert svc.list() == []  # nothing was queued, let alone sent for approval
    assert svc.store.list_audit(limit=1)[0].action == "task.refused"
    # a well-formed reference to something that does not exist is still only known at run time
    task = wait_done(svc, svc.submit(P(instruction="x", memory_ref="mem://proj/missing"), operator).id)
    assert task.status is TaskStatus.FAILED


def test_command_agent_without_its_executable_is_not_offered(tmp_path):
    adapters = load_adapters({"real": AgentConfig(kind="command", argv=[PY, "-c", "pass"]),
                              "ghost": AgentConfig(kind="command", argv=["no-such-cli-xyz", "run"]),
                              "empty": AgentConfig(kind="command")})
    assert [adapters[n].available() for n in ("real", "ghost", "empty")] == [True, False, False]
    cfg = make_config(tmp_path, agents={"ghost": {"kind": "command", "argv": ["no-such-cli-xyz"]}})
    with TestClient(create_app(cfg)) as c:
        h = {"Authorization": f"Bearer {OPERATOR}"}
        assert c.get("/api/v1/node", headers=h).json()["agents"] == [{"name": "ghost", "kind": "command", "available": False}]
        r = c.post("/api/v1/tasks", headers=h, json={"target_node": "auto", "agent": "ghost", "instruction": "x"})
        assert r.status_code == 503 and "no online node offers agent 'ghost'" in r.json()["detail"]


# ---- logs ----
def test_log_chunks_never_split_a_character():
    text = "進度：完成 50%，下一步 ✓ done"
    raw = text.encode("utf-8")
    assert whole_characters(raw, True, True) == (0, raw)
    cut = raw[:4]  # one whole character and the first byte of the next
    assert whole_characters(cut, True, False) == (0, raw[:3])
    assert whole_characters(raw[4:10], False, False) == (2, raw[6:9])  # tail of one, a whole one, head of the next
    assert whole_characters(b"plain ascii", False, False) == (0, b"plain ascii")
    assert whole_characters(b"", False, False) == (0, b"")


def test_reading_a_log_in_tiny_pieces_reassembles_the_text(svc, operator):
    text = "中文字與 emoji 🚀 混在一起的輸出"
    task = wait_done(svc, svc.submit(P(instruction=text), operator).id)
    for limit in (1, 2, 3, 4, 5, 7):
        offset, parts = 0, []
        for _ in range(500):
            chunk = svc.read_log(task.id, offset=offset, limit=limit)
            parts.append(chunk.text)
            if chunk.eof:
                break
            assert chunk.next_offset > offset or limit < 4, "a chunk must make progress"
            offset = chunk.next_offset if chunk.next_offset > offset else offset + limit  # a 4-byte char needs 4
        assert "�" not in "".join(parts), limit
        if limit >= 4:
            assert "".join(parts).strip() == text.upper(), limit
    tail = svc.read_log(task.id, offset=-5)  # may start mid-character
    assert "�" not in tail.text


# ---- conversations ----
def test_a_message_posted_while_a_turn_is_being_submitted_is_kept(tmp_path):
    """The orchestrator used to save a conversation it had loaded before awaiting the
    network, erasing anything a person posted in between."""
    agents = {"talker": {"kind": "command", "argv": [PY, "-c", "print('ok')"]}}

    async def scenario():
        app = create_app(make_config(tmp_path, agents=agents))
        app.service.start()
        manager, fleet = app.conversations, app.fleet
        manager.poll_interval = 0.02
        real_submit = fleet.submit

        async def slow_submit(packet, caller):  # stands in for a slow or briefly unreachable peer
            await asyncio.sleep(0.3)
            return await real_submit(packet, caller)

        fleet.submit = slow_submit
        try:
            who = Principal("desktop", "operator")
            conv = manager.start(ConversationSpec(topic="t", max_turns=2, participants=[
                {"name": "a", "agent": "talker"}, {"name": "b", "agent": "talker"}]), who)
            await asyncio.sleep(0.1)  # the first turn is now inside slow_submit
            manager.post(conv.id, "please also check the tests", who, more_turns=3)
            for _ in range(400):
                done = manager.get(conv.id, who)
                if done.status != "running":
                    break
                await asyncio.sleep(0.02)
            return done
        finally:
            await manager.aclose()
            app.service.stop()

    done = asyncio.run(scenario())
    assert "human:desktop" in [m.author for m in done.messages]
    assert done.turn == done.max_turns == 3  # "three more turns from here" (it stood at 0) was kept too


# ---- pc_remote ----
def test_status_is_sampled_once_for_several_viewers(monkeypatch):
    samples = []
    monkeypatch.setattr(system, "_sample_status", lambda: samples.append(1) or {"n": len(samples)})
    monkeypatch.setattr(system, "_status_cache", None)
    assert [system.status()["n"] for _ in range(5)] == [1] * 5
    monkeypatch.setattr(system, "STATUS_TTL_S", 0)
    assert system.status()["n"] == 2
