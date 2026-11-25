"""`fleet zerotier` and the ZeroTier offer in `fleet setup`. Nothing is installed: every
command is captured instead of run, and the ZeroTier address is faked."""
import io
import sys
from pathlib import Path

import pytest

from a2a_fleet.cli.main import main
from a2a_fleet.config import load_config
from a2a_fleet.host import zerotier
from a2a_fleet.net import discovery

NET = "8056c2e21c000001"


class FakeZeroTier:
    """Records commands; 'installs' ZeroTier on the first install step and 'joins' on join."""

    def __init__(self, monkeypatch, installed=False, joined_address="10.147.17.5", api=False, elevate=True):
        self.ran: list[list[str]] = []
        self.installed, self.joined, self.joined_address = installed, False, joined_address
        self.api, self.elevate = api, elevate  # which ways of joining work here
        monkeypatch.setattr(zerotier, "cli_command", lambda: ["zerotier-cli"] if self.installed else None)
        monkeypatch.setattr(zerotier, "_run", self._run)
        monkeypatch.setattr(zerotier, "join_via_api", self._api)  # never touch a real ZeroTier service
        monkeypatch.setattr(discovery, "overlay_address", lambda: self.joined_address if self.joined else None)
        monkeypatch.setattr(zerotier.time, "sleep", lambda s: None)

    def _api(self, network):
        self.joined = self.joined or self.api
        return self.api

    def _run(self, steps):
        for cmd in steps:
            self.ran.append(cmd)
        if any(is_join(c) for c in steps):
            self.joined = self.joined or self.elevate
            return self.elevate
        self.installed = True
        return True


def is_join(cmd):  # on Windows the join runs inside an elevated PowerShell command line
    return any("join" in part for part in cmd)


def keyboard(monkeypatch, *answers):
    stdin = io.StringIO("".join(a + "\n" for a in answers))
    stdin.isatty = lambda: True
    monkeypatch.setattr(sys, "stdin", stdin)


def run(*argv):
    try:
        main(list(argv))
        return 0
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1


def test_install_steps_per_system(tmp_path):
    win = zerotier.install_steps("Windows", tmp_path, have_brew=False)
    assert zerotier.WIN_MSI in win[0][-1]
    assert "msiexec.exe" in win[1][-1] and "-Verb RunAs" in win[1][-1]  # Windows asks through UAC
    assert zerotier.install_steps("Darwin", tmp_path, have_brew=True) == [["brew", "install", "--cask", "zerotier-one"]]
    mac = zerotier.install_steps("Darwin", tmp_path, have_brew=False)
    assert mac[0][2] == zerotier.MAC_PKG and mac[1][:2] == ["sudo", "installer"]
    linux = zerotier.install_steps("Linux", tmp_path, have_brew=False)
    assert linux[0][2] == zerotier.LINUX_SCRIPT and linux[1][:2] == ["sudo", "bash"]
    with pytest.raises(RuntimeError):
        zerotier.install_steps("Plan9", tmp_path, have_brew=False)


def test_elevated_command_quotes_arguments():
    cmd = zerotier._elevated_windows(r"C:\it's\zt.exe", ["-q", "join", NET])
    assert "'C:\\it''s\\zt.exe'" in cmd[-1] and f"'-q','join','{NET}'" in cmd[-1] and "exit $p.ExitCode" in cmd[-1]


def test_network_ids():
    assert zerotier.valid_network(NET) and zerotier.valid_network(NET.upper())
    assert not zerotier.valid_network("8056c2e21c00000") and not zerotier.valid_network("8056c2e21c00000g")
    assert run("zerotier", "not-a-network") != 0


def test_zerotier_installs_joins_and_waits_for_the_address(monkeypatch, capsys):
    zt = FakeZeroTier(monkeypatch)
    assert run("zerotier", NET, "--yes") == 0
    out = capsys.readouterr().out
    assert any(is_join(c) and NET in " ".join(c) for c in zt.ran)
    assert zerotier.central_url(NET) in out and "10.147.17.5" in out


def test_zerotier_asks_before_installing(monkeypatch, capsys):
    zt = FakeZeroTier(monkeypatch)
    keyboard(monkeypatch, "n")
    assert run("zerotier", NET) == 1
    assert zt.ran == []  # said no: nothing ran


