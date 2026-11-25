"""MCP surface (Streamable HTTP at `/mcp`) for agent callers.

Tools are asynchronous by design: `start_task` returns at once and the caller
polls, so no call can hit the MCP tool timeout. Results are compact (summary +
session id); long logs stay on the executing node until asked for.

Approving a task is deliberately *not* an MCP tool: approval is a human action
performed in the web UI, the CLI or the REST API.
"""
from __future__ import annotations

import functools
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..auth import caller
from ..conversations import ConversationManager, ConversationSpec
from ..core.errors import FleetError
from ..models import DelegationPacket
from ..net.fleet import Fleet

INSTRUCTIONS = """\
Delegate work to coding agents running on the user's other machines.
Typical loop: list_nodes -> start_task -> wait_task (repeat while status is queued/running)
-> read `summary`. Use get_log only when the summary is not enough.
Status `pending_approval` means a human must approve the task; tell the user and keep waiting.
To continue an earlier remote conversation pass its `session_id` as `resume_session`.
Delegate multi-step work that needs judgement; the remote agent has its own context.
Use target_node "auto" (optionally with `requires` labels such as "gpu" or "cloud") to let the fleet choose.
To talk to an agent on another machine yourself, turn by turn, use ask_agent: it returns the
reply and a thread_id; pass the thread_id back to continue the same conversation with that agent.
For a discussion between several other agents (for example Claude on one machine and Codex on
another), use start_conversation, then get_conversation with `since_seq` to read new messages."""

MAX_WAIT_S = 50  # stay under common MCP client tool timeouts


