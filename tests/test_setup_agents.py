"""`fleet setup` offers every agent CLI it finds, Antigravity (`agy`) included."""
import sys

import pytest

from a2a_fleet import agents
from a2a_fleet.cli import setup
from a2a_fleet.cli.main import main
from a2a_fleet.config import load_config
from a2a_fleet.net import discovery


@pytest.fixture(autouse=True)
def no_install_folders(monkeypatch):  # only the faked PATH counts, not this computer's real installs
    monkeypatch.setattr(agents, "known_locations", lambda command: [])


def which_only(*present):
    return lambda name: f"/bin/{name}" if name in present else None


def test_setup_switches_antigravity_on_when_agy_is_installed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(discovery, "overlay_address", lambda: "10.9.8.7")
    monkeypatch.setattr(setup.shutil, "which", which_only("agy"))
    cfg = tmp_path / "fleet.toml"
    main(["--config", str(cfg), "setup", "--workdir", str(tmp_path / "w")])
    assert "agents here antigravity" in capsys.readouterr().out
    assert load_config(cfg).agents["antigravity"].kind == "antigravity"
    # without agy it stays commented out, as before
    monkeypatch.setattr(setup.shutil, "which", which_only())
    main(["--config", str(tmp_path / "b.toml"), "setup", "--workdir", str(tmp_path / "w")])
    assert "antigravity" not in load_config(tmp_path / "b.toml").agents


def test_setup_again_names_agents_installed_since(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(discovery, "overlay_address", lambda: "10.9.8.7")
    monkeypatch.setattr(setup.shutil, "which", which_only())
    cfg = tmp_path / "fleet.toml"
    main(["--config", str(cfg), "setup", "--workdir", str(tmp_path / "w")])
    before = cfg.read_bytes()
    capsys.readouterr()
    monkeypatch.setattr(setup.shutil, "which", which_only("agy", "claude"))  # claude is configured already
    main(["--config", str(cfg), "setup"])
    out = capsys.readouterr().out
    assert "not offered by this node: antigravity" in out and '[agents.antigravity]' in out and "claude" not in out.split("node:")[1].split(".")[0]
    assert cfg.read_bytes() == before  # told, not rewritten


def test_agy_is_found_in_its_install_folder_when_not_on_path(tmp_path, monkeypatch):
    """A node started from a terminal opened before Antigravity was installed (seen on a second machine)."""
    monkeypatch.setattr(agents.shutil, "which", which_only())
    exe = tmp_path / "agy" / "bin" / "agy.exe"
    monkeypatch.setattr(agents, "known_locations", lambda command: [exe] if command == "agy" else [])
    assert agents.resolve_command("agy") is None
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert agents.resolve_command("agy") == [str(exe)]


def test_known_locations_name_the_windows_installer_folder(monkeypatch):
    monkeypatch.undo()  # the real function
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", "C:/Users/u/AppData/Local")
    assert [p.as_posix() for p in agents.known_locations("agy")] == ["C:/Users/u/AppData/Local/agy/bin/agy.exe"]
    assert agents.known_locations("claude") == []
