"""Slack.

Sending uses a bot token (`chat.postMessage`). Button presses arrive at
`POST /bots/<name>/webhook` (set it as the app's Interactivity Request URL),
so the node must be reachable from the internet over HTTPS.

Config:
    [notifiers.slack]
    kind = "slack"
    bot_token_env = "SLACK_BOT_TOKEN"
    secret_env = "SLACK_SIGNING_SECRET"
    chat_id = "C0123..."            # channel to post in
    allow = ["U0123..."]            # Slack user ids who may decide
    approve = true
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Mapping
from urllib.parse import parse_qs

import httpx

from . import Action, ChatBot, Incoming, register_bot

MAX_SKEW_S = 300  # reject replayed requests older than five minutes


@register_bot("slack")
class SlackBot(ChatBot):
    receives = "webhook"

    def send(self, text: str, link: str | None, actions: list[Action]) -> None:
        blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "plain_text", "text": text[:2900]}}]
        buttons = [{"type": "button", "text": {"type": "plain_text", "text": a.label}, "value": a.data,
                    "action_id": a.data.split(":")[0]} for a in actions]
        if link:
            buttons.append({"type": "button", "text": {"type": "plain_text", "text": "Open"}, "url": link, "action_id": "open"})
        if buttons:
            blocks.append({"type": "actions", "elements": buttons})
        r = httpx.post("https://slack.com/api/chat.postMessage", timeout=15,
                       headers={"Authorization": f"Bearer {self.secret(self.cfg.bot_token_env)}"},
                       json={"channel": self.cfg.chat_id, "text": text[:2900], "blocks": blocks})
        r.raise_for_status()
        if not r.json().get("ok", False):
            raise RuntimeError(f"slack refused the message: {r.json().get('error')}")

    def verify(self, headers: Mapping[str, str], body: bytes) -> bool:
        secret, stamp = self.secret(self.cfg.secret_env), headers.get("x-slack-request-timestamp", "")
        if not secret or not stamp.isdigit() or abs(time.time() - int(stamp)) > MAX_SKEW_S:
            return False
        expected = "v0=" + hmac.new(secret.encode(), b"v0:" + stamp.encode() + b":" + body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, headers.get("x-slack-signature", ""))

    def parse(self, headers: Mapping[str, str], body: bytes) -> list[Incoming]:
        form = parse_qs(body.decode("utf-8"))
        if "payload" not in form:
            return []
        payload = json.loads(form["payload"][0])
        if payload.get("type") != "block_actions":
            return []
        sender = payload.get("user", {}).get("id", "")
        return [Incoming(sender=sender, press=a.get("value", ""), raw=payload)
                for a in payload.get("actions", []) if a.get("action_id") != "open"]

    def reply(self, incoming: Incoming, text: str) -> None:
        url = incoming.raw.get("response_url")
        if url:
            httpx.post(url, json={"text": text, "replace_original": False}, timeout=15).raise_for_status()