def build_mcp(fleet: Fleet, conversations: ConversationManager) -> MCPServer:
    mcp = MCPServer("a2a-fleet", instructions=INSTRUCTIONS)

    def tool(fn):
        """Register a tool. A `FleetError` (not found, refused, quota, ...) reaches the
        agent as its message; the SDK would otherwise hide it like a crash."""
        @functools.wraps(fn)
        async def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except FleetError as e:
                raise ToolError(str(e)) from e
        return mcp.tool()(call)

    @tool
    async def list_nodes() -> list[dict[str, Any]]:
        """List the machines in the fleet, whether each is online, and the agents each can run."""
        return await fleet.nodes(caller())

    @tool
    async def start_task(
        instruction: str,
        target_node: str | None = None,
        agent: str = "claude",
        workdir: str | None = None,
        memory_ref: list[str] | None = None,
        resume_session: str | None = None,
        callback: list[str] | None = None,
        timeout_s: int | None = None,
        idempotency_key: str | None = None,
        requires: list[str] | None = None,
    ) -> dict[str, Any]:
        """Start a task on a node and return immediately with a task_id.

        instruction: what the remote agent should do (self-contained; it cannot see this conversation).
        target_node: node name from list_nodes; omit to run on the node serving this MCP endpoint;
            "auto" picks the least-loaded online node that has the agent and every label in `requires`.
        agent: agent name on that node (e.g. "claude", "codex").
        workdir: directory on the target node; must be inside that node's allowed_workdirs.
        memory_ref: mem://namespace/key references the remote agent loads as context.
        resume_session: session_id of an earlier task to continue that conversation.
        callback: notifier names (configured on the target node) to push to when finished.
        idempotency_key: repeat-safe key; the same key returns the existing task instead of a new one.
        """
        packet = DelegationPacket(
            target_node=target_node, agent=agent, instruction=instruction, workdir=workdir,
            memory_ref=memory_ref or [], resume_session=resume_session, callback=callback or [],
            timeout_s=timeout_s, idempotency_key=idempotency_key, requires=requires or [])
        return (await fleet.submit(packet, caller())).brief()

    @tool
    async def get_status(task_id: str, node: str | None = None) -> dict[str, Any]:
        """Current status of a task; includes summary and session_id once finished."""
        return (await fleet.get(task_id, node, caller())).brief()

    @tool
    async def wait_task(task_id: str, node: str | None = None, timeout_s: int = 45) -> dict[str, Any]:
        """Block up to timeout_s (max 50) for a task to finish, then return its status.

        If the status is still queued/running/pending_approval, call again.
        """
        return (await fleet.wait(task_id, node, caller(), min(max(timeout_s, 1), MAX_WAIT_S))).brief()

    @tool
    async def get_log(task_id: str, node: str | None = None, offset: int = -4000,
                      limit: int = 4000, stream: str = "stdout") -> dict[str, Any]:
        """Read part of a task's raw log. Negative offset reads from the end (default: last 4000 bytes).

        Pass the returned next_offset as offset to continue. stream is "stdout" or "stderr".
        """
        return (await fleet.log(task_id, node, caller(), offset, min(limit, 50_000), stream)).model_dump()

    @tool
    async def cancel_task(task_id: str, node: str | None = None) -> dict[str, Any]:
        """Cancel a queued or running task (kills the remote agent's process tree)."""
        return (await fleet.cancel(task_id, node, caller())).brief()

    @tool
    async def list_tasks(node: str | None = None, status: list[str] | None = None,
                         limit: int = 20) -> list[dict[str, Any]]:
        """Recent tasks on a node, newest first. Filter with status names such as "running"."""
        return [t.brief() for t in await fleet.list(node, caller(), status, min(limit, 100))]

    @tool
    async def list_sessions(node: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """Agent sessions run on a node, newest first: session_id, agent, first instruction (title),
        number of turns, last result, and whether a task in it is running. Pass a session_id as
        `resume_session` to start_task to continue it; a task for a session that is in use waits."""
        rows = [t for t in await fleet.threads(node, caller()) if t["session_id"]]
        return [{k: t[k] for k in ("session_id", "agent", "node", "title", "turns", "last_at", "last_status",
                                   "last_summary", "in_use")} for t in rows[:min(max(limit, 1), 100)]]

    @tool
    async def ask_agent(message: str, node: str | None = None, agent: str = "claude",
                        thread_id: str | None = None, workdir: str | None = None, wait_s: int = 45) -> dict[str, Any]:
        """Talk directly to an agent on another machine and get its reply.

        message: what you want to say or ask. On a new thread the other agent knows nothing about
            your conversation, so include the context it needs.
        node: node name from list_nodes ("auto" picks one; omit for the node serving this endpoint).
        agent: which agent there, e.g. "claude" or "codex".
        thread_id: pass the thread_id from an earlier reply to continue with the same agent, which
            then remembers the thread. node/agent/workdir are ignored when continuing.
        workdir: directory on that node for a new thread; must be inside its allowed_workdirs.

        Returns status "replied" with `reply`, or "working" / "needs_approval": then call get_reply.
        """
        p = caller()
        conv = conversations.ask(p, message, node, agent, thread_id, workdir, speaker="agent")
        return await conversations.wait_reply(conv.id, p, min(max(wait_s, 0), MAX_WAIT_S))

    @tool
    async def get_reply(thread_id: str, wait_s: int = 45) -> dict[str, Any]:
        """Wait up to wait_s (max 50) for the answer to the last ask_agent on this thread."""
        return await conversations.wait_reply(thread_id, caller(), min(max(wait_s, 0), MAX_WAIT_S))

    @tool
    async def list_conversations(limit: int = 20) -> list[dict[str, Any]]:
        """Recent rooms and direct lines hosted on this node, newest first, without their messages."""
        return [{"conversation_id": c.id, "kind": c.kind, "status": c.status, "topic": c.topic[:200],
                 "participants": [f"{p.name}={p.agent}@{p.node or c.host_node}" for p in c.participants],
                 "messages": len(c.messages)} for c in conversations.list(caller(), None, min(limit, 100))]

    @tool
    async def start_conversation(topic: str, participants: list[dict[str, Any]], max_turns: int = 6) -> dict[str, Any]:
        """Start a conversation between two or more agents and return its id at once.

        topic: the goal the agents should reach together.
        participants: 2-8 objects {"name", "agent", "node" (optional, or "auto"), "role" (optional),
            "workdir" (optional)}. They take turns in the given order.
        max_turns: total number of messages before the conversation ends by itself.
        """
        spec = ConversationSpec(topic=topic, participants=participants, max_turns=max_turns)
        return conversations.start(spec, caller()).brief()

    @tool
    async def get_conversation(conversation_id: str, since_seq: int = 0) -> dict[str, Any]:
        """Status of a conversation and its messages with seq greater than since_seq."""
        return conversations.get(conversation_id, caller()).brief(since_seq)

    @tool
    async def post_message(conversation_id: str, text: str, more_turns: int = 0) -> dict[str, Any]:
        """Add a message to a conversation as the caller. more_turns re-opens a finished conversation."""
        return conversations.post(conversation_id, text, caller(), more_turns).brief()

    @tool
    async def stop_conversation(conversation_id: str) -> dict[str, Any]:
        """Stop a running conversation and cancel the turn in flight."""
        return conversations.stop(conversation_id, caller()).brief()

    return mcp
