"""The Windows background icon and updating the downloaded program."""
import hashlib
import sys
import time
from pathlib import Path

import httpx
import pytest

from a2a_fleet import __version__
from a2a_fleet.cli import tray
from a2a_fleet.cli.main import main
from a2a_fleet.host import updates

FILE = b"the new program"
ROOT = Path(__file__).parent.parent


def github(version="99.0.0", sums=None, status=200):
    names = [updates.INSTALLER, updates.SUMS]

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(status, json={"tag_name": f"v{version}", "assets": [
                {"name": n, "browser_download_url": f"https://files.test/{n}"} for n in names]})
        if request.url.path == f"/{updates.SUMS}":
            return httpx.Response(200, text=sums or f"{hashlib.sha256(FILE).hexdigest()}  {updates.INSTALLER}\n")
        return httpx.Response(200, content=FILE)

    return httpx.Client(transport=httpx.MockTransport(answer))


@pytest.mark.parametrize("version, newer", [("0.3.1", True), ("0.10.0", True), ("1.0.0", True),
                                            ("0.3.0", False), ("0.2.9", False), ("0.4.0-rc1", False), ("nightly", False)])
def test_only_a_higher_plain_version_is_an_update(version, newer):
    assert updates.is_newer(version, "0.3.0") is newer


def test_find_and_download_a_release():
    release = updates.find_update(github())
    assert release.version == "99.0.0"
    assert updates.download(release, updates.INSTALLER, github()).read_bytes() == FILE
    assert updates.find_update(github(version=__version__)) is None


def test_a_file_that_does_not_match_its_checksum_is_refused_and_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.tempfile, "mkdtemp", lambda prefix: str(tmp_path))
    bad = github(sums=f"{'0' * 64}  {updates.INSTALLER}\n")
    with pytest.raises(updates.UpdateError, match="checksum"):
        updates.download(updates.find_update(bad), updates.INSTALLER, bad)
    assert not list(tmp_path.iterdir())


def test_a_file_without_a_checksum_is_refused():
    client = github(sums=f"{'0' * 64}  something-else\n")
    with pytest.raises(updates.UpdateError, match="checksum"):
        updates.download(updates.find_update(client), updates.INSTALLER, client)


def test_github_not_answering_is_one_readable_error():
    with pytest.raises(updates.UpdateError, match="Could not check"):
        updates.find_update(github(status=500))


def test_replacing_the_single_file_program(tmp_path, monkeypatch):
    exe, new = tmp_path / "fleet", tmp_path / "download"
    exe.write_bytes(b"old")
    new.write_bytes(FILE)
    monkeypatch.setattr(updates.sys, "platform", "linux")
    monkeypatch.setattr(updates.sys, "executable", str(exe))
    updates.install(new)
    assert exe.read_bytes() == FILE
    assert {p.name for p in tmp_path.iterdir()} == {"fleet", "download"}


def test_an_update_keeps_the_login_choice(monkeypatch):
    ran = []
    monkeypatch.setattr(updates.sys, "platform", "win32")
    monkeypatch.setattr(updates.subprocess, "Popen", ran.append)
    updates.install(Path("setup.exe"), start_at_login=True)
    updates.install(Path("setup.exe"), start_at_login=False)
    assert [r[-1] for r in ran] == ["/MERGETASKS=autostart", "/MERGETASKS=!autostart"]


def test_a_source_install_is_told_how_to_update(monkeypatch, capsys):
    monkeypatch.setattr(updates, "find_update", lambda: updates.Release("99.0.0", {}))
    main(["upgrade", "--check"])
    assert "99.0.0 is available" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        main(["upgrade"])
    assert "git pull" in str(e.value)


def test_an_update_waits_for_running_tasks(tmp_path, monkeypatch):
    node = tray.Node(tmp_path / "fleet.toml")
    node.path.write_text("")
    monkeypatch.setattr(node, "answers", lambda: True)
    monkeypatch.setattr(node, "busy", lambda: 2)
    with pytest.raises(updates.UpdateError, match="2 task"):
        tray.refuse_while_busy(node)


