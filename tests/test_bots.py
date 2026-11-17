"""Chat bots: the shared template, and each platform's way of sending and receiving.

Every platform's HTTP API is replaced by a recorder, so these tests check what
would be sent and how incoming events are handled, not the platforms themselves.
"""
import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx
import pytest
from conftest import make_config
from fastapi.testclient import TestClient

import a2a_fleet.bots.discord
import a2a_fleet.bots.line
import a2a_fleet.bots.slack
import a2a_fleet.bots.telegram  # noqa: F401  (platform modules are loaded on demand; the tests patch them)
from a2a_fleet import bots
from a2a_fleet.app import create_app
from a2a_fleet.bots import Action, ChatBot, Incoming, register_bot
from a2a_fleet.core import notify
from a2a_fleet.core.service import FleetService
from a2a_fleet.models import DelegationPacket, Task, TaskStatus


class Recorder:
    """Stands in for httpx.post: remembers every call and answers like the platform would."""

    def __init__(self):
        self.calls, self.updates = [], []

    def __call__(self, url, json=None, content=None, headers=None, timeout=None, **kw):
        self.calls.append({"url": url, "json": json, "content": content, "headers": headers or {}})
        result = True
        if url.endswith("/getUpdates"):
            result, self.updates = self.updates, []
        return httpx.Response(200, json={"ok": True, "result": result}, request=httpx.Request("POST", url))

    def sent(self, fragment):
        return [c for c in self.calls if fragment in c["url"]]


@pytest.fixture
def http(monkeypatch):
    rec = Recorder()
    for module in (notify, bots.telegram, bots.line, bots.slack, bots.discord):
        monkeypatch.setattr(module.httpx, "post", rec)
    for name, value in {"TG_TOKEN": "123:abc", "LINE_TOKEN": "line-access", "LINE_SECRET": "line-secret",
                        "SLACK_TOKEN": "xoxb-1", "SLACK_SECRET": "slack-secret", "HOOK_SECRET": "s3cret"}.items():
        monkeypatch.setenv(name, value)
    return rec


NOTIFIERS = {
    "tg": {"kind": "telegram", "bot_token_env": "TG_TOKEN", "chat_id": "42", "approve": True},
    "line": {"kind": "line", "bot_token_env": "LINE_TOKEN", "secret_env": "LINE_SECRET", "chat_id": "Uowner", "approve": True},
    "slack": {"kind": "slack", "bot_token_env": "SLACK_TOKEN", "secret_env": "SLACK_SECRET", "chat_id": "C1",
              "allow": ["Uboss"], "approve": True},
    "discord": {"kind": "discord", "url": "https://discord.test/hook"},
    "hook": {"kind": "webhook", "url": "http://hook/x", "secret_env": "HOOK_SECRET"},
}


@pytest.fixture
def svc(tmp_path, http):
    s = FleetService(make_config(tmp_path, notifiers=NOTIFIERS, public_url="http://10.0.0.1:8765/"))
    s.bots = bots.attach(s)  # what the app does (kept on the service here for the tests to reach)
    yield s  # not started: the tests drive bots by hand, and no agent runs
    s.store.close()


def pending(svc, operator, text="deploy it"):
    return svc.submit(DelegationPacket(agent="echo", instruction=text), operator)


def wait_calls(http, fragment, n=1):
    for _ in range(200):  # notifications are sent from a background thread
        if len(http.sent(fragment)) >= n:
            return http.sent(fragment)
        time.sleep(0.01)
    raise AssertionError(f"expected {n} call(s) to {fragment}, saw {[c['url'] for c in http.calls]}")


# ---------- the template ----------
def test_every_platform_is_a_chatbot_and_shares_the_decision_rules(svc, operator):
    assert {name: type(b).__name__ for name, b in svc.bots.items()} == {
        "tg": "TelegramBot", "line": "LineBot", "slack": "SlackBot", "discord": "DiscordBot"}
    assert all(isinstance(b, ChatBot) for b in svc.bots.values())
    assert [(b.kind, b.receives) for b in svc.bots.values()] == [
        ("telegram", "poll"), ("line", "webhook"), ("slack", "webhook"), ("discord", None)]

    bot = svc.bots["line"]
    task = pending(svc, operator)
    assert bot.dispatch(Incoming(sender="Ustranger", press=f"a:{task.id}")).text == "Not allowed."
    assert svc.get(task.id).status is TaskStatus.PENDING_APPROVAL
    assert svc.store.list_audit(limit=1)[0].action == "approval.refused"

    assert bot.dispatch(Incoming(sender="Uowner", press=f"a:{task.id}")).text == "Approved."
    decided = svc.get(task.id)
    assert decided.status is TaskStatus.QUEUED and decided.approval.decided_by == "line:line"
    assert "not pending approval" in bot.dispatch(Incoming(sender="Uowner", press=f"a:{task.id}")).text  # decided once
    assert bot.dispatch(Incoming(sender="Uowner", press="x:whatever")).text == "That button is no longer valid."


