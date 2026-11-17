"""The errors a request can end in, each with the HTTP status it answers.

Raise one of these for a failure the caller caused or can act on; the app turns
any of them into `{"detail": message}` with its `status`, and the MCP server
shows the message to the agent. Anything else that escapes is a bug: a 500.
"""
from __future__ import annotations


class FleetError(Exception):
    """Base class: a failure whose message is meant for the caller."""

    status = 500


class NotFound(FleetError):
    status = 404


class Conflict(FleetError):
    """The thing exists, but its current state does not allow this (already decided, still running)."""

    status = 409


class Refused(FleetError):
    """This node will not do it: a hard limit, a policy, a bad argument."""

    status = 422


PolicyError = Refused  # the name policy code and admission checks raise


class QuotaExceeded(Refused):
    """Refused for now: the caller used up its allowance; it frees up as the window moves."""

    status = 429


class NoCapacity(FleetError):
    """No node can take the work right now (none online with the agent and labels)."""

    status = 503
