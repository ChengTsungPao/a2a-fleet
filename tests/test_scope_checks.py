"""Reads are refused by the subsystem itself, not by the entry point that calls it.

Called directly, without REST or MCP in front: a new entry point cannot forget
the check. (Fleet's task, log, usage and audit reads are covered the same way in
test_fix_identity.py::test_fleet_checks_scopes_itself.)
"""
import asyncio
import types

import pytest
from conftest import OPERATOR, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal


def lacking(scope_held):
    """A caller that holds only `scope_held`; any other scope is refused."""
    def require(scope):
        if scope != scope_held:
            raise PermissionError(f"lacks scope '{scope}'")
    return types.SimpleNamespace(name="x", role="custom", scopes={scope_held}, require=require)


def test_reads_are_refused_without_the_read_scope(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as c:
        app = c.app
        thread = c.post("/api/v1/ask", headers={"Authorization": f"Bearer {OPERATOR}"},
                        json={"message": "x", "agent": "echo", "wait_s": 0}).json()["thread_id"]
        no_read = lacking("run")
        calls = [lambda: app.conversations.get(thread, no_read),
                 lambda: app.conversations.list(no_read),
                 lambda: asyncio.run(app.conversations.wait_reply(thread, no_read, 0)),
                 lambda: app.fleet.node_info(no_read)]
        for call in calls:
            with pytest.raises(PermissionError, match="read"):
                call()
        assert app.conversations.get(thread, Principal("watcher", "viewer")).id == thread  # a viewer may read


def test_pairing_reads_are_admin_only(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as c:
        pairing, operator = c.app.pairing, Principal("desktop", "operator")
        with pytest.raises(PermissionError, match="admin"):
            pairing.status(operator)
        with pytest.raises(PermissionError, match="admin"):
            asyncio.run(pairing.discover(operator, ["127.0.0.1/32"], [9]))
        assert pairing.status(Principal("admin", "admin"))["open"] is False