def test_text_commands(svc, operator):
    bot = svc.bots["tg"]
    say = lambda text: bot.dispatch(Incoming(sender="42", text=text)).text  # noqa: E731
    assert say("pending") == "Nothing is waiting for approval."
    first, second = pending(svc, operator, "deploy one"), pending(svc, operator, "deploy two")
    listing = say("/pending")
    assert first.id in listing and "deploy two" in listing
    assert say(f"approve {first.id}") == "Approved." and say(f"reject {second.id}") == "Rejected."
    assert svc.get(second.id).status is TaskStatus.REJECTED
    assert say("hello?") == bots.HELP and say("") == bots.HELP and say("approve") == "Usage: approve <task id>"


def test_a_new_platform_is_one_small_subclass(tmp_path, http, operator):
    """What adding a platform costs: say how to send, how to verify, how to parse, how to reply."""
    outbox = []

    @register_bot("carrier-pigeon")
    class PigeonBot(ChatBot):
        receives = "webhook"

        def send(self, text, link, actions):
            outbox.append((text, [a.data for a in actions]))

        def verify(self, headers, body):
            return headers.get("x-pigeon") == "coo"

        def parse(self, headers, body):
            return [Incoming(sender=e["from"], press=e.get("press"), text=e.get("text"), raw=e) for e in json.loads(body)]

        def reply(self, incoming, text):
            outbox.append(("reply", text))

    try:
        cfg = make_config(tmp_path, default_callbacks=["bird"], notifiers={
            "bird": {"kind": "carrier-pigeon", "bot_token_env": "TG_TOKEN", "chat_id": "nest", "approve": True}})
        with TestClient(create_app(cfg)) as client:
            svc = client.app.service
            task = pending(svc, operator)
            for _ in range(200):
                if outbox:
                    break
                time.sleep(0.01)
            assert outbox[0][1] == [f"a:{task.id}", f"r:{task.id}"] and "Approval needed" in outbox[0][0]
            body = json.dumps([{"from": "nest", "press": f"r:{task.id}"}])
            assert client.post("/bots/bird/webhook", content=body, headers={"x-pigeon": "squawk"}).status_code == 401
            assert client.post("/bots/bird/webhook", content=body, headers={"x-pigeon": "coo"}).status_code == 200
            assert svc.get(task.id).status is TaskStatus.REJECTED and outbox[-1] == ("reply", "Rejected.")
            assert client.post("/bots/nobody/webhook", content=b"[]").status_code == 404
    finally:
        bots.BOTS.pop("carrier-pigeon", None)


def test_notifications_reach_bots_and_webhooks(svc, http, operator):
    task = Task(node="n", status=TaskStatus.SUCCEEDED, requester="desk", summary="done",
                packet=DelegationPacket(agent="echo", instruction="x", callback=["hook", "tg", "discord", "missing"]))
    svc.notify.emit("task.finished", task)
    hook = http.sent("http://hook/x")[0]
    assert hook["headers"]["X-Fleet-Signature"] == "sha256=" + hmac.new(b"s3cret", hook["content"], hashlib.sha256).hexdigest()
    payload = json.loads(hook["content"])
    assert payload["task"]["summary"] == "done" and payload["link"] == f"http://10.0.0.1:8765/#/tasks/{task.id}/n"
    tg = http.sent("sendMessage")[0]["json"]
    assert "succeeded" in tg["text"] and "done" in tg["text"]
    assert tg["reply_markup"]["inline_keyboard"] == [[{"text": "Open", "url": payload["link"]}]]  # no decision buttons
    assert http.sent("discord.test")[0]["json"]["content"].endswith(payload["link"])

    # a failing notifier never affects the others
    def boom(*a, **k):
        raise httpx.ConnectError("down")

    svc.bots["tg"].send = boom
    http.calls.clear()
    svc.notify.emit("task.finished", task)
    assert len(http.sent("http://hook/x")) == 1 and len(http.sent("discord.test")) == 1


