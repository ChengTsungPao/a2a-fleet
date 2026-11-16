"""Getting started with one command, and paths that work for the standalone executable."""
import sys
from pathlib import Path

from a2a_fleet import state
from a2a_fleet.cli import main as cli_main
from a2a_fleet.cli import setup as cli_setup
from a2a_fleet.config import load_config
from a2a_fleet.net import discovery

ROOT = Path(__file__).parent.parent


def test_up_sets_up_on_first_run_then_serves(tmp_path, monkeypatch, capsys):
    served = []
    monkeypatch.setattr(cli_main, "cmd_serve", lambda a: served.append(a))
    monkeypatch.setattr(discovery, "overlay_address", lambda: "10.9.8.7")
    cfg = tmp_path / "home" / "fleet.toml"
    argv = ["--config", str(cfg), "up", "--node-name", "fresh", "--workdir", str(tmp_path / "w"), "--port", "9100"]

    cli_main.main(argv)  # first run: creates everything
    out = capsys.readouterr().out
    token = state.read_admin_token(cfg)
    assert load_config(cfg).node_name == "fresh" and token in out
    assert "http://10.9.8.7:9100/" in out and "fleet pair" in out
    assert len(served) == 1 and served[0].config == str(cfg) and served[0].allow_any_interface is False

    cli_main.main(argv)  # second run: only serves; the token is not shown or changed again
    out = capsys.readouterr().out
    assert token not in out and state.read_admin_token(cfg) == token and len(served) == 2


def test_the_standalone_executable_names_itself(monkeypatch):
    """Harness registration and autostart must point at the downloaded file, wherever it was put."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Users\me\AppData\Local\a2a-fleet\fleet.exe")
    assert cli_setup._fleet_command() == sys.executable
    assert cli_setup.stdio_config("http://10.1.1.2:8765", "flt_x")["mcpServers"]["fleet"]["command"] == sys.executable
    assert sys.executable in " ".join(cli_setup.autostart_plan(Path("fleet.toml"))[0][0] + [str(cli_setup.autostart_plan(Path("fleet.toml"))[2])])


def test_packaging_files_agree_on_asset_names():
    """The installers download exactly what the release workflow uploads."""
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assets = ["fleet-windows-x86_64.exe", "fleet-linux-x86_64", "fleet-macos-arm64"]
    for asset in assets:
        assert f"asset: {asset}" in workflow, asset
    assert assets[0] in (ROOT / "install/get.ps1").read_text(encoding="utf-8")
    get_sh = (ROOT / "install/get.sh").read_text(encoding="utf-8")
    assert assets[1] in get_sh and assets[2] in get_sh
    build = (ROOT / "packaging/build.py").read_text(encoding="utf-8")
    assert '"--collect-data", "a2a_fleet"' in build and '"--collect-data", "pc_remote"' in build  # the web pages ship inside


def _entry():
    import importlib.util

    spec = importlib.util.spec_from_file_location("fleet_entry", ROOT / "packaging/fleet_entry.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_entry(monkeypatch, argv):
    """Run the standalone entry point with `argv`; return which program got which arguments."""
    import pc_remote.standalone

    calls = []
    monkeypatch.setattr(pc_remote.standalone, "main", lambda args=None: calls.append(("pc-remote", args)))
    monkeypatch.setattr(cli_main, "main", lambda args=None: calls.append(("fleet", list(sys.argv[1:]))))
    monkeypatch.setattr(sys, "argv", argv)
    _entry().main()
    return calls


def test_standalone_entry_routes_fleet_pc_remote(monkeypatch):
    assert _run_entry(monkeypatch, ["fleet", "pc-remote", "serve", "--help"]) == [("pc-remote", ["serve", "--help"])]
    assert _run_entry(monkeypatch, [r"C:\x\fleet.exe", "pc-remote", "serve"]) == [("pc-remote", ["serve"])]


def test_standalone_entry_named_pc_remote_is_pc_remote(monkeypatch):
    assert _run_entry(monkeypatch, ["/opt/bin/pc-remote", "serve", "--help"]) == [("pc-remote", ["serve", "--help"])]
    assert _run_entry(monkeypatch, [r"C:\x\pc-remote.exe", "--help"]) == [("pc-remote", ["--help"])]


def test_standalone_entry_runs_fleet_otherwise(monkeypatch):
    assert _run_entry(monkeypatch, ["fleet", "--help"]) == [("fleet", ["--help"])]
    assert _run_entry(monkeypatch, ["fleet"]) == [("fleet", [])]


def test_deploy_examples_are_complete_configs():
    """hub.example.toml is copied in as the whole fleet.toml, so it must load on its own."""
    import tomllib

    from a2a_fleet.config import Config

    hub = Config.model_validate(tomllib.loads((ROOT / "deploy/hub.example.toml").read_text(encoding="utf-8")))
    assert hub.node_name == "hub" and hub.node_kind == "cloud" and hub.allowed_workdirs == []
