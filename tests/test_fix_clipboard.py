import subprocess

import pytest
from conftest import OPERATOR, make_config
from fastapi.testclient import TestClient
from test_remote import H, R, remote_cfg

import pc_remote.system as system
from a2a_fleet.app import create_app


@pytest.fixture
def linux_xclip(monkeypatch):
    monkeypatch.setattr(system, "WIN", False)
    monkeypatch.setattr(system, "MAC", False)
    monkeypatch.setattr(system.shutil, "which", lambda name: "/usr/bin/xclip" if name == "xclip" else None)
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(system.subprocess, "run", run)
    return calls


def test_linux_clipboard_write_does_not_capture_output(linux_xclip):
    system.clipboard_set("hello 中文")
    [(argv, kw)] = linux_xclip
    assert argv == ["xclip", "-selection", "clipboard"]
    assert kw["input"] == "hello 中文"
    assert kw["stdout"] is subprocess.DEVNULL and kw["stderr"] is subprocess.DEVNULL
    assert "capture_output" not in kw


def test_linux_clipboard_write_timeout_is_a_clear_error(linux_xclip, monkeypatch):
    def hang(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(system.subprocess, "run", hang)
    with pytest.raises(RuntimeError, match="xclip timed out"):
        system.clipboard_set("x")


def test_linux_clipboard_write_failure_is_a_clear_error(linux_xclip, monkeypatch):
    monkeypatch.setattr(system.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 1))
    with pytest.raises(RuntimeError, match="exit code 1"):
        system.clipboard_set("x")


def test_api_maps_clipboard_runtime_error_to_503(tmp_path, monkeypatch):
    def fail(text):
        raise RuntimeError("xclip timed out setting the clipboard")

    monkeypatch.setattr(system, "clipboard_set", fail)
    with TestClient(create_app(make_config(tmp_path, remote=remote_cfg(tmp_path)))) as c:
        resp = c.put(f"{R}/clipboard", headers=H(OPERATOR), json={"text": "x"})
    assert resp.status_code == 503
    assert resp.json()["detail"] == "xclip timed out setting the clipboard"
