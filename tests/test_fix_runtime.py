"""Regression tests for review findings in the runtime, conversations and the reverse link."""
import asyncio
import json
import time

import pytest
from conftest import PY, make_config, wait_done, wait_status

from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal
from a2a_fleet.config import PeerConfig
from a2a_fleet.conversations import ConversationSpec
from a2a_fleet.core.service import FleetService
from a2a_fleet.models import DelegationPacket, TaskStatus
from a2a_fleet.net import link
from a2a_fleet.net.transports import PeerError

OP = Principal("desktop", "operator")
ADMIN = Principal("admin", "admin")
AGENTS = {
    "sleep": {"kind": "command", "argv": [PY, "-c", "import time; time.sleep(30)"]},
    "talker": {"kind": "command", "argv": [PY, "-c", "print('ok')"]},
}
SLEEPERS = [{"name": "a", "agent": "sleep"}, {"name": "b", "agent": "sleep"}]


async def until(pred, timeout=15.0, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = pred()
        if value:
            return value
        await asyncio.sleep(step)
    raise AssertionError("condition not met in time")


def run_conv(tmp_path, scenario, **cfg):
    """Run `scenario(app)` on a node with the stand-in agents, in its own event loop."""
    async def main():
        app = create_app(make_config(tmp_path, agents=AGENTS, **cfg))
        app.service.start()
        app.conversations.poll_interval, app.conversations.retry_delay = 0.02, 0.02
        try:
            return await scenario(app)
        finally:
            await app.conversations.aclose()
            await asyncio.sleep(0.05)
            app.service.stop()
    return asyncio.run(main())


def first_task(m, conv_id):
    cur = m.get(conv_id, OP).current
    return cur and cur.get("task_id") and cur.get("state") == "running" and cur


# ---- 1. stop() must not run the queued tasks ----
def test_stop_leaves_queued_tasks_queued_for_the_next_start(tmp_path):
    cfg = make_config(tmp_path, max_concurrent_tasks=1)
    s = FleetService(cfg)
    s.start()
    running = s.submit(DelegationPacket(agent="sleep", instruction="x"), OP)
    wait_status(s, running.id, TaskStatus.RUNNING)
    queued = [s.submit(DelegationPacket(agent="echo", instruction=f"q{i}"), OP) for i in range(3)]
    s.stop()
    s2 = FleetService(cfg)
    assert [s2.store.get_task(t.id).status for t in queued] == [TaskStatus.QUEUED] * 3
    assert s2.store.get_task(running.id).status is TaskStatus.INTERRUPTED
    s2.start()
    try:
        assert all(wait_done(s2, t.id).status is TaskStatus.SUCCEEDED for t in queued)
    finally:
        s2.stop()


# ---- 2. following a turn must not overwrite a stop that arrived meanwhile ----
def test_a_stop_during_a_task_poll_is_kept_and_the_agent_cancelled(tmp_path):
    async def scenario(app):
        m, fleet = app.conversations, app.fleet
        in_get, release = asyncio.Event(), asyncio.Event()
        real_get = fleet.get

        async def slow_get(*a, **k):
            task = await real_get(*a, **k)
            if task.status == "running" and not release.is_set():
                in_get.set()
                await release.wait()  # the stop lands while the orchestrator is waiting here
            return task

        fleet.get = slow_get
        c = m.start(ConversationSpec(topic="t", max_turns=2, participants=SLEEPERS), OP)
        await asyncio.wait_for(in_get.wait(), 15)
        m.stop(c.id, OP)
        release.set()
        task_id = m.store.list_tasks(None, limit=1)[0].id
        await until(lambda: app.service.get(task_id).status is TaskStatus.CANCELLED)
        return m.get(c.id, OP)

    c = run_conv(tmp_path, scenario)
    assert c.status == "stopped" and c.current is None


# ---- 3. re-opening a stopped conversation retries the cancelled turn ----
def test_reopening_a_stopped_conversation_runs_the_turn_again(tmp_path):
    async def scenario(app):
        m = app.conversations
        c = m.start(ConversationSpec(topic="t", max_turns=2, participants=SLEEPERS), OP)
        first = (await until(lambda: first_task(m, c.id)))["task_id"]
        m.stop(c.id, OP)
        await until(lambda: app.service.get(first).status is TaskStatus.CANCELLED)
        m.post(c.id, "carry on", OP, more_turns=1)
        return await until(lambda: (lambda x: x.status != "running" or (
            x.current and x.current.get("task_id") not in (None, first)) and x)(m.get(c.id, OP)))

    c = run_conv(tmp_path, scenario)
    assert c.status == "running", c.reason
    assert c.attempt == 1


# ---- 4. the node chosen for "auto" is remembered before the turn is submitted ----
def test_auto_node_is_chosen_once_and_survives_a_restart(tmp_path):
    async def scenario(app):
        m, fleet = app.conversations, app.fleet
        placed, targets = [], []
        real_place, real_submit = fleet.place, fleet.submit

        async def place(packet, caller):
            placed.append(1)
            return await real_place(packet, caller)

        async def submit(packet, caller):
            targets.append(packet.target_node)
            return await real_submit(packet, caller)

        fleet.place, fleet.submit = place, submit
        c = m.start(ConversationSpec(topic="t", max_turns=2, participants=[
            {"name": "a", "agent": "sleep", "node": "auto"}, {"name": "b", "agent": "sleep"}]), OP)
        cur = await until(lambda: first_task(m, c.id))
        assert m.get(c.id, OP).participants[0].node == "test-node"
        await m.aclose()  # the hosting node goes down mid-turn ...
        await asyncio.sleep(0.05)
        m.resume_all()  # ... and picks the conversation up again
        await until(lambda: len(targets) == 2)
        await asyncio.sleep(0.1)
        return cur, m.get(c.id, OP), placed, targets

    cur, c, placed, targets = run_conv(tmp_path, scenario)
    assert placed == [1] and targets == ["test-node", "test-node"]
    assert c.status == "running" and c.current["task_id"] == cur["task_id"]  # same task, not a second run


# ---- 5. a failed submit keeps messages posted while the node was waited for ----
def test_failing_after_waiting_for_a_node_keeps_posted_messages(tmp_path):
    async def scenario(app):
        m, fleet = app.conversations, app.fleet
        posted, calls = asyncio.Event(), []

        async def submit(packet, caller):
            calls.append(1)
            if len(calls) == 1:
                raise PeerError(502, "peer 'far' is not linked")
            await posted.wait()
            raise PeerError(403, "token refused")

        fleet.submit = submit
        c = m.start(ConversationSpec(topic="t", max_turns=2, participants=[
            {"name": "a", "agent": "talker", "node": "far"}, {"name": "b", "agent": "talker"}]), OP)
        await until(lambda: (m.get(c.id, OP).current or {}).get("state") == "waiting_for_node")
        m.post(c.id, "are you there?", OP)
        posted.set()
        return await until(lambda: (lambda x: x.status != "running" and x)(m.get(c.id, OP)))

    c = run_conv(tmp_path, scenario)
    assert c.status == "failed" and "token refused" in c.reason
    assert [msg.text for msg in c.messages] == ["are you there?"]


# ---- 6. a 4xx while following a task ends the conversation instead of looping ----
def test_a_task_that_cannot_be_read_any_more_fails_the_conversation(tmp_path):
    async def scenario(app):
        m, fleet = app.conversations, app.fleet

        async def gone(*a, **k):
            raise PeerError(404, "no task (the peer was rebuilt)")

        fleet.get = gone
        c = m.start(ConversationSpec(topic="t", max_turns=2, participants=SLEEPERS), OP)
        return await until(lambda: (lambda x: x.status != "running" and x)(m.get(c.id, OP)))

    c = run_conv(tmp_path, scenario)
    assert c.status == "failed" and "rebuilt" in c.reason


def test_a_5xx_while_following_a_task_is_retried(tmp_path):
    async def scenario(app):
        m, fleet = app.conversations, app.fleet
        real_get, calls = fleet.get, []

        async def flaky(*a, **k):
            calls.append(1)
            if len(calls) <= 3:
                raise PeerError(502, "unreachable for now")
            return await real_get(*a, **k)

        fleet.get = flaky
        c = m.start(ConversationSpec(topic="t", max_turns=2, participants=[
            {"name": "a", "agent": "talker"}, {"name": "b", "agent": "talker"}]), OP)
        return await until(lambda: (lambda x: x.status != "running" and x)(m.get(c.id, OP)))

    assert run_conv(tmp_path, scenario).status == "completed"


# ---- 7. only the requester or an admin may post or ask on a conversation ----
def test_only_the_requester_or_an_admin_can_post(tmp_path):
    async def scenario(app):
        m = app.conversations
        other = Principal("mallory", "operator")
        room = m.start(ConversationSpec(topic="t", max_turns=1, participants=SLEEPERS), ADMIN)
        with pytest.raises(PermissionError):
            m.post(room.id, "do something else", other, more_turns=5)
        line = m.ask(OP, "hello", agent="talker")
        await until(lambda: m.get(line.id, OP).status != "running")
        with pytest.raises(PermissionError):
            m.ask(other, "and now me", agent="talker", thread_id=line.id)
        m.post(line.id, "forwarded by my hub", Principal("hub>desktop", "operator"))  # same originator
        m.post(room.id, "admin may", ADMIN)
        m.post(line.id, "admin may", ADMIN)
        return m.get(room.id, OP), m.get(line.id, OP)

    room, line = run_conv(tmp_path, scenario)
    assert [x.text for x in room.messages] == ["admin may"]
    assert [x.text for x in line.messages][-2:] == ["forwarded by my hub", "admin may"]


# ---- 8. more_turns never shrinks a larger limit ----
def test_more_turns_never_lowers_the_turn_limit(tmp_path):
    async def scenario(app):
        m = app.conversations
        c = m.start(ConversationSpec(topic="t", max_turns=10, participants=SLEEPERS), OP)
        return m.post(c.id, "one more", OP, more_turns=1)

    assert run_conv(tmp_path, scenario).max_turns == 10


# ---- 9. a live log never loses a character split at its current end ----
def test_live_log_keeps_a_character_split_at_the_current_end(svc, operator):
    t = svc.submit(DelegationPacket(agent="sleep", instruction="x"), operator)
    wait_status(svc, t.id, TaskStatus.RUNNING)
    path, raw = svc._log_path(t.id, "stdout"), "中文".encode()
    while not path.exists():  # "running" comes just before the (empty) log is made; that would erase our text
        time.sleep(0.01)
    with open(path, "ab") as f:
        f.write(raw[:4])
    a = svc.read_log(t.id, 0)
    with open(path, "ab") as f:
        f.write(raw[4:])
    b = svc.read_log(t.id, a.next_offset)
    assert a.text + b.text == "中文"


# ---- 10. agents do not inherit the node's credentials ----
def test_agents_do_not_see_the_nodes_secrets(tmp_path, monkeypatch):
    keys = ["FLEET_TOKEN", "LAP_TOKEN", "HUB_TOKEN", "MEM_TOKEN", "HOOK_SECRET", "BOT_TOKEN", "KEEP_ME"]
    for k in keys:
        monkeypatch.setenv(k, "value-" + k)
    dump = f"import json, os; print(json.dumps({{k: os.environ.get(k) for k in {keys!r}}}))"
    cfg = make_config(
        tmp_path, agents={"env": {"kind": "command", "argv": [PY, "-c", dump]}},
        peers=[{"name": "lap", "url": "http://127.0.0.1:9", "token_env": "LAP_TOKEN"}],
        uplinks=[{"name": "hub", "url": "http://127.0.0.1:9", "token_env": "HUB_TOKEN"}],
        memory=[{"namespace": "*", "kind": "file", "root": str(tmp_path / "mem"), "token_env": "MEM_TOKEN"}],
        notifiers={"hook": {"kind": "webhook", "events": [], "url": "http://127.0.0.1:9",
                            "secret_env": "HOOK_SECRET", "bot_token_env": "BOT_TOKEN"}})
    s = FleetService(cfg)
    s.start()
    try:
        t = wait_done(s, s.submit(DelegationPacket(agent="env", instruction="x"), OP).id)
    finally:
        s.stop()
    seen = json.loads(t.summary)
    assert seen == {**{k: None for k in keys}, "KEEP_ME": "value-KEEP_ME"}


# ---- 11/12. the mailbox drops requests whose caller gave up, and stays online while polled ----
def test_mailbox_drops_requests_whose_caller_gave_up(monkeypatch):
    async def scenario():
        box = link.MailboxTransport(PeerConfig(name="edge", transport="mailbox"))
        box._last_poll = time.time()
        monkeypatch.setattr(link, "REQUEST_TIMEOUT_S", 0.05)
        with pytest.raises(PeerError):
            await box.request("desktop", "POST", "/tasks", json={"instruction": "late"})  # timed out
        monkeypatch.setattr(link, "REQUEST_TIMEOUT_S", 60)
        abandoned = asyncio.create_task(box.request("desktop", "POST", "/tasks/x/cancel"))
        await asyncio.sleep(0.01)
        abandoned.cancel()  # the caller went away
        live = asyncio.create_task(box.request("desktop", "GET", "/tasks/y"))
        await asyncio.sleep(0.01)
        batch = await box.poll(0.2)
        assert [env["path"] for env in batch] == ["/tasks/y"]
        assert box.respond(batch[0]["id"], 200, {"ok": True})
        assert await live == {"ok": True}
        assert await box.poll(0.05) == []

    asyncio.run(scenario())


def test_mailbox_is_online_while_a_long_poll_waits(monkeypatch):
    async def scenario():
        monkeypatch.setattr(link, "ONLINE_WINDOW_S", 0.05)
        box = link.MailboxTransport(PeerConfig(name="edge", transport="mailbox"))
        waiting = asyncio.create_task(box.poll(1.0))
        await asyncio.sleep(0.2)  # longer than the window, shorter than the poll
        assert box.online()
        await waiting
        await asyncio.sleep(0.1)
        assert not box.online()

    asyncio.run(scenario())
