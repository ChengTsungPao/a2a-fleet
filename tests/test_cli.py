"""The `fleet` command, driven the way a person would, against real nodes on localhost."""
import json
import threading
import time

import pytest
from conftest import ADMIN, OPERATOR, Node, free_port

from a2a_fleet import state
from a2a_fleet.cli.main import main
from a2a_fleet.config import load_config
from a2a_fleet.net import discovery


@pytest.fixture
def node(tmp_path):
    n = Node(tmp_path / "n", "desk")
    yield n
    n.stop()


@pytest.fixture
def as_admin(node, monkeypatch):
    monkeypatch.setenv("FLEET_URL", node.url)
    monkeypatch.setenv("FLEET_TOKEN", ADMIN)
    monkeypatch.delenv("FLEET_CONFIG", raising=False)


def run(capsys, *argv, code=0):
    """Run the CLI; return (stdout, stderr). `code` is the expected exit status."""
    try:
        main(list(argv))
        status = 0
    except SystemExit as e:
        status = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if isinstance(e.code, str):
            print(e.code, file=__import__("sys").stderr)
    out = capsys.readouterr()
    assert status == code, (status, out.out, out.err)
    return out.out, out.err


def test_run_wait_status_ls_log(node, as_admin, capsys):
    out, err = run(capsys, "run", "hello cli", "--agent", "echo", "--wait")
    assert out.strip() == "HELLO CLI" and "status=succeeded" in err
    task_id = err.split()[0]
    assert json.loads(run(capsys, "status", task_id)[0])["summary"] == "HELLO CLI"
    assert task_id in run(capsys, "ls")[0]
    assert "HELLO CLI" in run(capsys, "log", task_id)[0]
    assert "desk" in run(capsys, "nodes")[0]


def test_run_without_wait_prints_only_the_id(node, as_admin, capsys):
    out, _ = run(capsys, "run", "x", "--agent", "echo", "--key", "k1")
    assert out.strip().startswith("t_")
    assert run(capsys, "run", "x", "--agent", "echo", "--key", "k1")[0] == out  # idempotent


def test_cancel_approve_reject(node, as_admin, capsys, monkeypatch):
    task_id = run(capsys, "run", "x", "--agent", "sleep")[0].strip()
    assert run(capsys, "cancel", task_id)[0].split()[0] == task_id
    for _ in range(200):
        if node.api("GET", f"/tasks/{task_id}").json()["status"] == "cancelled":
            break
        time.sleep(0.05)
    assert node.api("GET", f"/tasks/{task_id}").json()["status"] == "cancelled"

    # an operator's risky requests wait for an admin
    monkeypatch.setenv("FLEET_TOKEN", OPERATOR)
    first = run(capsys, "run", "deploy it", "--agent", "echo")[0].strip()
    second = run(capsys, "run", "deploy again", "--agent", "echo")[0].strip()
    assert "403" in run(capsys, "approve", first, code=1)[1]  # operators cannot approve
    monkeypatch.setenv("FLEET_TOKEN", ADMIN)
    assert run(capsys, "approve", first)[0].split() == [first, "queued"]
    assert run(capsys, "reject", second, "--reason", "no")[0].split() == [second, "rejected"]
    assert "no" in node.api("GET", f"/tasks/{second}").json()["error"]


def test_failed_task_exits_nonzero_and_errors_are_readable(node, as_admin, capsys):
    _, err = run(capsys, "status", "t_missing", code=1)
    assert "404" in err and "no task" in err
    _, err = run(capsys, "run", "x", "--agent", "nope", code=1)
    assert "unknown agent" in err


def test_ask_and_continue(node, as_admin, capsys):
    out, err = run(capsys, "ask", "ping", "--agent", "echo")
    assert "PING" in out
    thread = err.split("thread=")[1].split()[0]
    out, _ = run(capsys, "ask", "again", "--thread", thread)
    assert "AGAIN" in out