# ---------- Telegram ----------
def test_telegram_buttons_and_commands(svc, http, operator):
    svc.cfg.default_callbacks.append("tg")
    bot = svc.bots["tg"]
    task = pending(svc, operator)
    message = wait_calls(http, "sendMessage")[0]["json"]
    assert message["chat_id"] == "42" and message["reply_markup"]["inline_keyboard"][0] == [
        {"text": "Approve", "callback_data": f"a:{task.id}"}, {"text": "Reject", "callback_data": f"r:{task.id}"}]

    http.updates = [
        {"update_id": 5, "callback_query": {"id": "q1", "data": f"a:{task.id}", "from": {"id": 666},
                                            "message": {"message_id": 9, "chat": {"id": 666}}}},
        {"update_id": 6, "callback_query": {"id": "q2", "data": f"a:{task.id}", "from": {"id": 42},
                                            "message": {"message_id": 9, "chat": {"id": 42}}}},
        {"update_id": 7, "message": {"text": "pending", "from": {"id": 42}, "chat": {"id": 42}}},
        {"update_id": 8, "edited_message": {"text": "ignored"}}]
    http.calls.clear()
    assert bot.poll_once() == 3 and bot._offset == 9
    assert svc.get(task.id).approval.decided_by == "telegram:tg"
    answers = [c["json"]["text"] for c in http.sent("answerCallbackQuery")]
    assert answers == ["Not allowed.", "Approved."]
    assert len(http.sent("editMessageReplyMarkup")) == 1  # buttons are removed only for the real decision
    assert http.sent("sendMessage")[-1]["json"]["text"] == "Nothing is waiting for approval."
    assert http.sent("getUpdates")[0]["json"]["timeout"] == 25


def test_polling_starts_only_for_configured_bots(tmp_path, http, monkeypatch):
    started = []
    monkeypatch.setattr(bots.telegram.TelegramBot, "run", lambda self: started.append(self.name))
    cfg = make_config(tmp_path, notifiers={
        "quiet": {"kind": "telegram", "bot_token_env": "TG_TOKEN", "chat_id": "1"},  # approve is off
        "noisy": {"kind": "telegram", "bot_token_env": "TG_TOKEN", "chat_id": "1", "approve": True},
        "unset": {"kind": "telegram", "bot_token_env": "MISSING_ENV", "chat_id": "1", "approve": True},
        "line": {"kind": "line", "bot_token_env": "LINE_TOKEN", "chat_id": "U", "approve": True}})  # webhook, not polled
    svc = FleetService(cfg)
    try:
        assert [b.name for b in bots.start_polling(bots.attach(svc))] == ["noisy"]
        for _ in range(100):
            if started:
                break
            time.sleep(0.01)
        assert started == ["noisy"]
    finally:
        svc.store.close()


# ---------- LINE ----------
def line_signature(body: bytes) -> str:
    return base64.b64encode(hmac.new(b"line-secret", body, hashlib.sha256).digest()).decode()


def test_line_push_and_webhook(tmp_path, http, operator):
    cfg = make_config(tmp_path, notifiers=NOTIFIERS, default_callbacks=["line"])
    with TestClient(create_app(cfg)) as client:
        svc = client.app.service
        task = pending(svc, operator, "deploy 中文")
        push = wait_calls(http, "/message/push")[0]
        assert push["headers"]["Authorization"] == "Bearer line-access" and push["json"]["to"] == "Uowner"
        text, template = push["json"]["messages"]
        assert "deploy 中文" in text["text"] and template["template"]["type"] == "confirm"
        assert [a["data"] for a in template["template"]["actions"]] == [f"a:{task.id}", f"r:{task.id}"]

        def webhook(events, signature=None):
            body = json.dumps({"events": events}).encode()
            return client.post("/bots/line/webhook", content=body,
                               headers={"x-line-signature": signature or line_signature(body)})

        press = {"type": "postback", "replyToken": "rt1", "source": {"userId": "Uowner"}, "postback": {"data": f"a:{task.id}"}}
        assert webhook([press], signature="forged").status_code == 401
        assert svc.get(task.id).status is TaskStatus.PENDING_APPROVAL
        assert svc.store.list_audit(limit=1)[0].action == "bot.webhook_rejected"

        stranger = {**press, "source": {"userId": "Uother"}, "replyToken": "rt0"}
        assert webhook([stranger]).status_code == 200  # accepted from LINE, refused by the allow-list
        assert svc.get(task.id).status is TaskStatus.PENDING_APPROVAL

        assert webhook([press, {"type": "message", "replyToken": "rt2", "source": {"userId": "Uowner"},
                                "message": {"type": "text", "text": "pending"}},
                        {"type": "follow", "source": {"userId": "Uowner"}}]).status_code == 200
        assert svc.get(task.id).approval.decided_by == "line:line"
        replies = [(c["json"]["replyToken"], c["json"]["messages"][0]["text"]) for c in http.sent("/message/reply")]
        assert replies == [("rt0", "Not allowed."), ("rt1", "Approved."), ("rt2", "Nothing is waiting for approval.")]
        # a webhook addressed to a polling or send-only bot does not exist
        assert client.post("/bots/tg/webhook", content=b"{}").status_code == 404
        assert client.post("/bots/discord/webhook", content=b"{}").status_code == 404


