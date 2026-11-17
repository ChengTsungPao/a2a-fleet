"""Regression tests for the identity, pairing and chat-bot review findings."""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import types

import httpx
import pytest
from conftest import ADMIN, OPERATOR, VIEWER, make_config
from fastapi.testclient import TestClient

import a2a_fleet.bots.line  # noqa: F401  (platform modules are loaded on demand)
import a2a_fleet.bots.telegram  # noqa: F401
from a2a_fleet import bots, state
from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal, hash_token
from a2a_fleet.bots import Reply
from a2a_fleet.config import TokenConfig
from a2a_fleet.core.service import FleetService
from a2a_fleet.models import ApprovalDecision, DelegationPacket, TaskStatus
from a2a_fleet.net import pairing as pairing_mod
from a2a_fleet.net.pairing import ClaimBody, PairingError
from a2a_fleet.net.transports import PeerError, PeerTransport, register_transport

PEER_TOKEN = "tok-a-on-b-admin"
REAL_ASYNC_CLIENT = httpx.AsyncClient


def H(t):
    return {"Authorization": f"Bearer {t}"}


# ---------- 1. a peer request is checked against the caller's own scope ----------
@pytest.fixture
def peers(tmp_path):
    """node-a forwards to node-b with an *admin* forwarder token, so only node-a's check can stop a viewer."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    cfg_b = make_config(tmp_path / "b", node_name="node-b")
    cfg_b.auth.tokens.append(TokenConfig(name="node-a", role="admin", token_sha256=hash_token(PEER_TOKEN), forwarder=True))
    with TestClient(create_app(cfg_b)) as client_b:

        @register_transport("inproc-fix")
        class InProc(PeerTransport):
            async def request(self, caller, method, path, params=None, json=None):
                r = client_b.request(method, "/api/v1" + path, json=json,
                                     params={k: v for k, v in (params or {}).items() if v is not None},
                                     headers={"Authorization": f"Bearer {PEER_TOKEN}", "X-Fleet-On-Behalf-Of": caller})
                if r.status_code >= 400:
                    raise PeerError(r.status_code, r.json().get("detail", ""))
                return r.json()

        cfg_a = make_config(tmp_path / "a", node_name="node-a", peers=[
            {"name": "node-b", "url": "http://unused", "token_env": "X", "transport": "inproc-fix"}])
        with TestClient(create_app(cfg_a)) as client_a:
            yield client_a, client_b


def test_a_viewer_cannot_start_or_decide_work_on_a_peer(peers):
    a, b = peers
    body = {"target_node": "node-b", "agent": "echo", "instruction": "x"}
    assert a.post("/api/v1/tasks", headers=H(VIEWER), json=body).status_code == 403
    assert a.post("/api/v1/quick/hello", headers=H(VIEWER), params={"node": "node-b"}).status_code == 403
    assert b.get("/api/v1/tasks", headers=H(ADMIN)).json() == []  # nothing reached node-b
    decision = {"decision": "approve"}
    assert a.post("/api/v1/tasks/t_x/approval", headers=H(VIEWER), params={"node": "node-b"}, json=decision).status_code == 403
    assert a.post("/api/v1/tasks/t_x/cancel", headers=H(VIEWER), params={"node": "node-b"}).status_code == 403
    # the lower of the two roles applies: an operator cannot approve through an admin forwarder
    assert a.post("/api/v1/tasks/t_x/approval", headers=H(OPERATOR), params={"node": "node-b"}, json=decision).status_code == 403
    # reading stays open to viewers
    assert a.get("/api/v1/tasks", headers=H(VIEWER), params={"node": "node-b"}).status_code == 200


def test_fleet_checks_scopes_itself(peers):
    a, _ = peers
    fleet, nobody = a.app.fleet, Principal("ghost", "viewer")
    for call in (fleet.submit(DelegationPacket(target_node="node-b", agent="echo", instruction="x"), nobody),
                 fleet.cancel("t_x", "node-b", nobody),
                 fleet.decide("t_x", "node-b", ApprovalDecision(decision="approve"), nobody)):
        with pytest.raises(PermissionError):
            asyncio.run(call)

    def refuse(scope):
        raise PermissionError(scope)
    no_scope = types.SimpleNamespace(name="x", require=refuse)
    for call in (fleet.get("t", None, no_scope), fleet.list(None, no_scope), fleet.log("t", None, no_scope),
                 fleet.usage(None, no_scope), fleet.audit(None, no_scope), fleet.nodes(no_scope),
                 fleet.verify_audit(None, no_scope)):
        with pytest.raises(PermissionError, match="read"):
            asyncio.run(call)


# ---------- 2-5. pairing ----------
@pytest.fixture
def node(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as client:
        yield client


def open_code(client):
    return client.post("/api/v1/pair/open", headers=H(ADMIN)).json()["code"]


def claim(client, code, name="lap"):
    return client.post("/pair/claim", json={"code": code, "node": name, "port": 8765, "token": "t" * 32})


def test_a_peer_cannot_take_an_existing_name(node):
    for taken in ("admin", "desktop", "watcher"):
        r = claim(node, open_code(node), taken)
        assert r.status_code == 403 and "already" in r.json()["detail"], taken
    assert node.get("/api/v1/me", headers=H(ADMIN)).json()["name"] == "admin"  # the admin token survives
    assert node.get("/api/v1/me", headers=H(OPERATOR)).status_code == 200
    # re-pairing the same machine still works
    first = claim(node, open_code(node))
    assert first.status_code == 200
    again = claim(node, open_code(node))
    assert again.status_code == 200
    assert node.app.pairing.auth.verify(again.json()["token"]).name == "lap"
    assert node.app.pairing.auth.verify(first.json()["token"]) is None  # replaced, not added


def fake_remote(monkeypatch, answer):
    """The machine being joined: answers /pair/hello as 'lap', and /pair/claim with `answer()`."""
    claims = []
    real = REAL_ASYNC_CLIENT

    def handler(request):
        if request.url.path == "/pair/hello":
            return httpx.Response(200, json={"fleet": True, "node": "lap"})
        claims.append(json.loads(request.content))
        return answer()

    monkeypatch.setattr(pairing_mod.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return claims


def join(node):
    return node.post("/api/v1/pair/join", headers=H(ADMIN), json={"url": "http://lap.test:8765", "code": "123-456"})


def test_join_refuses_a_remote_name_that_is_taken(node, monkeypatch):
    claims = []
    real = REAL_ASYNC_CLIENT
    monkeypatch.setattr(pairing_mod.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"fleet": True, "node": "admin"}) if req.url.path == "/pair/hello"
        else claims.append(req) or httpx.Response(200, json={"token": "x"})), **kw))
    r = join(node)
    assert r.status_code == 403 and "already" in r.json()["detail"] and claims == []
    assert node.get("/api/v1/me", headers=H(ADMIN)).status_code == 200


def test_a_failed_join_keeps_the_working_pairing(node, monkeypatch):
    status = {"code": 200}
    claims = fake_remote(monkeypatch, lambda: httpx.Response(status["code"], json={"token": "tok-for-us", "detail": "wrong pairing code"}))
    assert join(node).status_code == 200
    old = claims[0]["token"]
    assert node.app.pairing.auth.verify(old).name == "lap"
    status["code"] = 403
    r = join(node)  # re-running `fleet pair` with a wrong code
    assert r.status_code == 403 and "wrong pairing code" in r.json()["detail"]
    assert node.app.pairing.auth.verify(old).name == "lap"  # still works
    assert node.app.pairing.auth.verify(claims[1]["token"]) is None
    assert [t.name for t in node.app.pairing._state.tokens] == ["lap"]


def test_a_failed_join_without_a_previous_pairing_leaves_nothing(node, monkeypatch):
    claims = fake_remote(monkeypatch, lambda: httpx.Response(403, json={"detail": "wrong pairing code"}))
    assert join(node).status_code == 403
    assert node.app.pairing.auth.verify(claims[0]["token"]) is None and node.app.pairing._state.tokens == []


def test_join_does_not_echo_the_remote_body(node, monkeypatch):
    fake_remote(monkeypatch, lambda: httpx.Response(500, text="Traceback: SECRET-INTERNALS"))
    r = join(node)
    assert r.status_code == 403 and "SECRET" not in r.json()["detail"]
    fake_remote(monkeypatch, lambda: httpx.Response(403, json={"detail": "x" * 5000}))
    detail = join(node).json()["detail"]
    assert "x" * 200 in detail and len(detail) < 300


def test_wrong_guesses_lock_only_their_source(node):
    pm = node.app.pairing
    code = open_code(node)
    wrong = "000-000" if code != "000-000" else "111-111"

    def body(c, name="lap"):
        return ClaimBody(code=c, node=name, port=8765, token="t" * 32)

    for _ in range(pairing_mod.MAX_ATTEMPTS):
        with pytest.raises(PairingError, match="wrong"):
            pm.claim(body(wrong), "10.0.0.66")
    assert pm.status(Principal("admin", "admin"))["open"] is True  # one noisy host does not close pairing for everyone
    with pytest.raises(PairingError):
        pm.claim(body(code), "10.0.0.66")  # that host is locked out, even with the right code
    assert pm.claim(body(code), "10.0.0.2")["node"] == "test-node"
    # a global cap still closes the window
    code = open_code(node)
    hosts = (f"10.0.1.{i}" for i in range(100))
    for _ in range(pairing_mod.MAX_TOTAL_ATTEMPTS):
        with pytest.raises(PairingError):
            pm.claim(body(wrong), next(hosts))
    assert pm.status(Principal("admin", "admin"))["open"] is False


# ---------- 6. the on-behalf-of name ----------
def test_a_forwarder_cannot_claim_a_multi_hop_identity(node):
    me = node.get("/api/v1/me", headers={**H(OPERATOR), "X-Fleet-On-Behalf-Of": "x>admin"}).json()
    assert me["name"].count(">") == 1 and me["name"].startswith("desktop>") and not me["name"].endswith(">admin")
    me = node.get("/api/v1/me", headers={**H(OPERATOR), "X-Fleet-On-Behalf-Of": "bob\x7f smith"}).json()
    assert me["name"] == "desktop>bob_smith"
    me = node.get("/api/v1/me", headers={**H(OPERATOR), "X-Fleet-On-Behalf-Of": "a.b@c-d_e"}).json()
    assert me["name"] == "desktop>a.b@c-d_e"


# ---------- 7-9. chat bots ----------
@pytest.fixture
def make_svc(tmp_path, monkeypatch):
    monkeypatch.setenv("TG_TOKEN", "123:abc")
    monkeypatch.setenv("LINE_TOKEN", "line-access")
    monkeypatch.setenv("LINE_SECRET", "line-secret")
    made = []

    def make(notifiers):
        s = FleetService(make_config(tmp_path, notifiers=notifiers))
        s.bots = bots.attach(s)  # what the app does (kept on the service here for the tests to reach)
        made.append(s)
        return s
    yield make
    for s in made:
        s.store.close()


def fake_telegram(bot, updates):
    calls = []

    def call(method, http_timeout=15, **payload):
        calls.append((method, payload))
        if method == "getUpdates":
            result, updates[:] = list(updates), []
            return result
        return True
    bot._call = call
    return calls


def press(update_id, task_id, user, chat):
    return {"update_id": update_id, "callback_query": {"id": f"q{update_id}", "data": f"a:{task_id}", "from": {"id": user},
                                                       "message": {"message_id": 9, "chat": {"id": chat}}}}


def pending(svc):
    return svc.submit(DelegationPacket(agent="echo", instruction="deploy it"), Principal("desktop", "operator"))


def test_telegram_group_members_are_not_trusted_by_default(make_svc, caplog):
    with caplog.at_level(logging.WARNING, logger="a2a_fleet.bots"):
        svc = make_svc({"grp": {"kind": "telegram", "bot_token_env": "TG_TOKEN", "chat_id": "-100555", "approve": True}})
    bot = svc.bots["grp"]
    assert bot.allowed == set() and "allow" in caplog.text
    task = pending(svc)
    calls = fake_telegram(bot, [press(1, task.id, 7, -100555)])
    bot.poll_once()
    assert svc.get(task.id).status is TaskStatus.PENDING_APPROVAL
    assert [p["text"] for m, p in calls if m == "answerCallbackQuery"] == ["Not allowed."]


def test_telegram_allow_list_is_about_the_sender_not_the_chat(make_svc):
    svc = make_svc({"grp": {"kind": "telegram", "bot_token_env": "TG_TOKEN", "chat_id": "-100555", "allow": ["7"], "approve": True},
                    "dm": {"kind": "telegram", "bot_token_env": "TG_TOKEN", "chat_id": "42"}})
    assert svc.bots["dm"].allowed == {"42"}  # a private chat: the chat is the person
    bot = svc.bots["grp"]
    task = pending(svc)
    calls = fake_telegram(bot, [press(1, task.id, 8, -100555), press(2, task.id, 7, -100555),
                                {"update_id": 3, "message": {"text": "pending", "from": {"id": 7}, "chat": {"id": -100555}}}])
    assert bot.poll_once() == 3
    assert svc.get(task.id).approval.decided_by == "telegram:grp"
    assert [p["text"] for m, p in calls if m == "answerCallbackQuery"] == ["Not allowed.", "Approved."]
    edits = [p for m, p in calls if m == "editMessageReplyMarkup"]
    assert len(edits) == 1 and edits[0]["chat_id"] == -100555
    assert [p["chat_id"] for m, p in calls if m == "sendMessage"] == [-100555]  # answers go to the chat


def line_post(bot, events):
    body = json.dumps({"events": events}).encode()
    sig = base64.b64encode(hmac.new(b"line-secret", body, hashlib.sha256).digest()).decode()
    return bot.handle_webhook({"x-line-signature": sig}, body)


LINE = {"line": {"kind": "line", "bot_token_env": "LINE_TOKEN", "secret_env": "LINE_SECRET", "chat_id": "Uowner", "approve": True}}


def text_event(event_id, text="pending", redelivery=False):
    return {"type": "message", "webhookEventId": event_id, "deliveryContext": {"isRedelivery": redelivery},
            "replyToken": "rt", "source": {"userId": "Uowner"}, "message": {"type": "text", "text": text}}


def test_line_skips_repeated_and_redelivered_events(make_svc, monkeypatch):
    bot = make_svc(LINE).bots["line"]
    seen = []
    monkeypatch.setattr(bot, "dispatch", lambda incoming: seen.append(incoming.text) or Reply("ok"))
    monkeypatch.setattr(bot, "reply", lambda incoming, text: None)
    assert line_post(bot, [text_event("E1", "one")])[0] == 200
    assert line_post(bot, [text_event("E1", "one"), text_event("E2", "two", redelivery=True), text_event("E3", "three")])[0] == 200
    assert seen == ["one", "three"]
    line_post(bot, [text_event(f"N{i}") for i in range(1500)])
    assert len(bot._seen_events) <= 1000


def test_one_bad_event_does_not_lose_the_batch(make_svc, monkeypatch):
    svc = make_svc({**LINE, "tg": {"kind": "telegram", "bot_token_env": "TG_TOKEN", "chat_id": "42", "approve": True}})
    for bot in svc.bots.values():
        handled = []

        def dispatch(incoming, handled=handled):
            if incoming.text == "boom":
                raise RuntimeError("boom")
            handled.append(incoming.text)
            return Reply("ok")
        monkeypatch.setattr(bot, "dispatch", dispatch)
        monkeypatch.setattr(bot, "reply", lambda incoming, text: None)
        if bot.kind == "line":
            assert line_post(bot, [text_event("B1", "boom"), text_event("B2", "after")])[0] == 200
        else:
            fake_telegram(bot, [{"update_id": 1, "message": {"text": "boom", "from": {"id": 42}, "chat": {"id": 42}}},
                                {"update_id": 2, "message": {"text": "after", "from": {"id": 42}, "chat": {"id": 42}}}])
            assert bot.poll_once() == 2
        assert handled == ["after"], bot.kind


# ---------- 10. managed.toml is never readable by others, not even briefly ----------
def test_private_files_are_created_owner_only(tmp_path, monkeypatch):
    opened = []

    def spy_open(path, flags, mode=0o777):
        opened.append((str(path), mode))
        return os.open(path, flags, mode)
    posix = types.SimpleNamespace(**{k: getattr(os, k) for k in ("replace", "chmod", "fdopen", "O_WRONLY", "O_CREAT", "O_TRUNC")},
                                  name="posix", open=spy_open)
    monkeypatch.setattr(state, "os", posix)
    path = tmp_path / "managed.toml"
    state.save(path, state.ManagedState())
    assert opened and opened[0][0].endswith(".tmp") and opened[0][1] == 0o600
    assert path.read_text(encoding="utf-8").startswith("# Written by a2a-fleet")