def test_no_token_and_no_node(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("FLEET_TOKEN", raising=False)
    monkeypatch.delenv("FLEET_URL", raising=False)
    monkeypatch.setenv("FLEET_CONFIG", str(tmp_path / "absent.toml"))
    assert "fleet setup" in run(capsys, "nodes", code=1)[1]
    monkeypatch.setenv("FLEET_TOKEN", "x")
    monkeypatch.setenv("FLEET_URL", f"http://127.0.0.1:{free_port()}")
    assert "fleet serve" in run(capsys, "nodes", code=1)[1]


def test_init_token_and_serve_guards(tmp_path, capsys):
    cfg = str(tmp_path / "fleet.toml")
    out, _ = run(capsys, "--config", cfg, "init", "--node-name", "box", "--workdir", str(tmp_path))
    assert "Admin token" in out and load_config(cfg).node_name == "box"
    assert "already exists" in run(capsys, "--config", cfg, "init", code=1)[1]
    out, _ = run(capsys, "--config", cfg, "token", "new", "--name", "peer", "--role", "operator", "--forwarder")
    assert "flt_" in out and [t.forwarder for t in load_config(cfg).auth.tokens if t.name == "peer"] == [True]
    assert "already exists" in run(capsys, "--config", cfg, "token", "new", "--name", "peer", code=1)[1]
    # never listen on every interface by accident
    assert "Refusing to bind" in run(capsys, "--config", cfg, "serve", "--host", "0.0.0.0", code=1)[1]
    assert json.loads(run(capsys, "--config", cfg, "audit-verify")[0])["ok"] is True


def test_setup_picks_the_overlay_address_and_saves_the_admin_token(tmp_path, capsys, monkeypatch):
    cfg = tmp_path / "home" / "fleet.toml"
    monkeypatch.setattr(discovery, "overlay_address", lambda: "10.9.8.7")
    out, _ = run(capsys, "--config", str(cfg), "setup", "--node-name", "newbox", "--workdir", str(tmp_path / "w"), "--port", "9001")
    loaded = load_config(cfg)
    assert (loaded.node_name, loaded.bind_host, loaded.port, loaded.public_url) == ("newbox", "10.9.8.7", 9001, "http://10.9.8.7:9001")
    token = state.read_admin_token(cfg)
    assert token and token in out and (tmp_path / "w").is_dir()
    assert "Already set up" in run(capsys, "--config", str(cfg), "setup")[0]  # running it again changes nothing
    assert state.read_admin_token(cfg) == token
    # without ZeroTier it says so and stays local
    monkeypatch.setattr(discovery, "overlay_address", lambda: None)
    out, _ = run(capsys, "--config", str(tmp_path / "other" / "fleet.toml"), "setup", "--workdir", str(tmp_path / "w2"))
    assert "No ZeroTier interface" in out and load_config(tmp_path / "other" / "fleet.toml").bind_host == "127.0.0.1"
    # ZeroTier joined later: running setup again (the install script does) switches the node over,
    # keeping the old file beside it
    other = tmp_path / "other" / "fleet.toml"
    before = other.read_bytes()
    monkeypatch.setattr(discovery, "overlay_address", lambda: "10.9.8.6")
    out, _ = run(capsys, "--config", str(other), "setup")
    assert "ZeroTier address 10.9.8.6" in out and "Restart the node" in out
    loaded = load_config(other)
    assert (loaded.bind_host, loaded.public_url) == ("10.9.8.6", "http://10.9.8.6:8765")
    assert [b.read_bytes() for b in other.parent.glob("fleet.toml.bak-*")] == [before]
    assert "Updated" not in run(capsys, "--config", str(other), "setup")[0]  # nothing more to do


def test_local_commands_need_no_environment_after_setup(node, capsys, monkeypatch):
    """`fleet setup` leaves the admin token beside the config, so the local CLI just works."""
    monkeypatch.delenv("FLEET_TOKEN", raising=False)
    monkeypatch.delenv("FLEET_URL", raising=False)
    state.save_admin_token(node.config, ADMIN)
    assert "desk" in run(capsys, "--config", str(node.config), "nodes")[0]


def test_discover_and_pair_by_code(tmp_path, capsys, monkeypatch):
    a, b = Node(tmp_path / "a", "desk"), Node(tmp_path / "b", "lap")
    try:
        monkeypatch.delenv("FLEET_URL", raising=False)
        monkeypatch.delenv("FLEET_TOKEN", raising=False)
        for n in (a, b):
            state.save_admin_token(n.config, ADMIN)
        scan = ["--subnet", "127.0.0.1/32", "--port", str(a.port), "--port", str(b.port)]
        out, _ = run(capsys, "discover", *scan)
        assert "desk" in out and "lap" in out and "PAIRING OPEN" not in out

        # machine A shows a code and waits; machine B finds it and joins
        shown = {}
        t = threading.Thread(target=lambda: shown.update(out=_capture_pair(a)), daemon=True)
        t.start()
        for _ in range(100):
            if a.api("GET", "/pair/status").json()["open"]:
                break
            time.sleep(0.05)
        code = a.app.pairing._window.code
        assert "PAIRING OPEN" in run(capsys, "discover", *scan)[0]
        out, _ = run(capsys, "--config", str(b.config), "pair", code, *scan)
        assert "Found 'desk'" in out and "Paired with 'desk'" in out
        t.join(timeout=10)
        assert not t.is_alive()
        assert "lap" in run(capsys, "--config", str(a.config), "nodes")[0]
        # nothing is showing a code any more
        assert "no machine with pairing open" in run(capsys, "--config", str(b.config), "pair", "000000", *scan, code=1)[1]
        out, _ = run(capsys, "--config", str(a.config), "unpair", "lap")
        assert "Removed 'lap'" in out and len(a.api("GET", "/nodes").json()) == 1
    finally:
        a.stop()
        b.stop()


def _capture_pair(node):
    """`fleet pair` with no code blocks until someone joins; run it against the node directly."""
    import argparse

    from a2a_fleet.cli import setup as cli_setup

    cli_setup.cmd_pair(argparse.Namespace(config=str(node.config), url=None, code=None, role="operator",
                                          host=None, subnet=None, port=None))


def test_pair_with_an_explicit_host(tmp_path, capsys, monkeypatch):
    a, b = Node(tmp_path / "a", "desk"), Node(tmp_path / "b", "lap")
    try:
        monkeypatch.setenv("FLEET_URL", b.url)
        monkeypatch.setenv("FLEET_TOKEN", ADMIN)
        code = a.api("POST", "/pair/open").json()["code"]
        assert "Paired with 'desk'" in run(capsys, "pair", code, "--host", f"127.0.0.1:{a.port}")[0]
        _, err = run(capsys, "pair", "123456", "--host", f"127.0.0.1:{a.port}", code=1)
        assert "pairing is not open" in err
    finally:
        a.stop()
        b.stop()


def test_connect_prints_what_it_would_run(node, as_admin, capsys):
    out, err = run(capsys, "connect", "claude", "--print")
    assert out.startswith("claude mcp add --transport http") and f"{node.url}/mcp" in out
    assert "Bearer <TOKEN>" in out and "flt_" not in out and "real run" in err
    assert "token.issued" not in node.api("GET", "/audit").text  # --print issues no token
    out, _ = run(capsys, "connect", "codex", "--print")
    assert out.startswith("codex mcp add fleet") and "mcp-stdio" in out and "FLEET_TOKEN=<TOKEN>" in out
    out, _ = run(capsys, "connect", "antigravity", "--print")
    assert out.startswith("agy mcp add --header")
    out, _ = run(capsys, "connect", "some-editor")
    entry = json.loads(out[out.index("{"):])["mcpServers"]["fleet"]
    assert entry["args"][-1] == "mcp-stdio" and entry["env"]["FLEET_TOKEN"].startswith("flt_")
    # the token it issued really works, and is named after the harness
    assert node.api("GET", "/me", token=entry["env"]["FLEET_TOKEN"]).json()["name"] == "some-editor"


def test_autostart_print_changes_nothing(tmp_path, capsys):
    out, _ = run(capsys, "--config", str(tmp_path / "fleet.toml"), "autostart", "--print")
    assert "serve" in out and "fleet" in out
