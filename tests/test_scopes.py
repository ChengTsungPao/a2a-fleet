"""Who may call what, checked over every REST route and MCP tool (local requests only).

The tables below must name every route and tool: a new one fails here until it is classified.
"""
import json
import time

import pytest
from conftest import ADMIN, OPERATOR, PY, VIEWER, make_config
from fastapi.testclient import TestClient

import pc_remote.system
from a2a_fleet.app import create_app


def H(token):
    return {"Authorization": f"Bearer {token}"}


# Reachable without a token. Everything else must answer 401 first.
PUBLIC = {("GET", "/healthz"), ("GET", "/pair/hello"), ("POST", "/pair/claim"), ("POST", "/bots/{name}/webhook"),
          ("GET", "/remote/host.json")}  # the remote page's own settings: a key name and a link, no data
UI = {"/", "/static", "/remote", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc",  # pages, no data
      "/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"}  # the app icon, for phones

# Admin only: an operator is refused.
ADMIN_ONLY = {("POST", "/api/v1/pair/open"), ("GET", "/api/v1/pair/status"), ("POST", "/api/v1/pair/join"),
              ("DELETE", "/api/v1/peers/{name}"), ("POST", "/api/v1/tokens"), ("GET", "/api/v1/discover"),
              ("POST", "/api/v1/tasks/{task_id}/approval"),
              # Settings: installing software and joining a network on this computer
              ("POST", "/api/v1/settings/install"), ("POST", "/api/v1/settings/agents/{kind}/enable"),
              ("POST", "/api/v1/settings/zerotier/join")}

# A valid request for every state-changing route, so a refusal is the scope check and not validation.
REQUESTS = {
    ("POST", "/api/v1/tasks"): {"json": {"agent": "echo", "instruction": "x"}},
    ("POST", "/api/v1/tasks/{task_id}/cancel"): {},
    ("POST", "/api/v1/tasks/{task_id}/approval"): {"json": {"decision": "approve"}},
    ("POST", "/api/v1/quick/{name}"): {},
    ("POST", "/api/v1/conversations"): {"json": {"topic": "t", "participants": [{"name": "a", "agent": "echo"},
                                                                                {"name": "b", "agent": "echo"}]}},
    ("POST", "/api/v1/conversations/{conv_id}/messages"): {"json": {"text": "x"}},
    ("POST", "/api/v1/conversations/{conv_id}/stop"): {},
    ("POST", "/api/v1/ask"): {"json": {"message": "x", "agent": "echo", "wait_s": 0}},
    ("POST", "/api/v1/pair/open"): {},
    ("POST", "/api/v1/pair/join"): {"json": {"url": "http://127.0.0.1:9", "code": "123456"}},
    ("DELETE", "/api/v1/peers/{name}"): {},
    ("POST", "/api/v1/tokens"): {"json": {"name": "x"}},
    ("POST", "/api/v1/link/poll"): {"json": {"wait_s": 0}},
    ("POST", "/api/v1/link/respond"): {"json": {"id": "x", "status": 200}},
    ("POST", "/api/v1/remote/actions/{name}"): {},
    ("PUT", "/api/v1/remote/clipboard"): {"json": {"text": "x"}},
    ("POST", "/api/v1/remote/media/{key}"): {},
    ("POST", "/api/v1/remote/power/{action}"): {"json": {"confirm": True}},
    ("PUT", "/api/v1/remote/files/upload"): {"params": {"name": "x.txt"}, "content": b"x"},
    ("POST", "/api/v1/settings/install"): {"json": {"what": "claude"}},
    ("POST", "/api/v1/settings/agents/{kind}/enable"): {},
    ("POST", "/api/v1/settings/zerotier/join"): {"json": {"network": "8056c2e21c000001"}},
    ("POST", "/pair/claim"): {"json": {}},
    ("POST", "/bots/{name}/webhook"): {"json": {}},
}
# Safe on this side: discovery scans only localhost if the check were ever missing.
GET_PARAMS = {"/api/v1/discover": {"subnet": "127.0.0.1/32", "port": "9"},
              "/api/v1/remote/files/download": {"path": "nope"}}

# MCP: the tools that change something, with valid arguments; every other tool only reads.
MCP_WRITE = {
    "start_task": {"instruction": "x", "agent": "echo"},
    "cancel_task": {"task_id": "{task_id}"},
    "ask_agent": {"message": "x", "agent": "echo", "wait_s": 0},
    "start_conversation": {"topic": "t", "participants": [{"name": "a", "agent": "echo"}, {"name": "b", "agent": "echo"}]},
    "post_message": {"conversation_id": "{conv_id}", "text": "x"},
    "stop_conversation": {"conversation_id": "{conv_id}"},
}
MCP_READ = {"list_nodes", "get_status", "wait_task", "get_log", "list_tasks", "get_reply", "list_conversations",
            "get_conversation", "list_sessions"}


