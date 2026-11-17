"""Chat bots: one template, one subclass per platform.

`ChatBot` holds everything that is the same on every platform:

- turning a fleet event into a message, with Approve / Reject actions;
- deciding who may act (an allow-list of sender ids);
- applying a decision as the principal `<kind>:<notifier name>`, so it is
  attributed in the audit log and the usual approval rules apply;
- text commands, one method each (`cmd_<verb>`): approvals (`pending`,
  `approve <id>`, `reject <id>`) and starting work (`menu`, `do <action>`,
  `run <agent> <instruction>`, `status <id>`, `agents`).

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

Bots sit above core: they call the service, and core does not know them. The
app attaches them to a node with `setup(ctx)`, like any plugin (plugins.py).
"""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ..auth import Principal
from ..config import NotifierConfig
from ..models import ApprovalDecision, DelegationPacket, Task, TaskStatus

if TYPE_CHECKING:
    from ..core.service import FleetService
    from ..plugins import PluginContext

log = logging.getLogger("a2a_fleet.bots")

APPROVE, REJECT, DO = "a", "r", "do"  # what a button carries back: "<kind>:<argument>"
MAX_MENU = 12  # buttons in one menu (LINE allows 13 quick replies)
HELP = ("Commands: menu · do <action> · run <agent> <instruction> · status <task id> · agents · "
        "pending · approve <task id> · reject <task id>")


@dataclass(frozen=True)
class Action:
    """A button under a message. `data` comes back when it is pressed."""

    label: str
    data: str


@dataclass
class Incoming:
    """Something a person did in the chat: pressed a button, or typed text."""

    sender: str  # platform id of the person who did it (user id), checked against the allow-list
    text: str | None = None
    press: str | None = None  # the `data` of the pressed Action
    raw: Any = None  # the platform's own event, for reply()


@dataclass
class Reply:
    """What the bot answers: text, and optionally buttons (sent as a new message)."""

    text: str
    actions: list[Action] = field(default_factory=list)


