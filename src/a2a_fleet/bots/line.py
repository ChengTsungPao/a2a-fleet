"""LINE (Messaging API).

Sending needs only the channel access token. Receiving button presses and
text uses a webhook: LINE calls `POST /bots/<name>/webhook` on this node, so
the node must be reachable from the internet over HTTPS (the cloud hub, or a
tunnel). Without that, LINE still works for notifications.

Config:
    [notifiers.line]
    kind = "line"
    bot_token_env = "LINE_CHANNEL_ACCESS_TOKEN"
    secret_env = "LINE_CHANNEL_SECRET"      # verifies the webhook signature
    chat_id = "U1234..."                    # the LINE user (or group) to message
    approve = true
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
from collections import OrderedDict
from typing import Any, Mapping

import httpx

from . import Action, ChatBot, Incoming, register_bot

API = "https://api.line.me/v2/bot/message/"
TEXT_LIMIT = 4900  # LINE allows 5000 characters per text message
SEEN_EVENTS = 1000  # recent webhookEventIds remembered, so a repeated delivery is applied once


@register_bot("line")
class LineBot(ChatBot):
    receives = "webhook"

    def __init__(self, service, name, cfg):
        super().__init__(service, name, cfg)
        self._seen_events: OrderedDict[str, None] = OrderedDict()
        self._seen_lock = threading.Lock()

    def _first_delivery(self, event: dict[str, Any]) -> bool:
        """False for a redelivery or an event id seen recently (a replayed or repeated request)."""
        if (event.get("deliveryContext") or {}).get("isRedelivery"):
            return False
        event_id = event.get("webhookEventId")
        if not event_id:
            return True
        with self._seen_lock:
            if event_id in self._seen_events:
                return False
            self._seen_events[event_id] = None
            if len(self._seen_events) > SEEN_EVENTS:
                self._seen_events.popitem(last=False)
        return True

    def _post(self, method: str, payload: dict[str, Any]) -> None:
        r = httpx.post(API + method, json=payload, timeout=15,
                       headers={"Authorization": f"Bearer {self.secret(self.cfg.bot_token_env)}"})
        r.raise_for_status()

    def send(self, text: str, link: str | None, actions: list[Action]) -> None:
        messages: list[dict[str, Any]] = [{"type": "text", "text": (text + (f"\n\n{link}" if link else ""))[:TEXT_LIMIT]}]
        postback = [{"type": "postback", "label": a.label[:20], "data": a.data, "displayText": a.label} for a in actions]
        if len(actions) > 2:  # a menu: quick-reply chips under the message (up to 13)
            messages[0]["quickReply"] = {"items": [{"type": "action", "action": item} for item in postback[:13]]}
        elif actions:  # a "confirm" template holds exactly two actions: approve and reject
            messages.append({"type": "template", "altText": "Approve or reject this request", "template": {
                "type": "confirm", "text": "Decide this request",
                "actions": [{"type": "postback", "label": a.label, "data": a.data, "displayText": a.label}
                            for a in actions[:2]]}})
        self._post("push", {"to": self.cfg.chat_id, "messages": messages})

    def verify(self, headers: Mapping[str, str], body: bytes) -> bool:
        secret = self.secret(self.cfg.secret_env)
        if not secret:
            return False
        expected = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
        return hmac.compare_digest(expected, headers.get("x-line-signature", ""))

    def parse(self, headers: Mapping[str, str], body: bytes) -> list[Incoming]:
        events = []
        for event in json.loads(body).get("events", []):
            if not self._first_delivery(event):
                continue
            source = event.get("source", {})
            sender = source.get("userId") or source.get("groupId") or source.get("roomId") or ""
            if event.get("type") == "postback":
                events.append(Incoming(sender=sender, press=event.get("postback", {}).get("data", ""), raw=event))
            elif event.get("type") == "message" and event.get("message", {}).get("type") == "text":
                events.append(Incoming(sender=sender, text=event["message"]["text"], raw=event))
        return events

    def reply(self, incoming: Incoming, text: str) -> None:
        token = incoming.raw.get("replyToken")
        if token:
            self._post("reply", {"replyToken": token, "messages": [{"type": "text", "text": text[:TEXT_LIMIT]}]})
