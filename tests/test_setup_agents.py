"""Running the install script again (it runs `fleet setup`) catches a node up with its computer.

Each case here is something the two-machine field test (2026-11-18) had to fix by hand:
Antigravity installed but not offered, `agy` off PATH, port 8765 taken by Docker, a node
bound to 127.0.0.1 before ZeroTier was joined, and `agents: -` with no reason given.
"""
import sys

import pytest

from a2a_fleet import agents
from a2a_fleet.cli import setup
from a2a_fleet.cli.main import main
from a2a_fleet.config import load_config
from a2a_fleet.net import discovery

REAL_INSTALLED_AGENTS = setup.installed_agents  # conftest fakes it; these tests fake PATH instead
REAL_PORT_IN_USE = setup.port_in_use
REAL_HINT = setup.antigravity_hint


@pytest.fixture(autouse=True)
def real_detection(monkeypatch):
    monkeypatch.setattr(setup, "installed_agents", REAL_INSTALLED_AGENTS)
    monkeypatch.setattr(discovery, "overlay_address", lambda: "10.9.8.7")


def which_only(*present):
    return lambda name: f"/bin/{name}" if name in present else None


def test_setup_switches_antigravity_on_when_agy_is_installed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup.shutil, "which", which_only("agy"))
    cfg = tmp_path / "fleet.toml"
    main(["--config", str(cfg), "setup", "--workdir", str(tmp_path / "w")])
    assert "agents here antigravity" in capsys.readouterr().out
    assert load_config(cfg).agents["antigravity"].kind == "antigravity"
    # without agy it stays commented out, as before
    monkeypatch.setattr(setup.shutil, "which", which_only())
    main(["--config", str(tmp_path / "b.toml"), "setup", "--workdir", str(tmp_path / "w")])
    assert "antigravity" not in load_config(tmp_path / "b.toml").agents


def test_setup_again_offers_agents_installed_since(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup.shutil, "which", which_only())
    cfg = tmp_path / "fleet.toml"
    main(["--config", str(cfg), "setup", "--workdir", str(tmp_path / "w")])
    capsys.readouterr()
    monkeypatch.setattr(setup.shutil, "which", which_only("agy", "claude"))  # claude is configured already
    main(["--config", str(cfg), "setup"])
    out = capsys.readouterr().out
    assert "offer the antigravity agent" in out and "offer the claude" not in out and "Restart the node" in out
    loaded = load_config(cfg)
    assert loaded.agents["antigravity"].kind == "antigravity" and loaded.agents["claude"].kind == "claude"
    assert list(tmp_path.glob("fleet.toml.bak-*"))  # the old file is kept


def test_setup_again_appends_a_block_when_the_template_line_is_gone(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup.shutil, "which", which_only())
    cfg = tmp_path / "fleet.toml"
    main(["--config", str(cfg), "setup", "--workdir", str(tmp_path / "w")])
    text = cfg.read_text(encoding="utf-8").replace('# [agents.antigravity]\n# kind = "antigravity"\n', "")
    cfg.write_text(text, encoding="utf-8")
    monkeypatch.setattr(setup.shutil, "which", which_only("agy"))
    main(["--config", str(cfg), "setup"])
    assert load_config(cfg).agents["antigravity"].kind == "antigravity"


def test_new_setup_skips_a_taken_port(tmp_path, monkeypatch, capsys):
    """8765 was held by Docker Desktop on the field-test machine."""
    monkeypatch.setattr(setup, "port_in_use", lambda host, port: port == 8765)
    cfg = tmp_path / "fleet.toml"
    main(["--config", str(cfg), "setup", "--workdir", str(tmp_path / "w")])
    assert "8765 is taken" in capsys.readouterr().out
    assert (load_config(cfg).port, load_config(cfg).public_url) == (8766, "http://10.9.8.7:8766")
    monkeypatch.setattr(setup, "port_in_use", lambda host, port: True)
    with pytest.raises(SystemExit, match="pass --port"):
        main(["--config", str(tmp_path / "c.toml"), "setup", "--workdir", str(tmp_path / "w")])
    main(["--config", str(tmp_path / "d.toml"), "setup", "--workdir", str(tmp_path / "w"), "--port", "9100"])
    assert load_config(tmp_path / "d.toml").port == 9100  # an explicit port is taken as given


def test_port_in_use_sees_a_listener():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert REAL_PORT_IN_USE("127.0.0.1", s.getsockname()[1]) is True
        free = s.getsockname()[1]
    assert REAL_PORT_IN_USE("127.0.0.1", free) is False


def test_discovery_probes_every_port_setup_may_pick(monkeypatch):
    seen = []

    async def probe(client, host, port):
        seen.append(port)

    monkeypatch.setattr(discovery, "probe", probe)
    import asyncio

    asyncio.run(discovery.scan(["127.0.0.1/32"]))
    assert tuple(sorted(seen)) == discovery.SCAN_PORTS


def test_antigravity_app_without_agy_gets_a_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "antigravity_hint", REAL_HINT)
    monkeypatch.setattr(setup, "resolve_command", lambda command: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert setup.antigravity_hint() is None  # neither the app nor agy: nothing to say
    (tmp_path / "Programs" / "Antigravity").mkdir(parents=True)
    assert "command-line tool `agy`" in setup.antigravity_hint()
    monkeypatch.setattr(setup, "resolve_command", lambda command: ["agy"])
    assert setup.antigravity_hint() is None


def test_agy_is_found_in_its_install_folder_when_not_on_path(tmp_path, monkeypatch):
    """A node started from a terminal opened before Antigravity was installed (seen on a second machine)."""
    monkeypatch.setattr(agents.shutil, "which", which_only())
    exe = tmp_path / "agy" / "bin" / "agy.exe"
    monkeypatch.setattr(agents, "known_locations", lambda command: [exe] if command == "agy" else [])
    assert agents.resolve_command("agy") is None
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert agents.resolve_command("agy") == [str(exe)]


def test_known_locations_name_each_installers_folder(monkeypatch):
    monkeypatch.undo()  # the real function
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", "C:/Users/u/AppData/Local")
    assert [p.as_posix() for p in agents.known_locations("agy")] == ["C:/Users/u/AppData/Local/agy/bin/agy.exe"]
    assert [p.as_posix() for p in agents.known_locations("codex")] == [
        "C:/Users/u/AppData/Local/Programs/OpenAI/Codex/bin/codex.exe"]
    assert agents.known_locations("claude")[0].name == "claude.exe"
    assert agents.known_locations("hermes") == []


def test_nodes_names_agents_that_cannot_run_and_when_each_node_started(monkeypatch, capsys):
    from a2a_fleet.cli import main as cli_main

    listing = [{"name": "te5guki", "online": True, "running": 0, "queued": 0, "started_at": 1795000000.0,
                "agents": [{"name": "claude", "available": False}, {"name": "antigravity", "available": True}]},
               {"name": "old", "online": True, "agents": []}]  # an older node reports no started_at
    monkeypatch.setattr(cli_main, "_call", lambda client, method, path, **kw: listing)
    monkeypatch.setattr(cli_main, "_client", lambda a: None)
    main(["nodes"])
    out = capsys.readouterr().out.splitlines()
    assert "agents: claude (not installed), antigravity  up since " in out[0]
    assert out[1].endswith("agents: -")
