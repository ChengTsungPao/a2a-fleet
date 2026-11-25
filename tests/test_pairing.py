"""Pairing with a code, discovery, and what survives a restart."""
import asyncio

import httpx
import pytest
from conftest import VIEWER, Node, free_port, pair, run_remote

from a2a_fleet import state
from a2a_fleet.cli.setup import autostart_plan, harness_commands, stdio_config
from a2a_fleet.core.errors import Refused
from a2a_fleet.net import discovery


def H(t):
    return {"Authorization": f"Bearer {t}"}


def test_a_code_pairs_both_directions_without_restart(two):
    a, b = two
    assert httpx.get(a.url + "/pair/hello").json() == {"fleet": True, "node": "desk", "version": a.app.fleet.local.node_info()["version"], "pairing_open": False}
    pair(a, b)
    assert a.api("GET", "/pair/status").json()["last_paired"] == "lap"
    # each side can now delegate to the other, and is attributed by name
    there = run_remote(a, "lap")
    assert there["status"] == "succeeded" and there["summary"] == "PAIRED" and there["requester"] == "desk>admin"
    back = run_remote(b, "desk")
    assert back["status"] == "succeeded" and back["requester"] == "lap>admin"
    assert [n["name"] for n in a.api("GET", "/nodes").json()] == ["desk", "lap"]


def test_pairing_survives_a_restart_and_leaves_the_config_alone(two):
    a, b = two
    before = a.config.read_text(encoding="utf-8")
    pair(a, b)
    assert a.config.read_text(encoding="utf-8") == before  # your file is never rewritten
    managed = state.load(a.config.parent / state.MANAGED_FILE)
    assert [p.name for p in managed.peers] == ["lap"] and [t.name for t in managed.tokens] == ["lap"]
    a.stop()
    a.start()
    assert run_remote(a, "lap")["status"] == "succeeded"
    assert run_remote(b, "desk")["status"] == "succeeded"


def test_the_code_is_the_only_way_in(two):
    a, b = two
    claim = {"node": "lap", "port": b.port, "token": "t" * 32}
    # no window open
    assert httpx.post(a.url + "/pair/claim", json={**claim, "code": "000000"}).status_code == 403
    code = a.api("POST", "/pair/open").json()["code"]
    assert httpx.get(a.url + "/pair/hello").json()["pairing_open"] is True
    wrong = "111-111" if code != "111-111" else "222-222"
    r = b.api("POST", "/pair/join", json={"url": a.url, "code": wrong})
    assert r.status_code == 403 and "wrong pairing code" in r.json()["detail"]
    assert b.api("GET", "/nodes").json()[0]["name"] == "lap" and len(b.api("GET", "/nodes").json()) == 1
    # an address that guesses wrong too often is locked out, even with the right code
    for _ in range(4):
        httpx.post(a.url + "/pair/claim", json={**claim, "code": wrong})
    r = b.api("POST", "/pair/join", json={"url": a.url, "code": code})
    assert r.status_code == 403 and "too many wrong pairing codes" in r.json()["detail"]
    # a code works once
    code = pair(a, b)
    assert httpx.post(a.url + "/pair/claim", json={**claim, "node": "other", "code": code}).status_code == 403
    # only admins open, join or look
    assert a.api("POST", "/pair/open", token=VIEWER).status_code == 403
    assert a.api("GET", "/discover", token=VIEWER).status_code == 403


def test_unpair_and_same_name_refused(two, tmp_path):
    a, b = two
    pair(a, b)
    assert a.api("DELETE", "/peers/lap").status_code == 200
    r = a.api("POST", "/tasks", json={"target_node": "lap", "agent": "echo", "instruction": "x"})
    assert r.status_code == 404
    # lap's token on desk is revoked too
    assert b.api("POST", "/tasks", json={"target_node": "desk", "agent": "echo", "instruction": "x"}).status_code == 401
    twin = Node(tmp_path / "twin", "desk")
    try:
        code = a.api("POST", "/pair/open").json()["code"]
        r = twin.api("POST", "/pair/join", json={"url": a.url, "code": code})
        assert r.status_code == 403 and "different node_name" in r.json()["detail"]
    finally:
        twin.stop()


