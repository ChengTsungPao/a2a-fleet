"""Cloud -> edge -> cloud hand-off, modelled as a two-participant conversation.

The original design called for "suspend the cloud task, run the private part
on the edge, resume the cloud task". Here that is: the cloud agent speaks, the
edge agent speaks, the cloud agent speaks again in its own session. Nothing
stays running while the edge is offline; the state is the conversation record.
"""
import asyncio

from conftest import PY, make_config

from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal
from a2a_fleet.conversations import ConversationSpec
from a2a_fleet.net.transports import PeerError

AGENTS = {
    # each stand-in agent says who it is and how much of the conversation it was shown
    "planner": {"kind": "command", "argv": [PY, "-c", "import sys; t=sys.stdin.read(); print('PLAN' if '[edge]' not in t else 'FINAL using ' + t.split('[edge]')[1].split()[0])"]},
    "measurer": {"kind": "command", "argv": [PY, "-c", "print('measured=42')"]},
}
SPEC = ConversationSpec(topic="Plan a change, measure it on the device, then finish the plan.", max_turns=3, participants=[
    {"name": "cloud", "agent": "planner", "role": "plans with public data"},
    {"name": "edge", "agent": "measurer", "node": "home-pc", "role": "runs on the device; raw data stays there"}])


def run_handoff(tmp_path, offline_attempts, node_wait_s=3600):
    async def scenario():
        app = create_app(make_config(tmp_path, agents=AGENTS, conversation_node_wait_s=node_wait_s))
        app.service.start()
        manager, fleet = app.conversations, app.fleet
        manager.poll_interval, manager.retry_delay = 0.02, 0.05
        real_submit, attempts, seen_states = fleet.submit, [], []

        async def submit(packet, caller):
            """`home-pc` is this same process, but unreachable for the first few attempts."""
            if packet.target_node == "home-pc":
                attempts.append(1)
                if len(attempts) <= offline_attempts:
                    raise PeerError(502, "peer 'home-pc' is not linked (it has not polled recently)")
                packet = packet.model_copy(update={"target_node": None})
            return await real_submit(packet, caller)

        fleet.submit = submit
        try:
            conv = manager.start(SPEC, Principal("desktop", "operator"))
            for _ in range(600):
                now = manager.get(conv.id, Principal("desktop", "operator"))
                if now.current and now.current.get("state") not in seen_states:
                    seen_states.append(now.current.get("state"))
                if now.status != "running":
                    break
                await asyncio.sleep(0.01)
            return now, len(attempts), seen_states
        finally:
            await manager.aclose()
            app.service.stop()

    return asyncio.run(scenario())


def test_handoff_waits_for_the_edge_and_resumes(tmp_path):
    conv, attempts, states = run_handoff(tmp_path, offline_attempts=3)
    assert conv.status == "completed" and attempts == 4  # three refusals, then it came online
    assert "waiting_for_node" in states  # visible to the UI while the edge was away
    assert [m.author for m in conv.messages] == ["cloud", "edge", "cloud"]
    assert [m.text for m in conv.messages] == ["PLAN", "measured=42", "FINAL using measured=42"]
    assert conv.current is None


def test_handoff_gives_up_when_the_edge_never_returns(tmp_path):
    conv, attempts, _ = run_handoff(tmp_path, offline_attempts=10**6, node_wait_s=0)
    assert conv.status == "failed" and "home-pc" in conv.reason and "not linked" in conv.reason
    assert [m.author for m in conv.messages] == ["cloud"] and attempts >= 1  # the cloud's first step is kept
