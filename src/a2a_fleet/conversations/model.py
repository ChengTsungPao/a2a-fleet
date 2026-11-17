"""What a conversation is: its participants, its messages, and the stored record."""
from __future__ import annotations

import time
import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class ConversationStatus(StrEnum):
    """Stored as these strings, so existing databases load unchanged."""

    RUNNING = "running"
    COMPLETED = "completed"  # reached its goal or turn limit; a direct line waiting for its next message
    STOPPED = "stopped"  # a person stopped it
    FAILED = "failed"


ACTIVE = ConversationStatus.RUNNING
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
        from .turns import STRATEGIES  # late: strategies are functions over this model

        if self.strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy '{self.strategy}' (known: {sorted(STRATEGIES)})")
        return self


class Conversation(BaseModel):
    id: str = Field(default_factory=lambda: "c_" + uuid.uuid4().hex[:12])
    host_node: str
    kind: str = ROOM  # room | direct
    status: ConversationStatus = ACTIVE
    reason: str | None = None  # why it ended
    topic: str
    participants: list[Participant]
    max_turns: int
    strategy: str
    stop_token: str
    turn_timeout_s: int | None = None
    labels: dict[str, str] = {}
    turn: int = 0
    attempt: int = 0  # bumped when a stopped or failed conversation is re-opened, so the turn is retried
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