def test_line_without_a_secret_rejects_everything(svc, monkeypatch):
    monkeypatch.delenv("LINE_SECRET")
    assert svc.bots["line"].verify({"x-line-signature": line_signature(b"{}")}, b"{}") is False


# ---------- Slack ----------
def slack_headers(body: bytes, stamp=None, secret=b"slack-secret"):
    stamp = str(int(stamp or time.time()))
    digest = hmac.new(secret, b"v0:" + stamp.encode() + b":" + body, hashlib.sha256).hexdigest()
    return {"x-slack-request-timestamp": stamp, "x-slack-signature": "v0=" + digest}


def test_slack_message_and_button_press(svc, http, operator):
    svc.cfg.default_callbacks.append("slack")
    bot = svc.bots["slack"]
    task = pending(svc, operator)
    post = wait_calls(http, "chat.postMessage")[0]
    assert post["headers"]["Authorization"] == "Bearer xoxb-1" and post["json"]["channel"] == "C1"
    buttons = post["json"]["blocks"][1]["elements"]
    assert [(b["action_id"], b.get("value")) for b in buttons] == [("a", f"a:{task.id}"), ("r", f"r:{task.id}"), ("open", None)]

    def press(user, value):
        payload = {"type": "block_actions", "user": {"id": user}, "response_url": "https://slack.test/respond",
                   "actions": [{"action_id": value[0], "value": value}]}
        body = urlencode({"payload": json.dumps(payload)}).encode()
        return bot.handle_webhook(slack_headers(body), body)

    assert press("Uintern", f"a:{task.id}") == (200, {"ok": True})  # the channel is C1, but only Uboss may decide
    assert svc.get(task.id).status is TaskStatus.PENDING_APPROVAL
    assert press("Uboss", f"r:{task.id}") == (200, {"ok": True})
    assert svc.get(task.id).status is TaskStatus.REJECTED
    assert [c["json"]["text"] for c in http.sent("slack.test/respond")] == ["Not allowed.", "Rejected."]

    body = urlencode({"payload": json.dumps({"type": "block_actions", "user": {"id": "Uboss"}, "actions": []})}).encode()
    assert bot.handle_webhook(slack_headers(body, stamp=time.time() - 3600), body)[0] == 401  # replayed
    assert bot.handle_webhook(slack_headers(body, secret=b"wrong"), body)[0] == 401
    assert bot.handle_webhook({}, body)[0] == 401
    assert bot.parse({}, b"token=x&command=/fleet") == [] and bot.parse({}, urlencode({"payload": '{"type":"view_submission"}'}).encode()) == []


