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