def test_setup_offers_zerotier_to_someone_at_the_keyboard(tmp_path, monkeypatch, capsys):
    zt = FakeZeroTier(monkeypatch)
    keyboard(monkeypatch, "", NET)  # Enter = yes, install; then the network ID
    cfg = tmp_path / "fleet.toml"
    assert run("--config", str(cfg), "setup", "--workdir", str(tmp_path / "w")) == 0
    assert any(is_join(c) for c in zt.ran)
    assert load_config(cfg).bind_host == "10.147.17.5"


def test_setup_with_a_network_installs_without_asking(tmp_path, monkeypatch, capsys):
    FakeZeroTier(monkeypatch)  # stdin is not a terminal here: no questions possible
    cfg = tmp_path / "fleet.toml"
    assert run("--config", str(cfg), "setup", "--workdir", str(tmp_path / "w"), "--zerotier", NET) == 0
    assert load_config(cfg).public_url == "http://10.147.17.5:8765"


def test_setup_without_a_keyboard_or_with_no_zerotier_stays_local(tmp_path, monkeypatch, capsys):
    zt = FakeZeroTier(monkeypatch)
    assert run("--config", str(tmp_path / "a.toml"), "setup", "--workdir", str(tmp_path / "w")) == 0
    keyboard(monkeypatch)  # at a terminal, but --no-zerotier
    assert run("--config", str(tmp_path / "b.toml"), "setup", "--workdir", str(tmp_path / "w"), "--no-zerotier") == 0
    assert zt.ran == []
    assert "fleet zerotier" in capsys.readouterr().out
    assert load_config(tmp_path / "a.toml").bind_host == load_config(tmp_path / "b.toml").bind_host == "127.0.0.1"


def test_unauthorized_member_times_out_and_setup_stays_local(tmp_path, monkeypatch, capsys):
    zt = FakeZeroTier(monkeypatch, installed=True, joined_address=None)  # joined, never authorized
    monkeypatch.setattr(zerotier.time, "monotonic", iter(range(0, 10_000, 100)).__next__)
    cfg = tmp_path / "fleet.toml"
    assert run("--config", str(cfg), "setup", "--workdir", str(tmp_path / "w"), "--zerotier", NET) == 0
    assert len(zt.ran) == 1  # already installed: only the join
    assert "run `fleet setup` again" in capsys.readouterr().out
    assert load_config(cfg).bind_host == "127.0.0.1"


def test_get_sh_gives_setup_the_terminal():
    text = (Path(__file__).parents[1] / "install" / "get.sh").read_text(encoding="utf-8")
    assert 'setup "$@" </dev/tty' in text


def test_join_uses_the_local_api_first_and_needs_no_administrator(monkeypatch, capsys):
    zt = FakeZeroTier(monkeypatch, installed=True, api=True)
    assert run("zerotier", NET) == 0
    assert zt.ran == []  # no permission prompt at all
    assert "10.147.17.5" in capsys.readouterr().out


def test_no_way_to_get_admin_rights_prints_the_manual_steps_and_keeps_waiting(monkeypatch, capsys):
    """An agent's terminal can neither read the token nor show UAC: a person joins by hand."""
    zt = FakeZeroTier(monkeypatch, installed=True, elevate=False)
    polls = iter([None, None, "10.147.17.9"])  # the person joins and authorizes meanwhile
    monkeypatch.setattr(discovery, "overlay_address", lambda: next(polls))
    assert run("zerotier", NET) == 0
    out = capsys.readouterr().out
    assert "Join New Network" in out and f"join {NET}" in out and "10.147.17.9" in out
    assert len(zt.ran) == 1


def test_join_via_api_reads_the_users_token_copy(tmp_path, monkeypatch):
    import httpx

    missing, user_copy = tmp_path / "nope", tmp_path / "authtoken.secret"
    user_copy.write_text("tok123\n", encoding="utf-8")
    monkeypatch.setattr(zerotier, "token_files", lambda: [missing, user_copy])
    seen = []

    def post(url, json, headers, timeout):
        seen.append((url, headers["X-ZT1-Auth"]))
        return httpx.Response(200 if headers["X-ZT1-Auth"] == "tok123" else 401)

    monkeypatch.setattr(httpx, "post", post)
    assert zerotier.join_via_api(NET) is True
    assert seen == [(f"{zerotier.API}/network/{NET}", "tok123")]
    user_copy.write_text("wrong", encoding="utf-8")
    assert zerotier.join_via_api(NET) is False

    def down(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", down)
    assert zerotier.join_via_api(NET) is False