def test_slack_reports_api_errors(svc, http, monkeypatch):
    def refused(url, **kw):
        return httpx.Response(200, json={"ok": False, "error": "channel_not_found"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(bots.slack.httpx, "post", refused)
    with pytest.raises(RuntimeError, match="channel_not_found"):
        svc.bots["slack"].send("hi", None, [])


# ---------- Discord ----------
def test_discord_is_send_only(svc, http, operator, monkeypatch):
    bot = svc.bots["discord"]
    assert bot.ready() and bot.receives is None
    bot.notify("approval.requested", pending(svc, operator), "http://link")
    sent = http.sent("discord.test")[0]["json"]["content"]
    assert "Approval needed" in sent and sent.endswith("http://link")  # a link instead of buttons
    bot.send("x" * 5000, None, [Action("Approve", "a:t")])
    assert len(http.sent("discord.test")[-1]["json"]["content"]) == 1900
    bot.cfg.url = None
    assert not bot.ready()
    monkeypatch.setenv("HOOK_SECRET", "https://discord.test/from-env")
    bot.cfg.secret_env = "HOOK_SECRET"
    assert bot.ready() and bot._url() == "https://discord.test/from-env"


# ---------- starting work from the chat ----------
def test_menu_do_run_and_status(tmp_path, http, monkeypatch):
    """The chat is also a way in: pick a whitelisted action or hand an agent some work,
    and be told when it finishes."""
    from conftest import PY

    cfg = make_config(tmp_path, notifiers=NOTIFIERS, agents={
        "echo": {"kind": "command", "argv": [PY, "-c", "import sys; print(sys.stdin.read().upper())"]},
        "action": {"kind": "action", "actions": {"gpu": [PY, "-c", "print('gpu idle')"], "sync": [PY, "-c", "print('synced')"],
                                                 "backup": [PY, "-c", "print('backed up')"]}}})
    svc = FleetService(cfg)
    svc.start()
    try:
        bot = bots.attach(svc)["tg"]
        say = lambda text: bot.dispatch(Incoming(sender="42", text=text))  # noqa: E731
        assert "echo (command)" in say("agents").text and "backup, gpu, sync" in say("agents").text

        menu = say("/menu")
        assert [(a.label, a.data) for a in menu.actions] == [("backup", "do:action:backup"), ("gpu", "do:action:gpu"), ("sync", "do:action:sync")]
        bot.handle(Incoming(sender="42", text="menu"))  # a menu is sent as a new message with buttons, two per row
        rows = http.sent("sendMessage")[-1]["json"]["reply_markup"]["inline_keyboard"]
        assert [[b["text"] for b in row] for row in rows] == [["backup", "gpu"], ["sync"]]

        started = bot.dispatch(Incoming(sender="42", press="do:action:gpu")).text
        task_id = started.split()[1].rstrip(".")
        assert started.startswith("Started t_") and "message you when it finishes" in started
        done = wait_calls(http, "sendMessage", n=2)[-1]["json"]["text"]  # the bot is told when the task ends
        assert "succeeded" in done and "gpu idle" in done
        task = svc.get(task_id)
        assert task.requester == "telegram:tg" and task.packet.callback == ["tg"]
        assert "succeeded" in say(f"status {task_id}").text and "gpu idle" in say(f"status {task_id}").text

        assert say("do sync").text.startswith("Started t_") and "No action named 'nope'" in say("do nope").text
        ran = say("run echo summarise the 會議 notes").text
        assert ran.startswith("Started t_")
        for _ in range(200):
            echoed = svc.get(ran.split()[1].rstrip("."))
            if echoed.status.value == "succeeded":
                break
            time.sleep(0.02)
        assert echoed.summary == "SUMMARISE THE 會議 NOTES"

        # policy still applies, and the bot cannot approve what it asked for
        waiting = say("run echo deploy the site").text
        assert "needs approval (rule 'risky')" in waiting
        assert "own task" in say(f"approve {waiting.split()[0]}").text
        assert "Refused by policy rule 'no-secrets'" in say("run echo print the secret").text
        assert "unknown agent" in say("run ghost do things").text
        for usage in ("run echo", "do", "status", "reject"):
            assert say(usage).text.startswith("Usage:"), usage
        assert bot.dispatch(Incoming(sender="666", press="do:action:gpu")).text == "Not allowed."  # the allow-list covers starting work too
        assert "no task" in say("status t_missing").text
    finally:
        svc.stop()


def test_line_menu_uses_quick_replies(svc, http):
    bot = svc.bots["line"]
    bot.send("Actions on desk", None, [Action(f"act{i}", f"do:action:act{i}") for i in range(5)])
    message = http.sent("/message/push")[-1]["json"]["messages"]
    assert len(message) == 1  # no confirm template: that one holds exactly two actions
    items = message[0]["quickReply"]["items"]
    assert [i["action"]["data"] for i in items] == [f"do:action:act{i}" for i in range(5)]


def test_a_command_is_one_method(svc):
    """Adding a chat command to a platform (or to all of them) is adding `cmd_<verb>`."""
    bot = svc.bots["tg"]
    type(bot).cmd_ping = lambda self, args: "pong " + " ".join(args)
    try:
        assert bot.dispatch(Incoming(sender="42", text="/ping a b")).text == "pong a b"
    finally:
        del type(bot).cmd_ping
