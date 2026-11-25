"""The orchestrator: starts conversations, takes messages, and runs the turn loop."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ..auth import Principal, originator
from ..core.errors import Conflict, NotFound, Refused
from ..models import TERMINAL, DelegationPacket, Task, TaskStatus
from ..net.fleet import Fleet
from ..net.transports import PeerError
from .model import (
    ACTIVE,
    DIRECT,
    MAX_RETRIES,
    OUTSIDE_SPEAKERS,
    Conversation,
    ConversationSpec,
    ConversationStatus,
    Message,
    Participant,
    is_outside,
)
from .turns import STRATEGIES, build_prompt

log = logging.getLogger("a2a_fleet.conversations")


class ConversationManager:
    def __init__(self, fleet: Fleet):
        self.fleet = fleet
        self.store = fleet.local.store
        self._drivers: dict[str, asyncio.Task] = {}
        self.poll_interval = 1.0  # how often a running turn is checked
        self.retry_delay = 2.0  # first wait before retrying an unreachable node; doubles up to a minute

    # ---- persistence ----
    def _save(self, c: Conversation) -> None:
        self.store.save_conversation(c.id, c.status, c.created_at, c.model_dump_json())

    def _load(self, conv_id: str) -> Conversation:
        data = self.store.get_conversation(conv_id)
        if data is None:
            raise NotFound(f"no conversation '{conv_id}' on node '{self.fleet.cfg.node_name}'")
        return Conversation.model_validate_json(data)

    def _list(self, status: str | None = None, limit: int = 50) -> list[Conversation]:
        return [Conversation.model_validate_json(d)
                for d in self.store.list_conversations(status, min(max(limit, 1), 200))]

    # ---- reads: the scope is checked here, so no entry point can forget it ----
    def get(self, conv_id: str, caller: Principal) -> Conversation:
        caller.require("read")
        return self._load(conv_id)

    def list(self, caller: Principal, status: str | None = None, limit: int = 50) -> list[Conversation]:
        caller.require("read")
        return self._list(status, limit)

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
            raise Refused(f"speaker must be one of {OUTSIDE_SPEAKERS}")
        conv = self._load(conv_id)
        self._require_owner(conv, caller)
        conv.messages.append(Message(seq=len(conv.messages) + 1, ts=time.time(),
                                     author=f"{speaker}:{caller.name}", text=text))
        if more_turns > 0:
            # counted from where the conversation stands now, never shrinking a larger limit
            conv.max_turns = max(conv.max_turns, conv.turn + more_turns)
            if conv.status != ACTIVE:
                # A stopped or failed conversation may have a turn task that ended unfinished
                # (cancelled, failed); a new attempt number gives the retried turn a new
                # idempotency key instead of finding that task again.
                conv.attempt += conv.status != ConversationStatus.COMPLETED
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
            conv = self._load(thread_id)
            self._require_owner(conv, caller)
            if conv.kind != DIRECT:
                raise Refused(f"'{thread_id}' is a room, not a direct line; use post_message")
            if conv.status == ACTIVE:
                raise Conflict("the previous message is still being answered; collect the reply first")
        else:
            conv = Conversation(
                host_node=self.fleet.cfg.node_name, kind=DIRECT, status=ConversationStatus.COMPLETED,
                reason="waiting for a message", topic=f"Direct line to {agent} on {node or self.fleet.cfg.node_name}",
                participants=[Participant(name=agent, node=node, agent=agent, workdir=workdir)],
                max_turns=0, strategy="round_robin", stop_token="",
                requester=caller.name, requester_role=caller.role)
            self._save(conv)
            self.store.audit(caller.name, "conversation.started", None, conversation=conv.id, kind=DIRECT,
                             participants=[f"{agent}@{node or conv.host_node}"])
        return self.post(conv.id, message, caller, more_turns=1, speaker=speaker)

    async def wait_reply(self, thread_id: str, caller: Principal, wait_s: float) -> dict[str, Any]:
        """Wait (briefly) for the answer on a direct line.

        status: replied | working | needs_approval | failed. `working` and
        `needs_approval` mean: call again."""
        caller.require("read")
        deadline = time.monotonic() + wait_s
        while True:
            conv = self._load(thread_id)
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
        elif last is not None and not is_outside(last.author) and conv.status == ConversationStatus.COMPLETED:
            out.update(status="replied", reply=last.text, task_id=last.task_id)
        else:
            out.update(status="failed", detail=conv.reason)
        return out

    @staticmethod
    def _require_owner(conv: Conversation, caller: Principal) -> None:
        """Turns run as the requester, so only the requester (or an admin) may add to them."""
        if originator(conv.requester) != originator(caller.name) and "admin" not in caller.scopes:
            raise PermissionError("only the requester or an admin can post to this conversation")

    def stop(self, conv_id: str, caller: Principal) -> Conversation:
        caller.require("run")
        conv = self._load(conv_id)
        if conv.requester != caller.name and "admin" not in caller.scopes:
            raise PermissionError("only the requester or an admin can stop this conversation")
        if conv.status != ACTIVE:
            raise Conflict(f"conversation is already '{conv.status}'")
        self._end(conv, ConversationStatus.STOPPED, f"stopped by {caller.name}")
        return conv

    def resume_all(self) -> None:
        """After a restart, pick up every conversation that was still running."""
        for conv in self._list(ACTIVE, 200):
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

    def _end(self, conv: Conversation, status: ConversationStatus, reason: str) -> None:
        conv.status, conv.reason, conv.finished_at, conv.current = status, reason, time.time(), None
        self._save(conv)
        self.store.audit("system", "conversation.finished", None, conversation=conv.id,
                         status=status, reason=reason, turns=conv.turn)

    async def _run(self, conv_id: str) -> None:
        try:
            while True:
                conv = self._load(conv_id)
                if conv.status != ACTIVE:
                    return
                if conv.turn >= conv.max_turns:
                    return self._end(conv, ConversationStatus.COMPLETED, "reached the turn limit")
                await self._turn(conv)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("conversation %s failed", conv_id)
            self._end(self._load(conv_id), ConversationStatus.FAILED, f"{type(e).__name__}: {e}")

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

        if p.node == "auto":
            # Choose the machine once and remember it before submitting: a restart must
            # resubmit this turn (same idempotency key) to the same node, not run it twice
            # elsewhere, and later turns stay there so the agent session can be resumed.
            p.node = await self.fleet.place(packet, caller)
            packet = packet.model_copy(update={"target_node": p.node})
            fresh = self._load(conv.id)
            next(x for x in fresh.participants if x.name == p.name).node = p.node
            self._save(fresh)

        task = await self._submit_when_reachable(conv, p, packet, caller)
        if task is None:
            return
        node = task.node
        self._set_current(conv.id, {"participant": p.name, "node": node, "task_id": task.id, "state": task.status.value})

        task = await self._follow(conv.id, task, node, caller)
        if task is None:
            return
        self._record(self._load(conv.id), p, task, node, delivered)  # reload: a human may have posted meanwhile

    def _set_current(self, conv_id: str, current: dict[str, Any] | None) -> None:
        """Update only the "turn in flight" marker, on a freshly loaded copy.

        A conversation object held across an await is stale: a person may have
        posted a message or extended the turns meanwhile, and saving the old
        object would erase that. Load, change one field, save, with no await
        in between.
        """
        conv = self._load(conv_id)
        if conv.status != ACTIVE:
            return  # ended meanwhile; nothing is in flight any more
        conv.current = current
        self._save(conv)

    async def _submit_when_reachable(self, conv: Conversation, p: Participant, packet: DelegationPacket,
                                     caller: Principal) -> Task | None:
        """Start the turn's task. A node that is offline is waited for, not treated as failure.
        Returns None when the conversation ended while waiting."""
        deadline, delay = time.time() + self.fleet.cfg.conversation_node_wait_s, self.retry_delay
        while True:
            try:
                return await self.fleet.submit(packet, caller)
            except PeerError as e:
                if e.status != 502 or time.time() > deadline:
                    fresh = self._load(conv.id)  # `conv` is stale: messages may have been posted meanwhile
                    if fresh.status == ACTIVE:
                        self._end(fresh, ConversationStatus.FAILED, f"{p.name}: {e.detail}")
                    return None
                self._set_current(conv.id, {"participant": p.name, "node": p.node, "state": "waiting_for_node",
                                            "detail": e.detail})
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
                if self._load(conv.id).status != ACTIVE:
                    return None

    async def _follow(self, conv_id: str, task: Task, node: str, caller: Principal) -> Task | None:
        """Poll the task to its end, mirroring its state into the conversation.
        Returns None (after cancelling the task) when a human stopped the conversation."""
        while task.status not in TERMINAL:
            await asyncio.sleep(self.poll_interval)
            if self._load(conv_id).status != ACTIVE:
                return await self._abandon(task, node, caller)
            try:
                task = await self.fleet.get(task.id, node, caller)
            except PeerError as e:
                if e.status >= 500:
                    continue  # unreachable for now; the task keeps running on its node
                conv = self._load(conv_id)  # 401/403/404: asking again will not help
                if conv.status == ACTIVE:
                    self._end(conv, ConversationStatus.FAILED, f"lost track of task {task.id} on {node}: {e.detail}"[:500])
                return None
            # Reload after the await: a stop or a new message may have arrived meanwhile.
            conv = self._load(conv_id)
            if conv.status != ACTIVE:
                return await self._abandon(task, node, caller)
            if conv.current and conv.current.get("state") != task.status.value:
                self._set_current(conv_id, {**conv.current, "state": task.status.value})
        return task

    async def _abandon(self, task: Task, node: str, caller: Principal) -> None:
        """The conversation ended mid-turn: do not leave the agent running."""
        try:
            await self.fleet.cancel(task.id, node, caller)
        except Exception as e:  # the conversation still ends; say what may be left running
            log.warning("could not cancel task %s on %s after its conversation ended: %s", task.id, node, e)

    def _record(self, conv: Conversation, p: Participant, task: Task, node: str, delivered: int) -> None:
        """Turn a finished task into the participant's message, or end the conversation."""
        if conv.status != ACTIVE:
            return
        if task.status is TaskStatus.INTERRUPTED and conv.attempt < MAX_RETRIES:
            conv.attempt += 1  # the node restarted mid-turn: run the turn again
            conv.current = None
            return self._save(conv)
        if task.status is not TaskStatus.SUCCEEDED:
            return self._end(conv, ConversationStatus.FAILED, f"{p.name}'s turn ended as {task.status}: "
                                                                f"{task.error or task.summary or ''}"[:500])
        text = (task.summary or "").strip()
        me = next(x for x in conv.participants if x.name == p.name)
        me.session_id, me.node = task.session_id or me.session_id, p.node
        me.seen = delivered
        conv.messages.append(Message(seq=len(conv.messages) + 1, ts=time.time(), author=p.name,
                                     text=text, task_id=task.id, node=node))
        conv.turn += 1
        conv.current = None
        self._save(conv)
        if conv.stop_token and conv.stop_token in text:
            self._end(conv, ConversationStatus.COMPLETED, f"{p.name} marked the goal as done")
