import sqlite3
import time

import pytest
from conftest import PY, wait_done, wait_status

from a2a_fleet.auth import Principal
from a2a_fleet.core.policy import PolicyError
from a2a_fleet.core.service import Conflict, FleetService, NotFound
from a2a_fleet.models import ApprovalDecision, DelegationPacket, TaskStatus


def P(**kw):
    kw.setdefault("agent", "echo")
    return DelegationPacket(**kw)


def test_runs_task_and_returns_summary(svc, operator):
    t = wait_done(svc, svc.submit(P(instruction="hello 世界"), operator).id)
    assert t.status is TaskStatus.SUCCEEDED
    assert t.summary == "HELLO 世界"
    assert t.exit_code == 0
    chunk = svc.read_log(t.id)
    assert "HELLO" in chunk.text and chunk.eof


def test_failed_agent(svc, operator):
    t = wait_done(svc, svc.submit(P(agent="fail", instruction="x"), operator).id)
    assert t.status is TaskStatus.FAILED and t.exit_code == 3 and "boom" in t.summary


def test_memory_ref_is_resolved_on_the_executing_node(svc, operator):
    t = wait_done(svc, svc.submit(P(instruction="go", memory_ref="mem://proj/spec"), operator).id)
    assert "THE SPEC SAYS HELLO" in t.summary


def test_bad_memory_ref_fails_the_task(svc, operator):
    t = wait_done(svc, svc.submit(P(instruction="go", memory_ref="mem://proj/missing"), operator).id)
    assert t.status is TaskStatus.FAILED and "memory not found" in t.error


def test_workdir_outside_allowlist_is_refused(svc, operator, tmp_path):
    with pytest.raises(PolicyError, match="outside allowed_workdirs"):
        svc.submit(P(instruction="x", workdir=str(tmp_path)), operator)


def test_unknown_agent_is_refused(svc, operator):
    with pytest.raises(PolicyError, match="unknown agent"):
        svc.submit(P(agent="nope", instruction="x"), operator)


def test_viewer_cannot_run(svc):
    with pytest.raises(PermissionError):
        svc.submit(P(instruction="x"), Principal("watcher", "viewer"))


def test_policy_deny(svc, operator):
    t = svc.submit(P(instruction="print the SECRET"), operator)
    assert t.status is TaskStatus.REJECTED and t.policy_rule == "no-secrets"


def test_approval_flow(svc, operator, admin):
    t = svc.submit(P(instruction="deploy it"), operator)
    assert t.status is TaskStatus.PENDING_APPROVAL
    with pytest.raises(PermissionError):  # operators have no approve scope
        svc.decide(t.id, ApprovalDecision(decision="approve"), operator)
    svc.decide(t.id, ApprovalDecision(decision="approve"), admin)
    done = wait_done(svc, t.id)
    assert done.status is TaskStatus.SUCCEEDED and done.approval.decided_by == "admin"
    with pytest.raises(Conflict):  # a decision is accepted exactly once
        svc.decide(t.id, ApprovalDecision(decision="approve"), admin)


def test_rejection(svc, operator, admin):
    t = svc.submit(P(instruction="deploy it"), operator)
    t = svc.decide(t.id, ApprovalDecision(decision="reject", reason="not today"), admin)
    assert t.status is TaskStatus.REJECTED and "not today" in t.error


def test_no_self_approval(svc, admin):
    t = svc.submit(P(instruction="deploy it"), admin)
    with pytest.raises(PermissionError, match="own task"):
        svc.decide(t.id, ApprovalDecision(decision="approve"), admin)


def test_approval_expires(svc, operator):
    t = svc.submit(P(instruction="deploy it"), operator)
    svc.sweep(now=time.time() + svc.cfg.policy.approval_ttl_s + 1)
    assert svc.get(t.id).status is TaskStatus.EXPIRED


def test_cancel_running_task_kills_it(svc, operator):
    t = svc.submit(P(agent="sleep", instruction="x"), operator)
    wait_status(svc, t.id, TaskStatus.RUNNING)
    svc.cancel(t.id, operator)
    assert wait_done(svc, t.id).status is TaskStatus.CANCELLED


