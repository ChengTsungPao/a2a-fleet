"""Chat bots: one template, one subclass per platform.

`ChatBot` holds everything that is the same on every platform:

- turning a fleet event into a message, with Approve / Reject actions;
- deciding who may act (an allow-list of sender ids);
- applying a decision as the principal `<kind>:<notifier name>`, so it is
  attributed in the audit log and the usual approval rules apply;
- a few text commands (`help`, `pending`, `approve <id>`, `reject <id>`).

A platform subclass only says how to talk to that platform:

    @register_bot("myplatform")
    class MyBot(ChatBot):
        receives = "webhook"            # or "poll", or None for send-only

        def send(self, text, link, actions): ...        # outbound message
        def verify(self, headers, body): ...            # webhook signature
        def parse(self, headers, body): ...             # webhook body -> [Incoming]
        def reply(self, incoming, text): ...            # answer a press or a command
        # a polling platform implements fetch() instead of verify() / parse()

Configured as a notifier: `[notifiers.<name>] kind = "<platform>"`.
"""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping

from ..auth import Principal
from ..config import NotifierConfig
from ..models import ApprovalDecision, Task, TaskStatus

if TYPE_CHECKING:
    from ..core.service import FleetService

log = logging.getLogger("a2a_fleet.bots")

APPROVE, REJECT = "a", "r"
HELP = "Commands: pending · approve <task id> · reject <task id> · help"


@dataclass(frozen=True)
class Action:
    """A button under a message. `data` comes back when it is pressed."""

    label: str
    data: str


@dataclass
class Incoming:
    """Something a person did in the chat: pressed a button, or typed text."""

    sender: str  # platform id of who did it (chat id, user id)
    text: str | None = None
    press: str | None = None  # the `data` of the pressed Action
    raw: Any = None  # the platform's own event, for reply()


def approval_actions(task_id: str) -> list[Action]:
    return [Action("Approve", f"{APPROVE}:{task_id}"), Action("Reject", f"{REJECT}:{task_id}")]


