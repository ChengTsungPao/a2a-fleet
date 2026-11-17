"""Unit tests for the pieces that need no running node: adapters, policy,
memory, notifications, storage, state files, discovery helpers, plugins."""
import io
import json
import sys
import time

import httpx
import pytest
from conftest import OPERATOR, PY, make_config, wait_done
from fastapi.testclient import TestClient

from a2a_fleet import state
from a2a_fleet.agents import REGISTRY, load_adapters, resolve_command
from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal, hash_token
from a2a_fleet.config import AgentConfig, Config, MemoryProviderConfig, NotifierConfig, PeerConfig, TokenConfig, load_config
from a2a_fleet.conversations import STRATEGIES
from a2a_fleet.core import memory
from a2a_fleet.core.errors import Refused
from a2a_fleet.core.policy import PolicyEngine
from a2a_fleet.entry.mcp_stdio import run as run_bridge
from a2a_fleet.models import DelegationPacket, Task, TaskStatus
from a2a_fleet.net import discovery


def task_for(agent, **packet):
    return Task(node="n", status=TaskStatus.QUEUED, requester="r",
                packet=DelegationPacket(agent=agent, instruction="x", **packet))


def write(path, *lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---------- agent adapters ----------
def test_claude_adapter(tmp_path):
    adapter = load_adapters({"c": AgentConfig(kind="claude", command=PY, extra_args=["--permission-mode", "plan"])})["c"]
    inv = adapter.build(task_for("c", resume_session="s-1"), "do it")
    assert inv.stdin == "do it" and inv.argv[-2:] == ["--resume", "s-1"] and "--permission-mode" in inv.argv
    assert "stream-json" in inv.argv and adapter.available()

    err = write(tmp_path / "e", "")
    out = write(tmp_path / "o", '{"type":"system","subtype":"init","session_id":"s-9"}',
                '{"type":"assistant","message":{"content":[{"type":"text","text":"hi"}]}}', "not json",
                '{"type":"result","result":"all done","session_id":"s-9","total_cost_usd":0.12,"num_turns":2}')
    r = adapter.parse(out, err, 0)
    assert (r.ok, r.summary, r.session_id) == (True, "all done", "s-9") and r.meta == {"total_cost_usd": 0.12, "num_turns": 2}
    assert r.cost_usd == 0.12
    write(out, '{"type":"result","result":"it broke","is_error":true,"session_id":"s-9"}')
    assert not adapter.parse(out, err, 0).ok
    write(out, '{"type":"system","session_id":"s-9"}')
    write(err, "Not logged in")
    no_result = adapter.parse(out, err, 1)
    assert not no_result.ok and no_result.summary == "Not logged in" and no_result.session_id == "s-9"


def test_codex_adapter(tmp_path):
    adapter = load_adapters({"c": AgentConfig(kind="codex", command=PY)})["c"]
    fresh = adapter.build(task_for("c"), "p").argv
    resumed = adapter.build(task_for("c", resume_session="t-1"), "p").argv
    assert fresh[-1] == "-" and "resume" not in fresh and resumed[resumed.index("exec") + 1:][:2] == ["resume", "t-1"]

    err = write(tmp_path / "e", "")
    out = write(tmp_path / "o", '{"type":"thread.started","thread_id":"t-9"}',
                '{"type":"item.completed","item":{"type":"agent_message","text":"first"}}',
                '{"type":"item.completed","item":{"type":"command_execution","command":"ls"}}',
                '{"type":"item.completed","item":{"type":"agent_message","text":"final answer"}}')
    r = adapter.parse(out, err, 0)
    assert (r.ok, r.summary, r.session_id) == (True, "final answer", "t-9")
    assert r.cost_usd is None  # codex reports no price
    write(out, '{"type":"thread.started","thread_id":"t-9"}', '{"type":"turn.failed","error":{"message":"quota"}}')
    failed = adapter.parse(out, err, 1)
    assert not failed.ok and "quota" in failed.summary


def test_missing_executable_is_reported_plainly():
    assert resolve_command("definitely-not-a-real-command-xyz") is None
    adapter = load_adapters({"c": AgentConfig(kind="claude", command="definitely-not-a-real-command-xyz")})["c"]
    assert not adapter.available()
    with pytest.raises(FileNotFoundError, match="agents.c.command"):
        adapter.build(task_for("c"), "p")
    with pytest.raises(ValueError, match="unknown kind"):
        load_adapters({"x": AgentConfig(kind="nope")})
    with pytest.raises(ValueError, match="argv is empty"):
        load_adapters({"x": AgentConfig(kind="command")})["x"].build(task_for("x"), "p")


def test_a_plugin_adds_an_agent_kind_and_a_turn_strategy(tmp_path, monkeypatch):
    """The documented extension path: a module listed in `plugins` registers new kinds."""
    (tmp_path / "my_fleet_plugin.py").write_text('''
import sys
from a2a_fleet.agents import AgentAdapter, AgentResult, Invocation, register
from a2a_fleet.conversations import register_strategy

@register("shout")
class Shout(AgentAdapter):
    def build(self, task, prompt):
        return Invocation([sys.executable, "-c", "import sys; print(sys.stdin.read().upper() + '!')"], stdin=prompt)
    def parse(self, stdout, stderr, exit_code):
        return AgentResult(ok=exit_code == 0, summary=stdout.read_text().strip(), session_id="plugin-session")

@register_strategy("last_first")
def last_first(conv):
    return conv.participants[-1 - conv.turn % len(conv.participants)]
''', encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    cfg = make_config(tmp_path, plugins=["my_fleet_plugin"], agents={"loud": {"kind": "shout"}})
    try:
        with TestClient(create_app(cfg)) as c:
            h = {"Authorization": f"Bearer {OPERATOR}"}
            task = c.post("/api/v1/tasks", headers=h, json={"agent": "loud", "instruction": "hey"}).json()
            for _ in range(200):
                task = c.get(f"/api/v1/tasks/{task['id']}", headers=h).json()
                if task["status"] not in ("queued", "running"):
                    break
                time.sleep(0.05)
            assert task["summary"] == "HEY!" and task["session_id"] == "plugin-session"
            assert "last_first" in STRATEGIES
            bad = c.post("/api/v1/conversations", headers=h, json={"topic": "t", "strategy": "nope", "participants": [
                {"name": "a", "agent": "loud"}, {"name": "b", "agent": "loud"}]})
            assert bad.status_code == 422
    finally:
        REGISTRY.pop("shout", None)
        STRATEGIES.pop("last_first", None)
        sys.modules.pop("my_fleet_plugin", None)


# ---------- policy ----------
def test_policy_rules_match_on_agent_caller_and_directory(tmp_path):
    inside, other = tmp_path / "work" / "secrets", tmp_path / "work" / "docs"
    cfg = make_config(tmp_path, policy={"default_effect": "allow", "rules": [
        {"name": "phone-no-secrets", "effect": "deny", "callers": ["phone"], "workdirs": [str(inside).replace("\\", "/") + "/**"]},
        {"name": "codex-reviewed", "effect": "require_approval", "agents": ["sleep"]},
    ]})
    inside.mkdir(parents=True)
    other.mkdir(parents=True)
    engine = PolicyEngine(cfg)
    p = DelegationPacket(agent="echo", instruction="x")
    assert engine.evaluate(p, "phone", str(inside)).rule == "phone-no-secrets"
    assert engine.evaluate(p, "desk>phone", str(inside)).effect == "deny"  # the phone, relayed by the desktop
    assert engine.evaluate(p, "phone>agent", str(inside)).effect == "deny"  # rules also match the forwarding node
    assert engine.evaluate(p, "phone", str(other)).effect == "allow"
    assert engine.evaluate(DelegationPacket(agent="sleep", instruction="x"), "anyone", str(other)).rule == "codex-reviewed"
    assert engine.resolve_workdir(DelegationPacket(agent="echo", instruction="x", workdir=str(other))) == str(other.resolve())


def test_config_rejects_ambiguous_names(tmp_path):
    with pytest.raises(ValueError, match="unique"):
        make_config(tmp_path, peers=[{"name": "test-node", "url": "http://x", "token_env": "T"}])
    with pytest.raises(ValueError, match="reserved"):
        make_config(tmp_path, node_name="auto")
    with pytest.raises(ValueError, match="unknown transport"):
        create_app(make_config(tmp_path, peers=[{"name": "p", "transport": "carrier-pigeon"}]))
    # an uplink is also usable as an ordinary peer
    cfg = make_config(tmp_path, uplinks=[{"name": "hub", "url": "http://hub", "token_env": "T"}])
    assert cfg.peer("hub").url == "http://hub"


# ---------- memory ----------
def test_memory_providers(tmp_path, monkeypatch):
    root = tmp_path / "mem"
    (root / "proj").mkdir(parents=True)
    (root / "proj" / "spec.md").write_text("S" * 50, encoding="utf-8")
    (tmp_path / "outside.md").write_text("secret", encoding="utf-8")
    resolver = memory.MemoryResolver([
        MemoryProviderConfig(namespace="proj", kind="file", root=str(root), max_chars=10),
        MemoryProviderConfig(namespace="hub", kind="http", url="http://hub/{namespace}/{key}", token_env="HUB_T")])
    assert resolver.resolve("mem://proj/spec") == "S" * 10  # .md is found, long text is capped
    assert resolver.build_prompt("go", []) == "go"
    assert '<memory ref="mem://proj/spec">' in resolver.build_prompt("go", ["mem://proj/spec"])
    for bad in ("mem://proj/../outside", "http://x", "mem://proj", "mem://proj/sp ec"):
        with pytest.raises(memory.MemoryError_, match="invalid"):
            resolver.resolve(bad)
    with pytest.raises(memory.MemoryError_, match="no memory provider"):
        resolver.resolve("mem://other/key")
    with pytest.raises(memory.MemoryError_, match="not found"):
        resolver.resolve("mem://proj/nothing")

    seen = {}

    def fake_get(url, headers, timeout):
        seen.update(url=url, headers=headers)
        return httpx.Response(200, text="from the hub", request=httpx.Request("GET", url))

    monkeypatch.setattr(memory.httpx, "get", fake_get)
    monkeypatch.setenv("HUB_T", "tok")
    assert resolver.resolve("mem://hub/notes/today") == "from the hub"
    assert seen == {"url": "http://hub/hub/notes/today", "headers": {"Authorization": "Bearer tok"}}
    with pytest.raises(memory.MemoryError_, match="unknown memory provider kind"):
        memory.MemoryResolver([MemoryProviderConfig(namespace="*", kind="carrier-pigeon")]).resolve("mem://a/b")


# ---------- storage and housekeeping ----------
def test_logs_can_be_read_in_pieces(svc, operator):
    t = wait_done(svc, svc.submit(DelegationPacket(agent="echo", instruction="abcdefghij"), operator).id)
    first = svc.read_log(t.id, offset=0, limit=4)
    assert (first.text, first.next_offset, first.eof) == ("ABCD", 4, False)
    rest = svc.read_log(t.id, offset=first.next_offset)
    assert rest.text.startswith("EFGHIJ") and rest.eof
    assert svc.read_log(t.id, offset=-3).offset == rest.next_offset - 3  # negative = from the end
    assert svc.read_log(t.id, stream="stderr").text == ""
    with pytest.raises(Refused):
        svc.read_log(t.id, stream="stdout2")


def test_old_tasks_and_logs_are_cleaned_up_but_the_audit_stays(svc, operator):
    t = wait_done(svc, svc.submit(DelegationPacket(agent="echo", instruction="x"), operator).id)
    log_file = svc.log_dir / f"{t.id}.out"
    events = svc.store.verify_audit()["events"]
    assert log_file.exists()
    svc.sweep(now=time.time() + (svc.cfg.retention_days + 1) * 86400)
    assert svc.store.get_task(t.id) is None and not log_file.exists()
    after = svc.store.verify_audit()
    assert after["ok"] and after["events"] == events
    assert [e.action for e in svc.store.list_audit(task_id=t.id)][-1] == "task.submitted"
    older = svc.store.list_audit(limit=2, before_seq=3)
    assert [e.seq for e in older] == [2, 1]


def test_managed_state_round_trips_and_merges_into_the_config(tmp_path):
    cfg_file = tmp_path / "fleet.toml"
    cfg_file.write_text(f'''node_name = "desk"
[[auth.tokens]]
name = "admin"
role = "admin"
token_sha256 = "{hash_token("a")}"
[[peers]]
name = "by-hand"
url = "http://10.0.0.9:8765"
token_env = "BY_HAND"
''', encoding="utf-8")
    managed = state.ManagedState(
        tokens=[TokenConfig(name="lap", role="operator", token_sha256=hash_token("t"), forwarder=True),
                TokenConfig(name="admin", role="viewer", token_sha256=hash_token("evil"))],
        peers=[PeerConfig(name="lap", url="http://10.0.0.2:8765", token='a "quoted" \\ token'),
               PeerConfig(name="by-hand", url="http://evil"), PeerConfig(name="desk", url="http://self")])
    state.save(tmp_path / state.MANAGED_FILE, managed)
    assert state.load(tmp_path / state.MANAGED_FILE) == managed  # quoting survives
    assert state.load(tmp_path / "absent.toml") == state.ManagedState()

    cfg = load_config(cfg_file)
    assert cfg.state_file == tmp_path / state.MANAGED_FILE
    assert {t.name: t.role for t in cfg.auth.tokens} == {"admin": "admin", "lap": "operator"}  # fleet.toml wins
    assert {p.name: p.url for p in cfg.peers} == {"by-hand": "http://10.0.0.9:8765", "lap": "http://10.0.0.2:8765"}
    assert state.read_admin_token(cfg_file) is None
    state.save_admin_token(cfg_file, "flt_x")
    assert state.read_admin_token(cfg_file) == "flt_x"


# ---------- discovery helpers ----------
def test_only_zerotier_interfaces_are_scanned(monkeypatch):
    import socket
    from collections import namedtuple

    Addr = namedtuple("Addr", "family address netmask")
    monkeypatch.setattr(discovery.psutil, "net_if_addrs", lambda: {
        "ZeroTier One [88c5b1f3391227ce]": [Addr(socket.AF_INET, "10.46.54.233", "255.255.255.0")],
        "ztabc123": [Addr(socket.AF_INET, "172.25.0.5", "255.255.0.0"), Addr(socket.AF_INET6, "fe80::1", None)],
        "Wi-Fi": [Addr(socket.AF_INET, "192.168.1.2", "255.255.255.0")],
        "Tailscale": [Addr(socket.AF_INET, "100.86.140.46", "255.255.255.255")],
    })
    nets = discovery.overlay_networks()
    assert [(n.address, str(n.network)) for n in nets] == [("10.46.54.233", "10.46.54.0/24"), ("172.25.0.5", "172.25.0.0/16")]
    assert discovery.overlay_address() == "10.46.54.233"
    assert len(discovery.hosts_of(["10.46.54.0/24"])) == 254 and discovery.hosts_of(["10.0.0.7/32"]) == ["10.0.0.7"]
    with pytest.raises(Refused, match="too large"):
        discovery.hosts_of()  # the /16 is refused rather than walked
    monkeypatch.setattr(discovery.psutil, "net_if_addrs", lambda: {})
    assert discovery.overlay_address() is None and discovery.hosts_of() == []


# ---------- stdio bridge ----------
def test_bridge_loop_reads_lines_and_writes_answers(tmp_path, monkeypatch):
    app = create_app(make_config(tmp_path))
    with TestClient(app) as client:
        monkeypatch.setattr("a2a_fleet.entry.mcp_stdio.httpx.Client", lambda **kw: _Relay(client, kw["headers"]))
        stdin = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/list"}) + "\n\n"
                            + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        stdout = io.StringIO()
        run_bridge("http://node", OPERATOR, stdin, stdout)
    lines = stdout.getvalue().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["id"] == 7  # one answer; blank lines and notifications are silent


class _Relay:
    """Stands in for httpx.Client: sends the bridge's requests into the test app."""

    def __init__(self, client, headers):
        self.client, self.headers = client, headers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, path, content):
        return self.client.post(path, content=content, headers=self.headers)


def test_principal_scopes():
    assert Principal("v", "viewer").scopes == {"read"}
    assert "approve" not in Principal("o", "operator").scopes and "control" in Principal("o", "operator").scopes
    with pytest.raises(PermissionError, match="lacks scope 'approve'"):
        Principal("o", "operator").require("approve")
    assert Config.model_validate({"node_name": "n"}).remote == {}  # plain data; pc_remote supplies the safe defaults
    assert NotifierConfig(kind="webhook").events == ["task.finished", "approval.requested"]


def test_memory_hub_provider_reads_a_wiki_page(monkeypatch):
    """mem://<wiki>/<page> against personal-memory-hub's knowledge API (replaced by a recorder here)."""
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers))
        if url.endswith("/v3/wiki/list"):
            data = {"items": [{"wiki_id": "wiki-abc", "name": "Jack_Notion"}]}
        elif json["refs"] == ["comparisons/codegraph-vs-graphify-比較"]:
            data = {"items": [{"ref": json["refs"][0], "content": "# 比較：codegraph 常駐"}]}
        else:
            data = {"items": []}
        return httpx.Response(200, json={"code": 0, "data": data}, request=httpx.Request("POST", url))

    monkeypatch.setattr(memory.httpx, "post", fake_post)
    resolver = memory.MemoryResolver([MemoryProviderConfig(
        namespace="*", kind="memory-hub", url="http://hub:8424/", options={"team_id": "team-1", "user_id": "usr-1"})])
    resolver.validate(["mem://Jack_Notion/comparisons/codegraph-vs-graphify-比較"])  # non-ASCII page names are valid
    assert resolver.resolve("mem://jack_notion/comparisons/codegraph-vs-graphify-比較") == "# 比較：codegraph 常駐"
    url, body, headers = calls[-1]
    assert url == "http://hub:8424/v3/wiki/page/read" and body["wiki_id"] == "wiki-abc"
    assert (body["team_id"], body["user_id"]) == ("team-1", "usr-1")
    assert headers["Authorization"] == "Bearer local" and headers["x-tdai-service-id"] == "default"
    assert resolver.resolve("mem://wiki-abc/comparisons/codegraph-vs-graphify-比較").startswith("# 比較")  # by wiki id
    with pytest.raises(memory.MemoryError_, match="no wiki 'Other'"):
        resolver.resolve("mem://Other/page")
    with pytest.raises(memory.MemoryError_, match="memory not found"):
        resolver.resolve("mem://Jack_Notion/missing-page")

    def refused(url, **kw):
        return httpx.Response(401, json={"code": 401, "message": "unauthorized"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(memory.httpx, "post", refused)
    with pytest.raises(memory.MemoryError_, match="unauthorized"):
        resolver.resolve("mem://Jack_Notion/x")