def test_the_node_is_set_up_started_kept_running_and_stopped(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_HOME", str(tmp_path))
    node = tray.Node(tmp_path / "fleet.toml")
    monkeypatch.setattr(tray, "fleet_argv", lambda: [sys.executable, "-m", "a2a_fleet.cli.main"])
    # as `setup` does it, but always on loopback and away from the ports of a real node
    main(["--config", str(node.path), "init", "--node-name", "tray-test", "--workdir", str(tmp_path)])
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    text = node.path.read_text(encoding="utf-8").replace("port = 8765", f"port = {port}")
    node.path.write_text(f"data_dir = {str(tmp_path / 'data')!r}\n" + text, encoding="utf-8")

    def until_running():
        for _ in range(120):
            node.tick()
            if node.running:
                return node.child.pid
            time.sleep(0.25)
        raise AssertionError(node.log.read_text(errors="replace"))

    try:
        first = until_running()
        other = tray.Node(node.path)
        other.tick()
        assert other.running and other.child is None, "a node that runs already is not started twice"
        tray.kill_tree(first)
        assert until_running() != first
    finally:
        node.stop()
    assert not node.answers()


def test_stopping_for_the_installer_spares_the_uninstaller_and_other_folders(tmp_path, monkeypatch):
    import psutil

    class Program:
        def __init__(self, pid, exe):
            self.pid, self.info, self.killed = pid, {"exe": str(exe), "cmdline": [str(exe)]}, False

        def kill(self):
            self.killed = True

        def wait(self, timeout):
            pass

    running = [Program(-1, tmp_path / "fleet.exe"), Program(-2, tmp_path / "fleet-tray.exe"),
               Program(-3, tmp_path / "unins000.exe"), Program(-4, tmp_path / "other" / "fleet.exe")]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: running)
    assert tray.stop_all(tmp_path) == 2
    assert [p.killed for p in running] == [True, True, False, False]


class Running:
    pid = -1

    def poll(self):
        return None


def waiting_node(tmp_path, monkeypatch, *setup_args):
    """A node set up on a computer without ZeroTier, running under the icon."""
    from a2a_fleet.net import discovery

    monkeypatch.setattr(discovery, "overlay_address", lambda: None)
    cfg = tmp_path / "fleet.toml"
    base = ["--config", str(cfg), "setup", "--no-zerotier"]
    main([*base, "--workdir", str(tmp_path), "--port", "8765", *setup_args])
    node = tray.Node(cfg)
    node.running, node.child = True, Running()
    monkeypatch.setattr(node, "busy", lambda: 0)
    monkeypatch.setattr(node, "setup", lambda: main(base))
    monkeypatch.setattr(node, "stop", lambda: None)
    return node, lambda: monkeypatch.setattr(discovery, "overlay_address", lambda: "10.9.8.7")


def test_the_node_moves_to_zerotier_once_it_has_an_address(tmp_path, monkeypatch):
    node, zerotier_ready = waiting_node(tmp_path, monkeypatch)
    assert node.waits_for_zerotier() and not node.move_to_zerotier()
    zerotier_ready()
    assert node.move_to_zerotier() and not node.running
    assert node.url() == "http://10.9.8.7:8765" and node.config().public_url == node.url()
    node.running = True
    assert not node.move_to_zerotier(), "once is enough"


def test_a_node_kept_to_this_computer_on_purpose_is_never_opened(tmp_path, monkeypatch):
    node, zerotier_ready = waiting_node(tmp_path, monkeypatch, "--bind", "127.0.0.1")
    zerotier_ready()
    assert not node.move_to_zerotier()
    assert node.config().bind_host == "127.0.0.1"


def test_moving_waits_for_tasks_and_leaves_a_node_started_elsewhere(tmp_path, monkeypatch):
    node, zerotier_ready = waiting_node(tmp_path, monkeypatch)
    zerotier_ready()
    monkeypatch.setattr(node, "busy", lambda: 1)
    assert not node.move_to_zerotier()
    monkeypatch.setattr(node, "busy", lambda: 0)
    node.child = None
    assert not node.move_to_zerotier()
    assert node.config().bind_host == "127.0.0.1"


def test_a_program_without_a_console_starts(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(updates, "find_update", lambda: None)
    main(["upgrade", "--check"])


@pytest.mark.skipif(sys.platform != "win32", reason="the icon is for Windows")
def test_the_icon_menu(tmp_path, monkeypatch):
    icon = tray.Tray(tray.Node(tmp_path / "fleet.toml"))
    assert [i.text for i in icon.icon.menu if i.visible and i.text != "- - - -"] == [
        f"a2a-fleet {__version__}: starting...", "Open", "Copy sign-in token", "Quit (stops the node)"]
    monkeypatch.setattr(tray.sys, "frozen", True, raising=False)
    icon = tray.Tray(tray.Node(tmp_path / "fleet.toml"))
    icon.update = updates.Release("99.0.0", {})
    assert "Install version 99.0.0" in [i.text for i in icon.icon.menu]


def test_the_installer_and_the_program_agree():
    script = (ROOT / "packaging/windows.iss").read_text(encoding="utf-8")
    assert f"OutputBaseFilename={Path(updates.INSTALLER).stem}\n" in script
    assert f'ValueName: "{tray.RUN_NAME}"' in script and tray.RUN_KEY in script
    assert updates.INSTALLER in (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert __version__ in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