def test_discovery_finds_nodes_on_a_subnet(two):
    a, b = two
    found = asyncio.run(discovery.scan(["127.0.0.1/32"], [a.port, b.port, free_port()]))
    assert sorted(f["node"] for f in found) == ["desk", "lap"]
    r = a.api("GET", "/discover", params={"subnet": "127.0.0.1/32", "port": [a.port, b.port]}).json()
    flags = {n["node"]: (n["self"], n["paired"]) for n in r["nodes"]}
    assert flags == {"desk": (True, False), "lap": (False, False)}
    with pytest.raises(Refused, match="too large"):
        discovery.hosts_of(["10.0.0.0/8"])


def test_issue_token_for_a_local_harness(two):
    a, _ = two
    tok = a.api("POST", "/tokens", json={"name": "codex", "role": "operator"}).json()["token"]
    assert a.api("GET", "/me", token=tok).json()["name"] == "codex"
    again = a.api("POST", "/tokens", json={"name": "codex"}).json()["token"]
    assert a.api("GET", "/me", token=tok).status_code == 401  # re-issuing replaces the old one
    assert a.api("GET", "/me", token=again).status_code == 200
    assert a.api("POST", "/tokens", token=again, json={"name": "x"}).status_code == 403


def test_harness_registration_commands():
    claude = harness_commands("claude", "http://10.1.1.2:8765", "flt_x")[0]
    assert claude[:6] == ["claude", "mcp", "add", "--transport", "http", "--scope"]
    assert "http://10.1.1.2:8765/mcp" in claude and "Authorization: Bearer flt_x" in claude
    codex = harness_commands("codex", "http://10.1.1.2:8765", "flt_x")[0]
    assert codex[:4] == ["codex", "mcp", "add", "fleet"] and codex[-1] == "mcp-stdio"
    agy = harness_commands("antigravity", "http://10.1.1.2:8765", "flt_x")[0]
    assert agy[:3] == ["agy", "mcp", "add"] and agy[-2:] == ["fleet", "http://10.1.1.2:8765/mcp"]
    assert harness_commands("some-other-harness", "u", "t") is None  # configured by pasting JSON
    entry = stdio_config("http://10.1.1.2:8765", "flt_x")["mcpServers"]["fleet"]
    assert entry["args"] == ["--url", "http://10.1.1.2:8765", "mcp-stdio"] and entry["env"] == {"FLEET_TOKEN": "flt_x"}
    commands, _, _ = autostart_plan(__import__("pathlib").Path("fleet.toml"))
    assert commands and all(isinstance(c, list) for c in commands)


def test_peer_problems_are_reported_as_502(tmp_path, monkeypatch):
    """A peer that is down, or has no token configured, is a gateway error with a useful message."""
    from a2a_fleet.config import PeerConfig

    a = Node(tmp_path / "a", "desk")
    try:
        a.app.fleet.add_peer(PeerConfig(name="gone", url=f"http://127.0.0.1:{free_port()}", token="t" * 20))
        a.app.fleet.add_peer(PeerConfig(name="no-token", url="http://127.0.0.1:1", token_env="UNSET_PEER_TOKEN"))
        body = {"agent": "echo", "instruction": "x"}
        down = a.api("POST", "/tasks", json={**body, "target_node": "gone"})
        assert down.status_code == 502 and "unreachable" in down.json()["detail"]
        missing = a.api("POST", "/tasks", json={**body, "target_node": "no-token"})
        assert missing.status_code == 502 and "fleet pair" in missing.json()["detail"]
        states = {n["name"]: n["online"] for n in a.api("GET", "/nodes").json()}
        assert states == {"desk": True, "gone": False, "no-token": False}
    finally:
        a.stop()


def test_threads_of_a_paired_node_are_read_from_this_one(two):
    a, b = two
    pair(a, b)
    r = a.api("POST", "/tasks", json={"target_node": "lap", "agent": "echo", "instruction": "hi", "resume_session": "sess-1"})
    assert r.status_code == 201, r.text
    for _ in range(200):
        rows = a.api("GET", "/threads", params={"node": "lap"}).json()
        if rows and not rows[0]["in_use"]:
            break
    assert [(t["key"], t["node"], t["turns"]) for t in rows] == [("echo:sess-1", "lap", 1)]
    th = a.api("GET", "/thread", params={"node": "lap", "key": "echo:sess-1"}).json()
    assert th["key"] == "echo:sess-1" and [t["summary"] for t in th["tasks"]] == ["HI"]
    assert a.api("GET", "/thread", params={"key": "echo:none"}).status_code == 404
    assert a.api("GET", "/threads", token=VIEWER).status_code == 200  # reading is enough