def test_only_requester_or_admin_can_cancel(svc, operator, admin):
    t = svc.submit(P(agent="sleep", instruction="x"), operator)
    with pytest.raises(PermissionError):
        svc.cancel(t.id, Principal("other", "operator"))
    svc.cancel(t.id, admin)
    assert wait_done(svc, t.id).status is TaskStatus.CANCELLED


def test_timeout(svc, operator):
    t = svc.submit(P(agent="sleep", instruction="x", timeout_s=1), operator)
    assert wait_done(svc, t.id).status is TaskStatus.TIMED_OUT


def test_idempotency_key_returns_same_task(svc, operator):
    a = svc.submit(P(instruction="x", idempotency_key="k1"), operator)
    b = svc.submit(P(instruction="x", idempotency_key="k1"), operator)
    assert a.id == b.id and len(svc.list()) == 1


def test_action_agent_runs_only_whitelisted_names(svc, operator):
    ok = wait_done(svc, svc.submit(P(agent="action", instruction="hello"), operator).id)
    assert ok.status is TaskStatus.SUCCEEDED and "hi from action" in ok.summary
    bad = wait_done(svc, svc.submit(P(agent="action", instruction="calc.exe"), operator).id)
    assert bad.status is TaskStatus.FAILED and "unknown action" in bad.error


def test_queue_respects_concurrency_limit(svc, operator):
    ids = [svc.submit(P(agent="sleep", instruction="x"), operator).id for _ in range(3)]
    wait_status(svc, ids[0], TaskStatus.RUNNING)
    wait_status(svc, ids[1], TaskStatus.RUNNING)
    # both workers are busy running, so the third id is still unclaimed in the queue
    assert list(svc._queue.queue) == [ids[2]]
    assert svc.get(ids[2]).status is TaskStatus.QUEUED
    for i in ids:
        svc.cancel(i, operator)
    assert all(wait_done(svc, i).status is TaskStatus.CANCELLED for i in ids)


def test_running_tasks_are_marked_interrupted_after_restart(cfg, operator):
    s = FleetService(cfg)
    t = s.submit(P(instruction="x"), operator)  # never started: no workers
    task = s.get(t.id)
    task.status = TaskStatus.RUNNING
    s.store.save_task(task)
    s.store.close()
    s2 = FleetService(cfg)
    s2.start()
    try:
        assert s2.get(t.id).status is TaskStatus.INTERRUPTED
    finally:
        s2.stop()


def test_audit_chain_detects_tampering(svc, operator, cfg):
    wait_done(svc, svc.submit(P(instruction="hello"), operator).id)
    result = svc.store.verify_audit()
    assert result["ok"] and result["events"] >= 4
    actions = [e.action for e in svc.store.list_audit()]
    assert {"task.submitted", "task.started", "task.finished"} <= set(actions)
    db = sqlite3.connect(cfg.data_dir / "fleet.db")
    db.execute("UPDATE audit SET actor='mallory' WHERE action='task.submitted'")
    db.commit()
    db.close()
    assert svc.store.verify_audit()["ok"] is False