def _reply(value: "Reply | str") -> Reply:
    return value if isinstance(value, Reply) else Reply(value)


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

    def dispatch(self, incoming: Incoming) -> Reply:
        """Apply one incoming event and return what to answer."""
        if incoming.sender not in self.allowed:
            self.service.store.audit("system", "approval.refused", None, bot=self.name, sender=incoming.sender,
                                     reason="sender is not on this bot's allow-list")
            return Reply("Not allowed.")
        if incoming.press is not None:
            return _reply(self.pressed(incoming.press))
        return _reply(self.command(incoming.text or ""))

    def pressed(self, data: str) -> Reply | str:
        """A button came back. `data` is what the Action carried: "<kind>:<argument>"."""
        kind, _, argument = data.partition(":")
        if kind in (APPROVE, REJECT) and argument:
            return self.decide(kind, argument)
        if kind == DO and argument:
            agent, _, name = argument.partition(":")
            return self.start(agent, name)
        return "That button is no longer valid."

    def command(self, text: str) -> Reply | str:
        """Typed text. `/verb args...` runs the method `cmd_<verb>`; add a command by adding a method."""
        words = text.strip().lstrip("/").split()
        handler = getattr(self, f"cmd_{words[0].lower()}", None) if words else None
        return handler(words[1:]) if handler else HELP

    # ---- commands ----
    def cmd_help(self, args: list[str]) -> str:
        return HELP

    def cmd_pending(self, args: list[str]) -> str:
        tasks = self.service.list([TaskStatus.PENDING_APPROVAL], limit=10)
        if not tasks:
            return "Nothing is waiting for approval."
        return "\n".join(f"{t.id}  {t.packet.agent} from {t.requester}: {t.packet.instruction[:60]}" for t in tasks)

    def cmd_approve(self, args: list[str]) -> str:
        return self.decide(APPROVE, args[0]) if len(args) == 1 else "Usage: approve <task id>"

    def cmd_reject(self, args: list[str]) -> str:
        return self.decide(REJECT, args[0]) if len(args) == 1 else "Usage: reject <task id>"

    def cmd_agents(self, args: list[str]) -> str:
        lines = [f"{name} ({a.cfg.kind})" + ("" if a.available() else ", not installed")
                 + (": " + ", ".join(sorted(a.cfg.actions)) if a.cfg.actions else "")
                 for name, a in self.service.adapters.items()]
        return "\n".join(lines) or "No agents are configured on this node."

    def cmd_menu(self, args: list[str]) -> Reply | str:
        """One button per whitelisted action on this node."""
        actions = [Action(name, f"{DO}:{agent}:{name}") for agent, a in self.service.adapters.items()
                   for name in sorted(a.cfg.actions)]
        if not actions:
            return "No one-tap actions are configured on this node (see [agents.<name>.actions])."
        return Reply(f"Actions on {self.service.cfg.node_name}", actions[:MAX_MENU])

    def cmd_do(self, args: list[str]) -> str:
        """`do <action>`: run a whitelisted action by name."""
        if len(args) != 1:
            return "Usage: do <action>"
        owner = next((agent for agent, a in self.service.adapters.items() if args[0] in a.cfg.actions), None)
        return self.start(owner, args[0]) if owner else f"No action named '{args[0]}'. Try: menu"

    def cmd_run(self, args: list[str]) -> str:
        """`run <agent> <instruction...>`: delegate work to an agent on this node."""
        if len(args) < 2:
            return "Usage: run <agent> <what it should do>"
        return self.start(args[0], " ".join(args[1:]))

    def cmd_status(self, args: list[str]) -> str:
        if len(args) != 1:
            return "Usage: status <task id>"
        try:
            t = self.service.get(args[0])
        except Exception as e:
            return str(e)[:180]
        return f"{t.id}: {t.status.value}" + (f"\n\n{(t.summary or t.error or '')[:1500]}" if t.summary or t.error else "")

    # ---- actions shared by buttons and commands ----
    def decide(self, decision: str, task_id: str) -> str:
        try:
            self.service.decide(task_id, ApprovalDecision(
                decision="approve" if decision == APPROVE else "reject", reason=f"via {self.kind}"), self.principal)
        except Exception as e:  # already decided, expired, unknown task, own task
            return str(e)[:180]
        return "Approved." if decision == APPROVE else "Rejected."

    def start(self, agent: str, instruction: str) -> str:
        """Start a task on this node as this bot, and ask to be told when it ends.

        It goes through the same policy as any other request. A task that needs
        approval must be approved somewhere else: the bot asked for it, so the
        bot cannot also approve it.
        """
        try:
            task = self.service.submit(
                DelegationPacket(agent=agent, instruction=instruction, callback=[self.name]), self.principal)
        except Exception as e:  # unknown agent, directory not allowed, bad action name
            return str(e)[:180]
        if task.status is TaskStatus.PENDING_APPROVAL:
            return f"{task.id} needs approval (rule '{task.policy_rule}'). Approve it in the web UI or the CLI."
        if task.status is TaskStatus.REJECTED:
            return f"Refused by policy rule '{task.policy_rule}'."
        return f"Started {task.id}. I will message you when it finishes."

    def handle(self, incoming: Incoming) -> None:
        reply = self.dispatch(incoming)
        try:
            if reply.actions:  # a menu is a new message with buttons, not an answer to the old one
                self.send(reply.text, None, reply.actions)
            else:
                self.reply(incoming, reply.text)
        except Exception as e:
            log.warning("%s bot %s could not reply: %s", self.kind, self.name, e)

    # ---- webhook platforms ----
    def handle_webhook(self, headers: Mapping[str, str], body: bytes) -> tuple[int, Any]:
        """Entry point for `POST /bots/<name>/webhook`. Returns (status, JSON body)."""
        if not self.verify(headers, body):
            self.service.store.audit("system", "bot.webhook_rejected", None, bot=self.name, reason="bad signature")
            return 401, {"detail": "bad signature"}
        for incoming in self.parse(headers, body):
            self._handle_one(incoming)
        return 200, {"ok": True}

    # ---- polling platforms ----
    def poll_once(self) -> int:
        events = self.fetch()
        for incoming in events:
            self._handle_one(incoming)
        return len(events)

    def _handle_one(self, incoming: Incoming) -> None:
        """One event of a batch: a failure is logged and the rest of the batch still runs."""
        try:
            self.handle(incoming)
        except Exception:
            log.exception("%s bot %s could not handle an event from %s", self.kind, self.name, incoming.sender)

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


def attach(service: "FleetService") -> dict[str, ChatBot]:
    """Build one bot per notifier whose kind is a chat platform and connect it
    to the service, so it gets that notifier's events."""
    from . import discord, line, slack, telegram  # noqa: F401  (register the built-in platforms)

    bots = {name: BOTS[cfg.kind](service, name, cfg)
            for name, cfg in service.cfg.notifiers.items() if cfg.kind in BOTS}
    for name, bot in bots.items():
        service.notify.add(name, bot.notify)
    return bots


def build_router(bots: dict[str, ChatBot]) -> APIRouter:
    """`POST /bots/<name>/webhook`. It takes no bearer token (the auth middleware
    guards only /api/ and /mcp): the platform's signature, checked by the bot, is the proof."""
    r = APIRouter()

    @r.post("/bots/{name}/webhook")
    async def bot_webhook(name: str, request: Request) -> JSONResponse:
        bot = bots.get(name)
        if bot is None or bot.receives != "webhook":
            return JSONResponse({"detail": "no such bot"}, status_code=404)
        headers = {k.lower(): v for k, v in request.headers.items()}
        # The bot answers the platform over HTTP while handling the event, so keep it off the event loop.
        status, body = await run_in_threadpool(bot.handle_webhook, headers, await request.body())
        return JSONResponse(body, status_code=status)

    return r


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


def setup(ctx: "PluginContext") -> None:
    """Attach the configured bots to the node, serve their webhooks, and run them for as long as it runs."""
    bots = attach(ctx.service)
    ctx.add_router(build_router(bots))

    def stop() -> None:
        for bot in bots.values():
            bot.stop()

    ctx.on_startup(lambda: start_polling(bots))
    ctx.on_shutdown(stop)
