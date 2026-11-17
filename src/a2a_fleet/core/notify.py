"""Outbound notifications (push, not long-lived connections).

Phones drop background sockets when locked, so results and approval requests
are pushed. A notifier is either a plain function registered here by kind
(webhook), or something handed to the hub under a notifier's name with `add`
(the chat bots in bots/ arrive that way). Failures are logged and never affect
the task.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from typing import Callable

import httpx

from ..config import Config, NotifierConfig
from ..models import Task

log = logging.getLogger("a2a_fleet.core.notify")

Notifier = Callable[[NotifierConfig, str, Task, str | None], None]
Notify = Callable[[str, Task, str | None], None]  # (event, task, link)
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
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._added: dict[str, Notify] = {}

    def add(self, name: str, notify: Notify) -> None:
        """Deliver the events of `[notifiers.<name>]` by calling `notify`."""
        self._added[name] = notify

    def emit(self, event: str, task: Task) -> None:
        names = list(dict.fromkeys([*self.cfg.default_callbacks, *task.packet.callback]))
        link = f"{self.cfg.public_url.rstrip('/')}/#/tasks/{task.id}/{task.node}" if self.cfg.public_url else None
        for name in names:
            ncfg = self.cfg.notifiers.get(name)
            if ncfg is None or event not in ncfg.events:
                continue
            try:
                if name in self._added:
                    self._added[name](event, task, link)
                elif ncfg.kind in NOTIFIERS:
                    NOTIFIERS[ncfg.kind](ncfg, event, task, link)
            except Exception as e:  # a broken notifier must not fail the task
                log.warning("notifier %s failed: %s", name, e)