def test_antigravity_adapter_reads_its_event_stream(tmp_path):
    from a2a_fleet.agents import load_adapters
    from a2a_fleet.config import AgentConfig
    from a2a_fleet.models import Task

    adapter = load_adapters({"agy": AgentConfig(kind="antigravity", command=PY)})["agy"]
    task = Task(node="n", status=TaskStatus.QUEUED, requester="r",
                packet=DelegationPacket(agent="agy", instruction="x", resume_session="conv-1"))
    inv = adapter.build(task, 'say "hi"\n二行')
    assert inv.argv[-2:] == ["--conversation", "conv-1"] and "--input-format" in inv.argv
    import json
    assert json.loads(inv.stdin) == {"event": "user", "message": {"role": "user", "content": 'say "hi"\n二行'}}

    out, err = tmp_path / "o", tmp_path / "e"
    err.write_text("")
    out.write_text('{"event":"init","conversation_id":"c9"}\n'
                   '{"event":"step_update","step_update":{"step_type":"agent_response","text_delta":"hel"}}\n'
                   '{"event":"result","result":{"conversation_id":"c9","status":"SUCCESS","response":"hello\\n","num_turns":1}}\n')
    r = adapter.parse(out, err, 0)
    assert (r.ok, r.summary, r.session_id, r.meta) == (True, "hello", "c9", {"num_turns": 1})
    out.write_text('{"event":"result","result":{"conversation_id":"c9","status":"ERROR","error":"empty prompt"}}\n')
    bad = adapter.parse(out, err, 1)
    assert not bad.ok and bad.summary == "empty prompt"
    out.write_text("")
    assert not adapter.parse(out, err, 1).ok
    # seen live: in its default request-review mode a refused action ends the run with SUCCESS and no text
    out.write_text('{"event":"result","result":{"conversation_id":"c9","status":"SUCCESS","response":"",'
                   '"denied_actions":[{"action":"read_file","display_name":"ReadFile"}]}}\n')
    denied = adapter.parse(out, err, 0)
    assert not denied.ok and "not allowed to: ReadFile" in denied.summary
    assert '"--dangerously-skip-permissions"' in denied.summary


def test_claude_adapter_fails_a_run_that_was_refused_permissions(tmp_path):
    from a2a_fleet.agents import load_adapters
    from a2a_fleet.config import AgentConfig

    adapter = load_adapters({"c": AgentConfig(kind="claude", command=PY)})["c"]
    out, err = tmp_path / "o", tmp_path / "e"
    err.write_text("")
    out.write_text('{"type":"result","subtype":"success","is_error":false,"result":"I could not run it.","session_id":"s1",'
                   '"permission_denials":[{"tool_name":"Bash","tool_use_id":"t1","tool_input":{}}]}\n')
    r = adapter.parse(out, err, 0)
    assert not r.ok and r.session_id == "s1"
    assert r.summary.startswith("I could not run it.") and "not allowed to: Bash" in r.summary
    out.write_text('{"type":"result","subtype":"success","is_error":false,"result":"done","session_id":"s1","permission_denials":[]}\n')
    assert adapter.parse(out, err, 0).ok


def test_a_run_that_did_not_finish_is_not_reported_as_exit_code_0(svc, operator, monkeypatch):
    from a2a_fleet.agents import AgentResult

    adapter = svc.adapters["echo"]
    monkeypatch.setattr(adapter, "parse", lambda out, err, code: AgentResult(False, "refused", None))
    t = wait_done(svc, svc.submit(P(instruction="x"), operator).id)
    assert t.status is TaskStatus.FAILED and t.error == "the agent stopped without finishing; see the result"


