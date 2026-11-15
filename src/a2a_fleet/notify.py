"""Outbound notifications (push, not long-lived connections).

Phones drop background sockets when locked, so results and approval requests
are pushed. Notifier kinds are registered here; failures are logged and never
affect the task.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from typing import Any, Callable

import httpx

from .config import Config, NotifierConfig
from .models import Task

log = logging.getLogger("a2a_fleet.notify")

Notifier = Callable[[NotifierConfig, str, Task, str | None], None]
NOTIFIERS: dict[str, Notifier] = {}


def register_notifier(kind: str) -> Callable[[Notifier], Notifier]:
    def deco(fn: Notifier) -> Notifier:
        NOTIFIERS[kind] = fn
        return fn
    return deco


def _headline(event: str, task: Task) -> str:
    if event == "approval.requested":
        return f"Approval needed on {task.node}: {task.packet.agent} task from {task.requester}"
    return f"[{task.node}] {task.packet.agent} task {task.status.value}"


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


@register_notifier("telegram")
def _telegram(cfg: NotifierConfig, event: str, task: Task, link: str | None) -> None:
    token = os.environ.get(cfg.bot_token_env or "")
    if not token or not cfg.chat_id:
        raise RuntimeError("telegram notifier needs bot_token_env (set) and chat_id")
    text = _headline(event, task)
    detail = task.packet.instruction if event == "approval.requested" else (task.summary or task.error or "")
    if detail:
        text += "\n\n" + detail[:1500]
    payload: dict[str, Any] = {"chat_id": cfg.chat_id, "text": text}
    if link:
        payload["reply_markup"] = {"inline_keyboard": [[{"text": "Open", "url": link}]]}
    httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=15).raise_for_status()


class NotificationHub:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def emit(self, event: str, task: Task) -> None:
        names = list(dict.fromkeys([*self.cfg.default_callbacks, *task.packet.callback]))
        link = f"{self.cfg.public_url.rstrip('/')}/#/tasks/{task.id}" if self.cfg.public_url else None
        for name in names:
            ncfg = self.cfg.notifiers.get(name)
            if ncfg is None or event not in ncfg.events or ncfg.kind not in NOTIFIERS:
                continue
            try:
                NOTIFIERS[ncfg.kind](ncfg, event, task, link)
            except Exception as e:  # a broken notifier must not fail the task
                log.warning("notifier %s failed: %s", name, e)
