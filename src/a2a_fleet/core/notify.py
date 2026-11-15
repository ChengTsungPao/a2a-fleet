"""Outbound notifications (push, not long-lived connections).

Phones drop background sockets when locked, so results and approval requests
are pushed. A notifier is either a chat bot (see bots/: Telegram, LINE, Slack,
Discord) or a plain function registered here (webhook). Failures are logged
and never affect the task.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from typing import TYPE_CHECKING, Callable

import httpx

from ..config import Config, NotifierConfig
from ..models import Task

if TYPE_CHECKING:
    from ..bots import ChatBot

log = logging.getLogger("a2a_fleet.core.notify")

Notifier = Callable[[NotifierConfig, str, Task, str | None], None]
NOTIFIERS: dict[str, Notifier] = {}


def register_notifier(kind: str) -> Callable[[Notifier], Notifier]:
    def deco(fn: Notifier) -> Notifier:
        NOTIFIERS[kind] = fn
        return fn
    return deco


@register_notifier("webhook")
def _webhook(cfg: NotifierConfig, event: str, task: Task, link: str | None) -> None:
    """POST JSON signed with HMAC-SHA256 so receivers can reject forged callbacks."""
    body = json.dumps({"event": event, "ts": time.time(), "link": link, "task": task.brief()},
                      ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json", "X-Fleet-Event": event}
    secret = os.environ.get(cfg.secret_env or "")
    if secret:
        headers["X-Fleet-Signature"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    httpx.post(cfg.url or "", content=body, headers=headers, timeout=15).raise_for_status()


class NotificationHub:
    def __init__(self, cfg: Config, bots: dict[str, "ChatBot"] | None = None):
        self.cfg, self.bots = cfg, bots or {}

    def emit(self, event: str, task: Task) -> None:
        names = list(dict.fromkeys([*self.cfg.default_callbacks, *task.packet.callback]))
        link = f"{self.cfg.public_url.rstrip('/')}/#/tasks/{task.id}/{task.node}" if self.cfg.public_url else None
        for name in names:
            ncfg = self.cfg.notifiers.get(name)
            if ncfg is None or event not in ncfg.events:
                continue
            try:
                if name in self.bots:
                    self.bots[name].notify(event, task, link)
                elif ncfg.kind in NOTIFIERS:
                    NOTIFIERS[ncfg.kind](ncfg, event, task, link)
            except Exception as e:  # a broken notifier must not fail the task
                log.warning("notifier %s failed: %s", name, e)