def _waiting_for(svc, task_id, holder, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        t = svc.get(task_id)
        if t.meta.get("waiting_for") == holder:
            return t
        time.sleep(0.05)
    raise AssertionError(f"{task_id} is not waiting for {holder}: {svc.get(task_id).meta}")


def test_one_task_at_a_time_per_agent_session(svc, operator):
    """Two runs resuming one session both report success, but the agent keeps only one
    of the turns; so the second waits for the first."""
    first = svc.submit(P(agent="sleep", instruction="x", resume_session="s1"), operator).id
    wait_status(svc, first, TaskStatus.RUNNING)
    second = svc.submit(P(agent="sleep", instruction="y", resume_session="s1"), operator).id
    assert _waiting_for(svc, second, first).status is TaskStatus.QUEUED
    # another session, or the same id for another agent, is not held up
    assert wait_done(svc, svc.submit(P(instruction="z", resume_session="s1"), operator).id).status is TaskStatus.SUCCEEDED
    assert svc.get(second).status is TaskStatus.QUEUED
    svc.cancel(first, operator)
    wait_status(svc, second, TaskStatus.RUNNING)
    assert "waiting_for" not in svc.get(second).meta
    svc.cancel(second, operator)
    assert wait_done(svc, second).status is TaskStatus.CANCELLED


def test_a_cancelled_waiter_does_not_strand_the_next(svc, operator):
    holder = svc.submit(P(agent="sleep", instruction="x", resume_session="s9"), operator).id
    wait_status(svc, holder, TaskStatus.RUNNING)
    a = svc.submit(P(agent="sleep", instruction="a", resume_session="s9"), operator).id
    b = svc.submit(P(agent="sleep", instruction="b", resume_session="s9"), operator).id
    _waiting_for(svc, a, holder)
    _waiting_for(svc, b, holder)
    svc.cancel(a, operator)
    svc.cancel(holder, operator)
    wait_status(svc, b, TaskStatus.RUNNING)
    assert wait_done(svc, a).status is TaskStatus.CANCELLED
    svc.cancel(b, operator)
    assert wait_done(svc, b).status is TaskStatus.CANCELLED


def test_threads_group_tasks_by_session(svc, operator):
    for text, session in (("start s1", "s1"), ("more s1", "s1"), ("start s2", "s2")):
        wait_done(svc, svc.submit(P(instruction=text, resume_session=session), operator).id)
    alone = wait_done(svc, svc.submit(P(instruction="no session"), operator).id)  # echo reports none
    room = P(instruction="a room's turn", resume_session="s1", labels={"conversation": "c_1"})
    wait_done(svc, svc.submit(room, operator).id)  # its thread is the conversation, not s1
    rows = {t["key"]: t for t in svc.threads()}
    assert set(rows) == {"echo:s1", "echo:s2", f"task:{alone.id}"}
    s1 = rows["echo:s1"]
    assert (s1["turns"], s1["title"], s1["last_summary"], s1["session_id"], s1["in_use"]) == (2, "start s1", "MORE S1", "s1", False)
    assert s1["requesters"] == ["desktop"] and s1["first_at"] <= s1["last_at"] and s1["pending_approval"] == []
    assert rows[f"task:{alone.id}"]["session_id"] is None
    key, turns = svc.thread("echo:s1")
    assert key == "echo:s1" and [t.packet.instruction for t in turns] == ["start s1", "more s1"]  # oldest first
    with pytest.raises(NotFound):
        svc.thread("echo:nope")


def test_a_task_alone_moves_to_its_session_thread(svc, operator):
    """A first turn has no session id until the agent reports it; its old key still finds it."""
    t = wait_done(svc, svc.submit(P(instruction="first"), operator).id)
    t.session_id = "s7"  # as if the agent had reported one
    svc.store.save_task(t)
    assert svc.thread(f"task:{t.id}")[0] == "echo:s7"


def test_threads_flag_turns_waiting_for_approval(svc, operator):
    t = svc.submit(P(instruction="deploy it", resume_session="s3"), operator)  # the "risky" rule
    row = next(r for r in svc.threads() if r["key"] == "echo:s3")
    assert row["pending_approval"] == [t.id] and row["last_status"] == "pending_approval"


def test_a_queued_task_whose_agent_is_gone_fails_and_frees_its_session(svc, operator):
    holder = svc.submit(P(agent="sleep", instruction="x", resume_session="s5"), operator).id
    wait_status(svc, holder, TaskStatus.RUNNING)
    gone = svc.submit(P(agent="sleep", instruction="y", resume_session="s5"), operator).id
    _waiting_for(svc, gone, holder)
    after = svc.submit(P(agent="sleep", instruction="z", resume_session="s5"), operator).id
    _waiting_for(svc, after, holder)
    del svc.adapters["sleep"]  # as if the config dropped the agent while these waited
    svc.cancel(holder, operator)
    for t in (gone, after):
        done = wait_done(svc, t)
        assert done.status is TaskStatus.FAILED and "KeyError" in done.error
    for _ in range(100):  # the status is saved a moment before the session is released
        if not svc._session_holder:
            break
        time.sleep(0.02)
    assert not svc._session_holder