class ChatBot:
    kind = ""
    receives: Literal["poll", "webhook"] | None = None  # how button presses and text reach this node

    def __init__(self, service: "FleetService", name: str, cfg: NotifierConfig):
        self.service, self.name, self.cfg = service, name, cfg
        self.principal = Principal(f"{self.kind}:{name}", "admin")
        # Who may decide. Defaults to the chat the messages are sent to.
        self.allowed = {str(a) for a in (cfg.allow or ([cfg.chat_id] if cfg.chat_id else []))}
        self._stop = threading.Event()

    # ---- what a platform implements ----
    def send(self, text: str, link: str | None, actions: list[Action]) -> None:
        """Send one message to the configured chat."""
        raise NotImplementedError

    def reply(self, incoming: Incoming, text: str) -> None:
        """Answer a press or a command, in the way the platform expects."""
        raise NotImplementedError

    def fetch(self) -> list[Incoming]:
        """Polling platforms: return what happened since the last call."""
        raise NotImplementedError

    def verify(self, headers: Mapping[str, str], body: bytes) -> bool:
        """Webhook platforms: is this request really from the platform?"""
        raise NotImplementedError

    def parse(self, headers: Mapping[str, str], body: bytes) -> list[Incoming]:
        """Webhook platforms: turn a verified request body into events."""
        raise NotImplementedError

    # ---- shared behaviour ----
    def secret(self, env_name: str | None) -> str:
        return os.environ.get(env_name or "", "")

    def ready(self) -> bool:
        """Whether the credentials this bot needs are present."""
        return bool(self.secret(self.cfg.bot_token_env)) and bool(self.cfg.chat_id)

    def notify(self, event: str, task: Task, link: str | None) -> None:
        """A fleet event becomes a message; approval requests get buttons when enabled."""
        if event == "approval.requested":
            text = (f"Approval needed on {task.node}: {task.packet.agent} task from {task.requester}"
                    f"\n\n{task.packet.instruction[:1500]}\n\nTask {task.id}")
        else:
            detail = task.summary or task.error or ""
            text = f"[{task.node}] {task.packet.agent} task {task.status.value}" + (f"\n\n{detail[:1500]}" if detail else "")
        buttons = self.cfg.approve and event == "approval.requested" and self.receives is not None
        self.send(text, link, approval_actions(task.id) if buttons else [])

    def dispatch(self, incoming: Incoming) -> str:
        """Apply one incoming event and return the text to answer with."""
        if incoming.sender not in self.allowed:
            self.service.store.audit("system", "approval.refused", None, bot=self.name, sender=incoming.sender,
                                     reason="sender is not on this bot's allow-list")
            return "Not allowed."
        if incoming.press is not None:
            decision, _, task_id = incoming.press.partition(":")
            if decision not in (APPROVE, REJECT) or not task_id:
                return "That button is no longer valid."
            return self.decide(decision, task_id)
        return self.command(incoming.text or "")

    def decide(self, decision: str, task_id: str) -> str:
        try:
            self.service.decide(task_id, ApprovalDecision(
                decision="approve" if decision == APPROVE else "reject", reason=f"via {self.kind}"), self.principal)
        except Exception as e:  # already decided, expired, unknown task, own task
            return str(e)[:180]
        return "Approved." if decision == APPROVE else "Rejected."

    def command(self, text: str) -> str:
        words = text.strip().lstrip("/").split()
        verb = words[0].lower() if words else "help"
        if verb in ("approve", "reject") and len(words) == 2:
            return self.decide(APPROVE if verb == "approve" else REJECT, words[1])
        if verb == "pending":
            tasks = self.service.list([TaskStatus.PENDING_APPROVAL], limit=10)
            if not tasks:
                return "Nothing is waiting for approval."
            return "\n".join(f"{t.id}  {t.packet.agent} from {t.requester}: {t.packet.instruction[:60]}" for t in tasks)
        return HELP

    def handle(self, incoming: Incoming) -> None:
        text = self.dispatch(incoming)
        try:
            self.reply(incoming, text)
        except Exception as e:
            log.warning("%s bot %s could not reply: %s", self.kind, self.name, e)

    # ---- webhook platforms ----
    def handle_webhook(self, headers: Mapping[str, str], body: bytes) -> tuple[int, Any]:
        """Entry point for `POST /bots/<name>/webhook`. Returns (status, JSON body)."""
        if not self.verify(headers, body):
            self.service.store.audit("system", "bot.webhook_rejected", None, bot=self.name, reason="bad signature")
            return 401, {"detail": "bad signature"}
        for incoming in self.parse(headers, body):
            self.handle(incoming)
        return 200, {"ok": True}

    # ---- polling platforms ----
    def poll_once(self) -> int:
        events = self.fetch()
        for incoming in events:
            self.handle(incoming)
        return len(events)

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as e:
                log.warning("%s bot %s polling failed: %s", self.kind, self.name, e)
                self._stop.wait(10)

    def stop(self) -> None:
        self._stop.set()


BOTS: dict[str, type[ChatBot]] = {}


def register_bot(kind: str) -> Callable[[type[ChatBot]], type[ChatBot]]:
    def deco(cls: type[ChatBot]) -> type[ChatBot]:
        cls.kind = kind
        BOTS[kind] = cls
        return cls
    return deco


def build_bots(service: "FleetService") -> dict[str, ChatBot]:
    """One bot per notifier whose kind is a chat platform."""
    from . import discord, line, slack, telegram  # noqa: F401  (register the built-in platforms)

    return {name: BOTS[cfg.kind](service, name, cfg)
            for name, cfg in service.cfg.notifiers.items() if cfg.kind in BOTS}


def start_polling(bots: dict[str, ChatBot]) -> list[ChatBot]:
    """Start a thread for every polling bot that has approvals turned on."""
    started = []
    for name, bot in bots.items():
        if bot.receives != "poll" or not bot.cfg.approve:
            continue
        if not bot.ready():
            log.warning("bot %s: credentials are not set; it will not listen for button presses", name)
            continue
        threading.Thread(target=bot.run, name=f"bot-{name}", daemon=True).start()
        started.append(bot)
    return started