def _routes(app):
    """(method, path) of every route, and the paths of mounts, flattening included routers."""
    try:
        from fastapi.routing import iter_route_contexts

        contexts = list(iter_route_contexts(app.inner.routes))
    except ImportError:  # older FastAPI: routes are already flat
        contexts = app.inner.routes
    routes, mounts = set(), set()
    for r in contexts:
        methods = getattr(r, "methods", None)
        if methods:
            routes |= {(m, r.path) for m in methods if m != "HEAD"}
        else:
            mounts.add(r.path)
    return routes, mounts


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """A node with every pc_remote feature on, its operating-system calls replaced by failures."""
    for fn in ("clipboard_get", "clipboard_set", "screenshot_jpeg", "media_key", "power", "run_action"):
        monkeypatch.setattr(pc_remote.system, fn, lambda *a, _fn=fn, **k: (_ for _ in ()).throw(
            AssertionError(f"{_fn} must not run in this test")))
    cfg = make_config(tmp_path, remote={
        "enabled": True, "features": ["status", "actions", "clipboard", "files", "screenshot", "media", "power"],
        "actions": {"hi": [PY, "-c", "print(1)"]}, "power": ["lock"],
        "file_roots": [str(tmp_path)], "inbox_dir": str(tmp_path / "inbox")})
    with TestClient(create_app(cfg)) as c:
        task = c.post("/api/v1/tasks", headers=H(OPERATOR), json={"agent": "sleep", "instruction": "x"}).json()
        risky = c.post("/api/v1/tasks", headers=H(OPERATOR), json={"agent": "echo", "instruction": "deploy"}).json()
        conv = c.post("/api/v1/ask", headers=H(OPERATOR), json={"message": "x", "agent": "echo", "wait_s": 0}).json()
        ids = {"task_id": task["id"], "risky_id": risky["id"], "conv_id": conv["thread_id"]}
        yield c, ids
        c.post(f"/api/v1/tasks/{task['id']}/cancel", headers=H(ADMIN))


def _fill(method, path, ids):
    names = {"{task_id}": ids["risky_id"] if path.endswith("/approval") else ids["task_id"],
             "{conv_id}": ids["conv_id"], "{thread_id}": ids["conv_id"], "{key}": "mute", "{action}": "lock",
             "{kind}": "claude",
             "{name}": "hi" if "/remote/" in path else ("hello" if "/quick/" in path else "nobody")}
    for k, v in names.items():
        path = path.replace(k, v)
    return path


def _mcp(client, token, method, params=None):
    r = client.post("/mcp", headers={**H(token), "Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


@pytest.mark.parametrize("who", ["anonymous", "viewer", "operator"])
def test_every_route_and_tool_checks_its_scope(setup, who, caplog):
    client, ids = setup
    routes, mounts = _routes(client.app)
    # "" is the MCP app, checked below; /static/<version> serves the same files as /static
    assert {m for m in mounts - {""} if not m.startswith("/static/")} <= UI, mounts
    wrong = []

    if who == "anonymous":
        for method, path in sorted(routes):
            if path in UI:
                continue
            kw = REQUESTS.get((method, path), {"params": GET_PARAMS.get(path, {})})
            status = client.request(method, _fill(method, path, ids), **kw).status_code
            if (status == 401) == ((method, path) in PUBLIC):
                wrong.append((method, path, status))
        assert client.post("/mcp", json={}).status_code == 401
        assert client.get("/static/index.html").status_code == 200 and client.get("/remote/").status_code == 200
        assert not wrong, f"token required on exactly the non-public routes: {wrong}"
        return

    token, refused = (VIEWER, None) if who == "viewer" else (OPERATOR, ADMIN_ONLY)
    for method, path in sorted(routes):
        if not path.startswith("/api/"):
            continue
        if refused is None and method == "GET":  # a viewer may read; it is refused every change
            continue
        if refused is not None and (method, path) not in refused:
            continue
        kw = REQUESTS.get((method, path)) if method != "GET" else {"params": GET_PARAMS.get(path, {})}
        assert kw is not None, f"add a valid request for {method} {path} to REQUESTS"
        r = client.request(method, _fill(method, path, ids), headers=H(token), **kw)
        if r.status_code != 403:
            wrong.append((method, path, r.status_code, r.text[:200]))
    assert not wrong, f"{who} should be refused: {wrong}"

    tools = {t["name"] for t in _mcp(client, token, "tools/list")["tools"]}
    assert tools == set(MCP_WRITE) | MCP_READ, "classify the new MCP tool in MCP_WRITE or MCP_READ"
    if who == "viewer":
        for name, args in MCP_WRITE.items():
            args = json.loads(json.dumps(args).replace("{task_id}", ids["task_id"]).replace("{conv_id}", ids["conv_id"]))
            caplog.clear()
            res = _mcp(client, token, "tools/call", {"name": name, "arguments": args})
            # the SDK hides the message from the caller; the logged exception says why
            causes = [r.exc_info[1] for r in caplog.records if r.exc_info]
            assert res.get("isError") and any("lacks scope" in str(e.__cause__ or e.__context__ or e) for e in causes), (name, res, causes)


def test_cancel_over_rest(setup):
    client, ids = setup
    task_id = ids["task_id"]
    r = client.post(f"/api/v1/tasks/{task_id}/cancel", headers=H(OPERATOR))
    assert r.status_code == 200, r.text
    for _ in range(200):
        if client.get(f"/api/v1/tasks/{task_id}", headers=H(VIEWER)).json()["status"] == "cancelled":
            break
        time.sleep(0.05)
    assert client.get(f"/api/v1/tasks/{task_id}", headers=H(VIEWER)).json()["status"] == "cancelled"
    assert client.post("/api/v1/tasks/t_missing/cancel", headers=H(OPERATOR)).status_code == 404
