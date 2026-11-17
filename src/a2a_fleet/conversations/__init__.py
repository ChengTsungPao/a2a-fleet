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

Layout:
    model.py     what a conversation is (participants, messages, the record)
    turns.py     who speaks next (strategies) and what they are told (prompts)
    manager.py   the orchestrator: start, post, ask, stop, and the turn loop
"""
from .manager import ConversationManager
from .model import (
    ACTIVE,
    DIRECT,
    ROOM,
    Conversation,
    ConversationSpec,
    ConversationStatus,
    Message,
    Participant,
    ParticipantSpec,
    is_outside,
)
from .turns import STRATEGIES, build_prompt, register_strategy

__all__ = [
    "ACTIVE", "DIRECT", "ROOM", "STRATEGIES", "Conversation", "ConversationManager", "ConversationSpec",
    "ConversationStatus",
    "Message", "Participant", "ParticipantSpec", "build_prompt", "is_outside", "register_strategy",
]
