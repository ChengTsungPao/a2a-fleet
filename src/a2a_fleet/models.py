"""Wire and storage models shared by REST, MCP, the CLI and the web UI."""
from __future__ import annotations

import re
import time
import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class TaskStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    REJECTED = "rejected"  # denied by policy or by an approver
    EXPIRED = "expired"  # approval never arrived
    INTERRUPTED = "interrupted"  # daemon restarted while running


TERMINAL = {
    TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.TIMED_OUT,
    TaskStatus.REJECTED, TaskStatus.EXPIRED, TaskStatus.INTERRUPTED,
}

_SESSION_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _as_list(v: Any) -> Any:
    if v is None:
        return []
    return [v] if isinstance(v, str) else v


class DelegationPacket(BaseModel):
    """What one agent (or a human) hands to another node.

    Only the instruction and *references* travel; the executing node pulls
    context itself via `memory_ref`, so conversations are never shipped around.
    """

    target_node: str | None = Field(None, description='Node to run on. Omit for this node; "auto" picks one.')
    requires: list[str] = Field(default_factory=list, description='Labels the node must have when target_node is "auto".')
    agent: str = Field("claude", description="Agent name configured on the target node.")
    instruction: str = Field(..., min_length=1, max_length=100_000)
    workdir: str | None = Field(None, description="Working directory on the target node.")
    memory_ref: list[str] = Field(default_factory=list, description="mem://namespace/key references.")
    resume_session: str | None = Field(None, description="Agent session id to continue.")
    callback: list[str] = Field(default_factory=list, description="Notifier names to call when done.")
    timeout_s: int | None = Field(None, ge=1, le=7 * 24 * 3600)
    idempotency_key: str | None = Field(None, max_length=200)
    labels: dict[str, str] = Field(default_factory=dict)

    _lists = field_validator("memory_ref", "callback", "requires", mode="before")(_as_list)

    @field_validator("resume_session")
    @classmethod
    def _safe_session(cls, v: str | None) -> str | None:
        if v is not None and not _SESSION_RE.match(v):
            raise ValueError("resume_session contains unsupported characters")
        return v


class Approval(BaseModel):
    decision: str  # "approve" | "reject"
    decided_by: str
    decided_at: float
    reason: str = ""


class Task(BaseModel):
    id: str = Field(default_factory=lambda: "t_" + uuid.uuid4().hex[:12])
    node: str
    status: TaskStatus
    packet: DelegationPacket
    workdir: str | None = None  # resolved absolute path
    requester: str
    created_at: float = Field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    exit_code: int | None = None
    summary: str | None = None
    session_id: str | None = None
    cost_usd: float | None = None  # model cost, when the agent reports one; what usage metering sums
    error: str | None = None
    policy_rule: str | None = None
    approval: Approval | None = None
    approval_expires_at: float | None = None
    meta: dict[str, Any] = Field(default_factory=dict)

    def brief(self) -> dict[str, Any]:
        """Compact view for agent callers: enough to decide, cheap in tokens."""
        d: dict[str, Any] = {
            "task_id": self.id, "node": self.node, "status": self.status.value,
            "agent": self.packet.agent,
        }
        for k in ("summary", "session_id", "error", "exit_code", "policy_rule"):
            if getattr(self, k) is not None:
                d[k] = getattr(self, k)
        if self.started_at:
            d["elapsed_s"] = round((self.finished_at or time.time()) - self.started_at, 1)
        return d


class ApprovalDecision(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    reason: str = Field("", max_length=2000)


class LogChunk(BaseModel):
    task_id: str
    stream: str
    offset: int
    next_offset: int
    eof: bool  # True when the task is finished and nothing more will be written
    text: str


class AuditEvent(BaseModel):
    seq: int
    ts: float
    actor: str
    action: str
    task_id: str | None
    detail: dict[str, Any]
    prev_hash: str
    hash: str
