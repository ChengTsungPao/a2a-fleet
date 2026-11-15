"""Conversations: several agents, possibly on different machines and different
harnesses (Claude Code, Codex, a local model), talking to each other.

A conversation is a list of participants and a transcript. The orchestrator
on the hosting node gives each participant its turn by starting an ordinary
task on that participant's node, so every turn passes the same policy,
approval and audit path as any other delegation. Each participant keeps its
own agent session and is sent only the messages it has not seen.

Two shapes share this machinery:

- a *room*: two or more agents take turns towards a goal;
- a *direct line*: one remote agent answers messages from an outside speaker,
  which is how an interactive harness (Claude Code, Codex, Antigravity, ...)
  in one terminal talks to a harness on another machine (`ask`).

State lives in SQLite after every step, and each turn carries an idempotency
key, so a restarted node resumes a conversation without repeating a turn and
a participant whose node is offline is simply waited for. That is the
"suspend, run on the edge, resume" hand-off, without holding a process open.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, Callable

from pydantic import BaseModel, Field, model_validator

from ..auth import Principal
from ..models import TERMINAL, DelegationPacket, TaskStatus
from ..net.fleet import Fleet
from ..net.transports import PeerError
from .service import Conflict, NotFound

log = logging.getLogger("a2a_fleet.core.conversations")

ACTIVE = "running"
MAX_TRANSCRIPT = 40  # messages replayed to a participant without a session
MAX_RETRIES = 3  # times a turn is re-run after its node restarted mid-turn
ROOM, DIRECT = "room", "direct"
# Speakers who are not participants: a person in the UI, or an interactive harness.
OUTSIDE_SPEAKERS = ("human", "agent")


def is_outside(author: str) -> bool:
    return author.split(":", 1)[0] in OUTSIDE_SPEAKERS and ":" in author


class ParticipantSpec(BaseModel):
    name: str = Field(..., min_length=1, max_length=40, pattern=r"^[\w .-]+$")
    node: str | None = Field(None, description='Node name, "auto", or omit for the hosting node.')
    agent: str = "claude"
    role: str = Field("", max_length=2000, description="What this participant is responsible for.")
    workdir: str | None = None
    requires: list[str] = []


class Participant(ParticipantSpec):
    session_id: str | None = None
    seen: int = 0  # transcript length when this participant last took a turn


class Message(BaseModel):
    seq: int
    ts: float
    author: str  # participant name, or "human:<token>" / "agent:<token>" for an outside speaker
    text: str
    task_id: str | None = None
    node: str | None = None


class ConversationSpec(BaseModel):
    topic: str = Field(..., min_length=1, max_length=20_000)
    participants: list[ParticipantSpec] = Field(..., min_length=2, max_length=8)
    max_turns: int = Field(6, ge=1, le=100)
    strategy: str = "round_robin"
    stop_token: str = "[[DONE]]"
    turn_timeout_s: int | None = Field(None, ge=1, le=24 * 3600)
    labels: dict[str, str] = {}

    @model_validator(mode="after")
    def _check(self) -> "ConversationSpec":
        names = [p.name for p in self.participants]
        if len(set(names)) != len(names):
            raise ValueError("participant names must be unique")
        if self.strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy '{self.strategy}' (known: {sorted(STRATEGIES)})")
        return self


class Conversation(BaseModel):
    id: str = Field(default_factory=lambda: "c_" + uuid.uuid4().hex[:12])
    host_node: str
    kind: str = ROOM  # room | direct
    status: str = ACTIVE  # running | completed | stopped | failed
    reason: str | None = None  # why it ended
    topic: str
    participants: list[Participant]
    max_turns: int
    strategy: str
    stop_token: str
    turn_timeout_s: int | None = None
    labels: dict[str, str] = {}
    turn: int = 0
    attempt: int = 0  # bumped when a failed conversation is re-opened, so the turn is retried
    messages: list[Message] = []
    current: dict[str, Any] | None = None  # the turn in flight: participant, node, task_id, state
    requester: str
    requester_role: str
    created_at: float = Field(default_factory=time.time)
    finished_at: float | None = None

    def brief(self, since_seq: int = 0) -> dict[str, Any]:
        return {"conversation_id": self.id, "kind": self.kind, "status": self.status, "reason": self.reason,
                "turn": self.turn, "max_turns": self.max_turns, "current": self.current,
                "messages": [{"seq": m.seq, "author": m.author, "text": m.text}
                             for m in self.messages if m.seq > since_seq]}


# ---- turn strategies: who speaks next ----
Strategy = Callable[[Conversation], Participant]
STRATEGIES: dict[str, Strategy] = {}


def register_strategy(name: str) -> Callable[[Strategy], Strategy]:
    def deco(fn: Strategy) -> Strategy:
        STRATEGIES[name] = fn
        return fn
    return deco


@register_strategy("round_robin")
def _round_robin(conv: Conversation) -> Participant:
    return conv.participants[conv.turn % len(conv.participants)]


def build_prompt(conv: Conversation, p: Participant) -> str:
    def render(msgs: list[Message]) -> str:
        return "\n\n".join(f"[{m.author}]\n{m.text}" for m in msgs)

    if p.session_id:  # the agent remembers; send only what is new to it
        fresh = [m for m in conv.messages[p.seen:] if m.author != p.name]
        return ("New messages in the conversation since your last turn:\n\n"
                f"{render(fresh) or '(none)'}\n\nReply with your next message as \"{p.name}\".")
    if conv.kind == DIRECT:
        return (
            f"You are \"{p.name}\" ({p.agent}), working on the machine \"{p.node or conv.host_node}\". "
            "Someone on another machine (an AI agent in its own terminal, or a person) is talking to you "
            "directly through a2a-fleet. Answer the messages below. You may use your tools in your working "
            "directory when that helps. Your reply is sent back to them as written, so make it complete "
            "and self-contained."
            f"\n\nMessages:\n\n{render(conv.messages[-MAX_TRANSCRIPT:])}")
    others = "\n".join(f"- {o.name} ({o.agent}" + (f" on {o.node}" if o.node else "") + ")"
                       + (f": {o.role}" if o.role else "") for o in conv.participants if o.name != p.name)
    history = render(conv.messages[-MAX_TRANSCRIPT:])
    return (
        f"You are \"{p.name}\", one participant in a conversation between AI agents working together."
        + (f"\nYour role: {p.role}" if p.role else "")
        + f"\n\nOther participants:\n{others}"
        f"\n\nGoal of the conversation:\n{conv.topic}"
        "\n\nHow this works: each participant speaks in turn. Your reply becomes your message to the "
        "others, so write it for them: concrete, building on what was said, without repeating it. "
        "You may use your tools in your working directory when that helps. "
        f"When the goal is fully achieved and nothing remains to do, end your message with {conv.stop_token}"
        + (f"\n\nConversation so far:\n\n{history}\n\nReply with your next message."
           if history else "\n\nYou speak first."))


class ConversationManager:
    def __init__(self, fleet: Fleet):
        self.fleet = fleet
        self.store = fleet.local.store
        self._drivers: dict[str, asyncio.Task] = {}
        self.poll_interval = 1.0

    # ---- persistence ----
    def _save(self, c: Conversation) -> None:
        self.store.save_conversation(c.id, c.status, c.created_at, c.model_dump_json())

    def get(self, conv_id: str) -> Conversation:
        data = self.store.get_conversation(conv_id)
        if data is None:
            raise NotFound(f"no conversation '{conv_id}' on node '{self.fleet.cfg.node_name}'")
        return Conversation.model_validate_json(data)

    def list(self, status: str | None = None, limit: int = 50) -> list[Conversation]:
        return [Conversation.model_validate_json(d)
                for d in self.store.list_conversations(status, min(max(limit, 1), 200))]

    # ---- commands ----
    def start(self, spec: ConversationSpec, caller: Principal) -> Conversation:
        caller.require("run")
        conv = Conversation(
            host_node=self.fleet.cfg.node_name, topic=spec.topic, max_turns=spec.max_turns,
            strategy=spec.strategy, stop_token=spec.stop_token, turn_timeout_s=spec.turn_timeout_s,
            labels=spec.labels, participants=[Participant(**p.model_dump()) for p in spec.participants],
            requester=caller.name, requester_role=caller.role)
        self._save(conv)
        self.store.audit(caller.name, "conversation.started", None, conversation=conv.id,
                         participants=[f"{p.name}={p.agent}@{p.node or conv.host_node}" for p in conv.participants],
                         max_turns=conv.max_turns)
        self._drive(conv.id)
        return conv

    def post(self, conv_id: str, text: str, caller: Principal, more_turns: int = 0,
             speaker: str = "human") -> Conversation:
        """An outside speaker adds a message. `more_turns` re-opens a finished conversation."""
        caller.require("run")
        if speaker not in OUTSIDE_SPEAKERS:
            raise ValueError(f"speaker must be one of {OUTSIDE_SPEAKERS}")
        conv = self.get(conv_id)
        conv.messages.append(Message(seq=len(conv.messages) + 1, ts=time.time(),
                                     author=f"{speaker}:{caller.name}", text=text))
        if more_turns > 0:
            conv.max_turns = conv.turn + more_turns  # counted from where the conversation stands now
            if conv.status != ACTIVE:
                conv.attempt += conv.status == "failed"
                conv.status, conv.reason, conv.finished_at = ACTIVE, None, None
        self._save(conv)
        self.store.audit(caller.name, "conversation.message", None, conversation=conv.id, more_turns=more_turns)
        if conv.status == ACTIVE:
            self._drive(conv.id)
        return conv

    # ---- direct line: one harness talks to another ----
    def ask(self, caller: Principal, message: str, node: str | None = None, agent: str = "claude",
            thread_id: str | None = None, workdir: str | None = None, speaker: str = "agent") -> Conversation:
        """Send one message to a remote agent. Without `thread_id` a new direct line is
        opened; with it, the same agent session continues. Returns at once; the
        reply is collected with `wait_reply`."""
        caller.require("run")
        if thread_id:
            conv = self.get(thread_id)
            if conv.kind != DIRECT:
                raise ValueError(f"'{thread_id}' is a room, not a direct line; use post_message")
            if conv.status == ACTIVE:
                raise Conflict("the previous message is still being answered; collect the reply first")
        else:
            conv = Conversation(
                host_node=self.fleet.cfg.node_name, kind=DIRECT, status="completed",
                reason="waiting for a message", topic=f"Direct line to {agent} on {node or self.fleet.cfg.node_name}",
                participants=[Participant(name=agent, node=node, agent=agent, workdir=workdir)],
                max_turns=0, strategy="round_robin", stop_token="",
                requester=caller.name, requester_role=caller.role)
            self._save(conv)
            self.store.audit(caller.name, "conversation.started", None, conversation=conv.id, kind=DIRECT,
                             participants=[f"{agent}@{node or conv.host_node}"])
        return self.post(conv.id, message, caller, more_turns=1, speaker=speaker)

    async def wait_reply(self, thread_id: str, wait_s: float) -> dict[str, Any]:
        """Wait (briefly) for the answer on a direct line.

        status: replied | working | needs_approval | failed. `working` and
        `needs_approval` mean: call again."""
        deadline = time.monotonic() + wait_s
        while True:
            conv = self.get(thread_id)
            if conv.status != ACTIVE or time.monotonic() >= deadline:
                break
            await asyncio.sleep(min(self.poll_interval, 0.5))
        last = conv.messages[-1] if conv.messages else None
        out: dict[str, Any] = {"thread_id": conv.id, "agent": conv.participants[0].agent,
                               "node": conv.participants[0].node or conv.host_node}
        if conv.status == ACTIVE:
            state = (conv.current or {}).get("state")
            out["status"] = "needs_approval" if state == "pending_approval" else "working"
            out["detail"] = conv.current
        elif last is not None and not is_outside(last.author) and conv.status == "completed":
            out.update(status="replied", reply=last.text, task_id=last.task_id)
        else:
            out.update(status="failed", detail=conv.reason)
        return out

    def stop(self, conv_id: str, caller: Principal) -> Conversation:
        caller.require("run")
        conv = self.get(conv_id)
        if conv.requester != caller.name and "admin" not in caller.scopes:
            raise PermissionError("only the requester or an admin can stop this conversation")
        if conv.status != ACTIVE:
            raise Conflict(f"conversation is already '{conv.status}'")
        self._end(conv, "stopped", f"stopped by {caller.name}")
        return conv

    def resume_all(self) -> None:
        """After a restart, pick up every conversation that was still running."""
        for conv in self.list(ACTIVE, 200):
            self._drive(conv.id)

    async def aclose(self) -> None:
        for t in list(self._drivers.values()):
            t.cancel()

    # ---- orchestration ----
    def _drive(self, conv_id: str) -> None:
        if conv_id in self._drivers and not self._drivers[conv_id].done():
            return
        task = asyncio.get_running_loop().create_task(self._run(conv_id))
        self._drivers[conv_id] = task

        def forget(done: asyncio.Task) -> None:
            if self._drivers.get(conv_id) is done:
                del self._drivers[conv_id]

        task.add_done_callback(forget)

    def _end(self, conv: Conversation, status: str, reason: str) -> None:
        conv.status, conv.reason, conv.finished_at, conv.current = status, reason, time.time(), None
        self._save(conv)
        self.store.audit("system", "conversation.finished", None, conversation=conv.id,
                         status=status, reason=reason, turns=conv.turn)

    async def _run(self, conv_id: str) -> None:
        try:
            while True:
                conv = self.get(conv_id)
                if conv.status != ACTIVE:
                    return
                if conv.turn >= conv.max_turns:
                    return self._end(conv, "completed", "reached the turn limit")
                await self._turn(conv)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("conversation %s failed", conv_id)
            self._end(self.get(conv_id), "failed", f"{type(e).__name__}: {e}")

    async def _turn(self, conv: Conversation) -> None:
        """One participant speaks: start its task, follow it, add the reply to the transcript."""
        p = STRATEGIES[conv.strategy](conv)
        caller = Principal(conv.requester, conv.requester_role)
        delivered = len(conv.messages)
        packet = DelegationPacket(
            target_node=p.node, agent=p.agent, instruction=build_prompt(conv, p), workdir=p.workdir,
            requires=p.requires, resume_session=p.session_id, timeout_s=conv.turn_timeout_s,
            idempotency_key=f"{conv.id}:{conv.turn}:{conv.attempt}",
            labels={**conv.labels, "conversation": conv.id, "participant": p.name})

        task = await self._submit_when_reachable(conv, p, packet, caller)
        if task is None:
            return
        node = task["node"]
        if p.node == "auto":
            p.node = node  # stay on the chosen machine so the agent session can be resumed
        self._set_current(conv.id, {"participant": p.name, "node": node, "task_id": task["id"], "state": task["status"]})

        task = await self._follow(conv.id, task, node, caller)
        if task is None:
            return
        self._record(self.get(conv.id), p, task, node, delivered)  # reload: a human may have posted meanwhile

    def _set_current(self, conv_id: str, current: dict[str, Any] | None) -> None:
        """Update only the "turn in flight" marker, on a freshly loaded copy.

        A conversation object held across an await is stale: a person may have
        posted a message or extended the turns meanwhile, and saving the old
        object would erase that. Load, change one field, save, with no await
        in between.
        """
        conv = self.get(conv_id)
        conv.current = current
        self._save(conv)

    async def _submit_when_reachable(self, conv: Conversation, p: Participant, packet: DelegationPacket,
                                     caller: Principal) -> dict[str, Any] | None:
        """Start the turn's task. A node that is offline is waited for, not treated as failure.
        Returns None when the conversation ended while waiting."""
        deadline, delay = time.time() + self.fleet.cfg.conversation_node_wait_s, 2.0
        while True:
            try:
                return await self.fleet.submit(packet, caller)
            except PeerError as e:
                if e.status != 502 or time.time() > deadline:
                    self._end(conv, "failed", f"{p.name}: {e.detail}")
                    return None
                self._set_current(conv.id, {"participant": p.name, "node": p.node, "state": "waiting_for_node",
                                            "detail": e.detail})
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
                if self.get(conv.id).status != ACTIVE:
                    return None

    async def _follow(self, conv_id: str, task: dict[str, Any], node: str, caller: Principal) -> dict[str, Any] | None:
        """Poll the task to its end, mirroring its state into the conversation.
        Returns None (after cancelling the task) when a human stopped the conversation."""
        while TaskStatus(task["status"]) not in TERMINAL:
            await asyncio.sleep(self.poll_interval)
            conv = self.get(conv_id)
            if conv.status != ACTIVE:
                try:
                    await self.fleet.cancel(task["id"], node, caller)  # do not leave the agent running
                except Exception:
                    pass
                return None
            try:
                task = await self.fleet.get(task["id"], node, caller)
            except PeerError:
                continue  # transient; the task keeps running on its node
            if conv.current and conv.current.get("state") != task["status"]:
                conv.current["state"] = task["status"]
                self._save(conv)
        return task

    def _record(self, conv: Conversation, p: Participant, task: dict[str, Any], node: str, delivered: int) -> None:
        """Turn a finished task into the participant's message, or end the conversation."""
        if conv.status != ACTIVE:
            return
        if task["status"] == TaskStatus.INTERRUPTED.value and conv.attempt < MAX_RETRIES:
            conv.attempt += 1  # the node restarted mid-turn: run the turn again
            conv.current = None
            return self._save(conv)
        if task["status"] != TaskStatus.SUCCEEDED.value:
            return self._end(conv, "failed", f"{p.name}'s turn ended as {task['status']}: "
                                             f"{task.get('error') or task.get('summary') or ''}"[:500])
        text = (task.get("summary") or "").strip()
        me = next(x for x in conv.participants if x.name == p.name)
        me.session_id, me.node = task.get("session_id") or me.session_id, p.node
        me.seen = delivered
        conv.messages.append(Message(seq=len(conv.messages) + 1, ts=time.time(), author=p.name,
                                     text=text, task_id=task["id"], node=node))
        conv.turn += 1
        conv.current = None
        self._save(conv)
        if conv.stop_token and conv.stop_token in text:
            self._end(conv, "completed", f"{p.name} marked the goal as done")
