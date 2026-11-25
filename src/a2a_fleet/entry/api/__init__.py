"""REST API. Thin: validation, auth scope, then core/ or net/. No business logic.

One module per area, each adding its routes to a shared router:

    tasks.py          identity, nodes, tasks, quick actions, usage, audit
    conversations.py  rooms and the direct line (`/ask`)
    pairing.py        pairing codes, peers, tokens for harnesses, discovery
    link.py           reverse link for nodes that only dial out
    settings.py       this computer: ZeroTier and the agent CLIs, installing them
    public.py         the few endpoints that take no bearer token

Task, usage and audit endpoints accept `?node=` so one node can front the
whole fleet. Conversations and pairing act on the node that receives the request.

To add an area: write `routes(r, ...)` in a new module and call it below.
"""
from __future__ import annotations

from fastapi import APIRouter

from ...conversations import ConversationManager
from ...net.fleet import Fleet
from ...net.pairing import PairingManager
from . import conversations, link, pairing, public, settings, tasks


def build_router(fleet: Fleet, conversation_manager: ConversationManager, pairing_manager: PairingManager) -> APIRouter:
    """Everything under /api/v1. Every request here has passed AuthMiddleware."""
    r = APIRouter(prefix="/api/v1")
    tasks.routes(r, fleet)
    conversations.routes(r, conversation_manager)
    pairing.routes(r, pairing_manager)
    link.routes(r, fleet)
    settings.routes(r, fleet)
    return r


def build_public_router(pairing_manager: PairingManager) -> APIRouter:
    """Endpoints outside /api/v1, which AuthMiddleware does not guard."""
    r = APIRouter()
    public.routes(r, pairing_manager)
    return r
