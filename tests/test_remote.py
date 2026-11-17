"""pc_remote embedded in the fleet daemon (on its own: test_remote_standalone.py)."""
import sys

import pytest
from conftest import ADMIN, OPERATOR, PY, VIEWER, make_config
from fastapi.testclient import TestClient

import pc_remote.system as system
from a2a_fleet.app import create_app
from pc_remote.config import RemoteConfig
from pc_remote.standalone import create_app as create_standalone

R = "/api/v1/remote"


def H(t):
    return {"Authorization": f"Bearer {t}"}


def remote_cfg(tmp_path, **kw):
    shared, inbox = tmp_path / "shared", tmp_path / "inbox"
    (shared / "sub").mkdir(parents=True, exist_ok=True)
    (shared / "note.txt").write_text("hello phone", encoding="utf-8")
    (tmp_path / "private.txt").write_text("not shared", encoding="utf-8")
    base = {"features": ["status", "actions", "clipboard", "files", "screenshot", "media", "power"],
            "actions": {"say": [PY, "-c", "print('done it')"]}, "file_roots": [str(shared)],
            "inbox_dir": str(inbox), "power": ["lock"], "max_upload_mb": 1}
    return {**base, **kw}


@pytest.fixture
def client(tmp_path):
    cfg = make_config(tmp_path, remote=remote_cfg(tmp_path))
    with TestClient(create_app(cfg)) as c:
        yield c


def test_info_and_status(client):
    info = client.get(f"{R}/info", headers=H(VIEWER)).json()
    assert info["actions"] == ["say"] and info["power"] == ["lock"] and info["can_upload"]
    s = client.get(f"{R}/status", headers=H(VIEWER)).json()
    assert s["cpu"]["cores"] >= 1 and s["memory"]["total_gb"] > 0
    assert "top_processes" in s and "top_processes_age_s" in s  # the ranking itself is measured in the background
    assert client.get(f"{R}/status").status_code == 401
    assert client.get("/remote/").status_code == 200  # the page itself holds no data
    # signed in to the Fleet UI is signed in here: the page is told the Fleet's key before any token
    assert client.get("/remote/host.json").json() == {"token_key": "fleet.token", "home": {"label": "Fleet", "href": "/"}}


def test_the_fleet_tells_the_page_who_is_calling_and_where_its_token_lives(client):
    info = client.get(f"{R}/info", headers=H(VIEWER)).json()
    assert info["caller"] == {"name": "watcher", "role": "view"}
    assert info["token_key"] == "fleet.token" and info["home"] == {"label": "Fleet", "href": "/"}
    assert client.get(f"{R}/info", headers=H(OPERATOR)).json()["caller"] == {"name": "desktop", "role": "control"}
    node = client.get("/api/v1/node", headers=H(VIEWER)).json()
    assert node["remote"] == ["status", "actions", "clipboard", "files", "screenshot", "media", "power"]


def test_the_fleet_runs_without_pc_remote_installed(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "pc_remote", None)  # makes `import pc_remote` fail
    with TestClient(create_app(make_config(tmp_path, remote=remote_cfg(tmp_path)))) as c:
        node = c.get("/api/v1/node", headers=H(VIEWER))
        assert node.status_code == 200 and node.json()["remote"] == []
        assert c.get(f"{R}/info", headers=H(OPERATOR)).status_code == 404
        assert c.get("/", headers=H(OPERATOR)).status_code == 200  # the Fleet UI is still there


def test_an_unknown_remote_setting_is_refused_when_the_node_starts(tmp_path):
    with pytest.raises(ValueError, match=r"(?s)\[remote\] table of the config is not valid.*feautres"):
        create_app(make_config(tmp_path, remote={"feautres": ["clipboard"]}))


def test_viewer_can_look_but_not_touch(client):
    for method, path in (("POST", "/actions/say"), ("GET", "/clipboard"), ("GET", "/screenshot"),
                         ("POST", "/media/mute"), ("GET", "/files/download?path=x")):
        assert client.request(method, R + path, headers=H(VIEWER)).status_code == 403, path


def test_actions_run_by_name_only(client):
    r = client.post(f"{R}/actions/say", headers=H(OPERATOR)).json()
    assert r["exit_code"] == 0 and "done it" in r["output"]
    assert client.post(f"{R}/actions/calc.exe", headers=H(OPERATOR)).status_code == 404
    audit = client.get("/api/v1/audit", headers=H(ADMIN)).json()
    assert any(e["action"] == "remote.action" and e["actor"] == "desktop" for e in audit)


def test_files(client, tmp_path):
    h = H(OPERATOR)
    shared = tmp_path / "shared"
    roots = client.get(f"{R}/files", headers=h).json()
    assert [e["name"] for e in roots["entries"]] == [str(shared)]
    listing = client.get(f"{R}/files", params={"path": str(shared)}, headers=h).json()
    assert [(e["name"], e["is_dir"]) for e in listing["entries"]] == [("sub", True), ("note.txt", False)]
    assert listing["parent"] is None  # cannot climb above a shared folder
    got = client.get(f"{R}/files/download", params={"path": str(shared / "note.txt")}, headers=h)
    assert got.status_code == 200 and got.text == "hello phone"
    # outside the shared folders, including via "..", is refused
    for bad in (str(tmp_path / "private.txt"), str(shared / ".." / "private.txt")):
        assert client.get(f"{R}/files/download", params={"path": bad}, headers=h).status_code == 403
    assert client.get(f"{R}/files", params={"path": str(tmp_path)}, headers=h).status_code == 403


