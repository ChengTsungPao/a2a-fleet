"""Who speaks next, and what each participant is told.

A strategy is a function from the conversation to the next participant;
register a new one with `@register_strategy("name")` and select it per
conversation with `strategy = "name"`.
"""
from __future__ import annotations

from typing import Callable

from .model import DIRECT, MAX_TRANSCRIPT, Conversation, Message, Participant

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
