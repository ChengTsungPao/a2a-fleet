"""Defects found when the whole repo was reviewed (2027-01-01), one regression test each."""
from __future__ import annotations

import asyncio
import tomllib
from pathlib import Path

import httpx
import pytest
from test_fix_runtime import SLEEPERS, run_conv

from a2a_fleet.auth import Principal
from a2a_fleet.cli import setup
from a2a_fleet.config import PeerConfig, toml_str
from a2a_fleet.conversations import ConversationSpec
from a2a_fleet.net.pairing import _NAME
from a2a_fleet.net.transports import HttpTransport, PeerError
from pc_remote.config import RemoteConfig
from pc_remote.standalone import create_app


def test_a_name_ending_in_a_line_break_is_refused():
    """`$` also matches before a final newline: the name got through and made managed.toml unreadable."""
    assert _NAME.fullmatch("laptop") and not _NAME.match("laptop\n")


@pytest.mark.parametrize("text", ["plain", 'a "quoted" \\ path', "two\nlines\ttab", "中文", "\x7f\x01"])
def test_any_text_survives_a_round_trip_through_toml(text):
    assert tomllib.loads(f"x = {toml_str(text)}")["x"] == text


def test_a_peer_that_answers_with_a_web_page_is_a_peer_error():
    """Something else on the peer's address (a proxy, a login page) must not break the caller with a 500."""
    async def go():
        t = HttpTransport(PeerConfig(name="p", url="http://p", token="t" * 20))
        t._http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
        with pytest.raises(PeerError) as e:
            await t.request("me", "GET", "/node")
        assert e.value.status == 502
    asyncio.run(go())


def test_a_conversation_can_be_stopped_by_its_requester_whichever_way_they_came(tmp_path):
    """Posting already compared the originator; stopping compared the whole route and refused the same person."""
    async def scenario(app):
        m = app.conversations
        c = m.start(ConversationSpec(topic="t", max_turns=2, participants=SLEEPERS), Principal("desk>phone", "operator"))
        with pytest.raises(PermissionError):
            m.stop(c.id, Principal("someone", "operator"))
        return m.stop(c.id, Principal("phone", "operator"))

    assert run_conv(tmp_path, scenario).status == "stopped"


def test_an_upload_cut_off_half_way_leaves_no_file(tmp_path):
    """Only an oversized file was cleaned up; a phone losing its connection left a truncated one."""
    inbox = tmp_path / "inbox"
    app = create_app(RemoteConfig(features=["files"], inbox_dir=str(inbox)), "t" * 20)
    parts = [{"type": "http.request", "body": b"half", "more_body": True}, {"type": "http.disconnect"}]

    async def receive():
        return parts.pop(0)

    async def send(_):
        pass

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "PUT", "scheme": "http",
             "path": "/api/v1/remote/files/upload", "raw_path": b"/api/v1/remote/files/upload", "root_path": "",
             "query_string": b"name=photo.jpg", "client": ("1.1.1.1", 1), "server": ("t", 80),
             "headers": [(b"host", b"t"), (b"authorization", b"Bearer " + b"t" * 20)]}
    try:
        asyncio.run(app(scope, receive, send))
    except Exception:
        pass  # the caller is gone; only what is left on disk matters
    assert inbox.is_dir() and list(inbox.iterdir()) == []


def test_windows_autostart_needs_no_administrator_and_has_no_time_limit(monkeypatch):
    """`schtasks /SC ONLOGON` is refused without administrator rights, and its tasks end after 72 hours."""
    monkeypatch.setattr(setup, "_fleet_command", lambda: "fleet.exe")  # looking it up as Windows fails elsewhere
    monkeypatch.setattr(setup.sys, "platform", "win32")
    [[*_, script]], file, _ = setup.autostart_plan(Path("C:/Users/O'Neil/fleet.toml"))
    assert file is None and "Register-ScheduledTask" in script and "-ExecutionTimeLimit ([TimeSpan]::Zero)" in script
    assert "-AllowStartIfOnBatteries" in script and "O''Neil" in script