def test_upload_lands_in_the_inbox_and_never_overwrites(client, tmp_path):
    h = H(OPERATOR)
    for _ in range(2):
        r = client.put(f"{R}/files/upload", params={"name": "../../evil/photo.jpg"}, content=b"abc", headers=h)
        assert r.status_code == 200
    assert sorted(p.name for p in (tmp_path / "inbox").iterdir()) == ["photo (1).jpg", "photo.jpg"]
    big = client.put(f"{R}/files/upload", params={"name": "big.bin"}, content=b"x" * (2**20 + 1), headers=h)
    assert big.status_code == 413 and not (tmp_path / "inbox" / "big.bin").exists()


def test_clipboard_screen_media_power(client, monkeypatch):
    h, box, sent = H(OPERATOR), {"text": "from pc"}, []
    monkeypatch.setattr(system, "clipboard_get", lambda: box["text"])
    monkeypatch.setattr(system, "clipboard_set", lambda t: box.update(text=t))
    monkeypatch.setattr(system, "screenshot_jpeg", lambda scale=0.5: b"\xff\xd8jpeg")
    monkeypatch.setattr(system, "media_key", lambda k: sent.append(k))
    monkeypatch.setattr(system, "power", lambda a: sent.append("power:" + a))

    assert client.get(f"{R}/clipboard", headers=h).json() == {"text": "from pc"}
    assert client.put(f"{R}/clipboard", headers=h, json={"text": "來自手機"}).json() == {"chars": 4}
    assert box["text"] == "來自手機"
    shot = client.get(f"{R}/screenshot", headers=h)
    assert shot.headers["content-type"] == "image/jpeg" and shot.content.startswith(b"\xff\xd8")
    assert client.post(f"{R}/media/vol_up", headers=h).status_code == 200
    assert client.post(f"{R}/media/eject", headers=h).status_code == 404
    assert client.post(f"{R}/power/lock", headers=h, json={}).status_code == 400  # needs confirm
    assert client.post(f"{R}/power/lock", headers=h, json={"confirm": True}).status_code == 200
    assert client.post(f"{R}/power/shutdown", headers=h, json={"confirm": True}).status_code == 404  # not enabled
    assert sent == ["vol_up", "power:lock"]
    actions = [e["action"] for e in client.get("/api/v1/audit", headers=H(ADMIN)).json()]
    assert {"remote.clipboard.read", "remote.clipboard.write", "remote.screenshot", "remote.power"} <= set(actions)


def test_features_are_off_unless_enabled(tmp_path):
    cfg = make_config(tmp_path, remote={"features": ["status"]})
    with TestClient(create_app(cfg)) as c:
        assert c.get(f"{R}/status", headers=H(OPERATOR)).status_code == 200
        assert c.get(f"{R}/clipboard", headers=H(OPERATOR)).status_code == 404
        assert c.get(f"{R}/info", headers=H(OPERATOR)).json()["features"] == ["status"]
    cfg = make_config(tmp_path, remote={"enabled": False})
    with TestClient(create_app(cfg)) as c:
        assert c.get(f"{R}/info", headers=H(OPERATOR)).status_code == 404
        assert c.get("/api/v1/node", headers=H(OPERATOR)).json()["remote"] == []


def test_runs_on_its_own_without_the_fleet(tmp_path):
    app = create_standalone(RemoteConfig(**remote_cfg(tmp_path)), token="a-long-standalone-token")
    with TestClient(app) as c:
        assert c.get(f"{R}/info").status_code == 401
        assert c.get(f"{R}/info", headers=H("wrong")).status_code == 401
        h = H("a-long-standalone-token")
        assert c.get(f"{R}/info", headers=h).json()["actions"] == ["say"]
        assert "done it" in c.post(f"{R}/actions/say", headers=h).json()["output"]
        assert c.get(f"{R}/files/download", params={"path": str(tmp_path / "private.txt")}, headers=h).status_code == 403
        assert c.get("/remote/").status_code == 200


def test_pc_remote_does_not_import_the_fleet():
    import pathlib

    src = pathlib.Path(system.__file__).parent
    for f in src.glob("*.py"):
        assert "a2a_fleet" not in f.read_text(encoding="utf-8"), f.name


def test_standalone_refuses_unsafe_starts(monkeypatch, capsys):
    from pc_remote.standalone import main

    monkeypatch.delenv("PC_REMOTE_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="PC_REMOTE_TOKEN"):
        main(["serve"])
    monkeypatch.setenv("PC_REMOTE_TOKEN", "short")
    with pytest.raises(SystemExit, match="at least 16"):
        main(["serve"])
    monkeypatch.setenv("PC_REMOTE_TOKEN", "a-long-standalone-token")
    with pytest.raises(SystemExit, match="every interface"):
        main(["serve", "--host", "0.0.0.0"])


def test_system_helpers(tmp_path):
    for action in ("lock", "sleep", "restart", "shutdown"):
        command = system.power_command(action)
        assert command and all(isinstance(part, str) for part in command)
    with pytest.raises(KeyError):
        system.media_key("eject")

    root = tmp_path / "root"
    (root / "b-dir").mkdir(parents=True)
    (root / "A.txt").write_text("x")
    (root / "c.txt").write_text("xyz")
    assert [e["name"] for e in system.list_dir(root)] == ["b-dir", "A.txt", "c.txt"]  # folders first, then by name
    assert system.list_dir(root, limit=1)[0]["name"] == "b-dir"
    assert system.resolve_under(str(root / "A.txt"), [str(root)]) == (root / "A.txt").resolve()
    with pytest.raises(PermissionError):
        system.resolve_under(str(tmp_path), [str(root)])

    slow = system.run_action([PY, "-c", "import time; time.sleep(5)"], timeout=1)
    assert slow == {"exit_code": None, "output": "timed out after 1s"}
    failed = system.run_action([PY, "-c", "import sys; print('oops'); sys.exit(4)"], timeout=10)
    assert failed["exit_code"] == 4 and "oops" in failed["output"]
