"""Plugins: a module named in the config extends a node, through the real app.

Importing a plugin registers its kinds; its `setup(ctx)`, if it has one,
attaches it to the running node (see a2a_fleet/plugins.py).
"""
import sys
import time
from contextlib import contextmanager

from conftest import OPERATOR, VIEWER, H, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.core.notify import NOTIFIERS

ATTACHING = '''
from fastapi import APIRouter

from a2a_fleet.auth import caller
from a2a_fleet.core.policy import PolicyError

events = []


def setup(ctx):
    limit = ctx.settings["max_words"]

    def short_instructions_only(packet, who):
        if len(packet.instruction.split()) > limit:
            raise PolicyError(f"more than {limit} words")

    ctx.service.admission_checks.append(short_instructions_only)

    router = APIRouter(prefix="/api/v1/demo")

    @router.get("/hello")
    async def hello():
        caller().require("read")
        return {"greeting": ctx.settings["greeting"], "node": ctx.cfg.node_name,
                "same_node": ctx.fleet.local is ctx.service, "rooms": len(ctx.conversations.list(caller()))}

    ctx.add_router(router)
    ctx.on_startup(lambda: events.append("started"))

    async def stopped():  # a hook may be async
        events.append("stopped")

    ctx.on_shutdown(stopped)
    ctx.on_shutdown(lambda: events.append("stopping"))
'''

KINDS_ONLY = '''
from a2a_fleet.core.notify import register_notifier

seen = []


@register_notifier("recorder")
def record(cfg, event, task, link):
    seen.append((event, task.packet.instruction))
'''


@contextmanager
def plugin(tmp_path, name, source):
    """A throwaway plugin module on sys.path, gone again afterwards."""
    (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        yield
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop(name, None)


def test_setup_attaches_a_plugin_to_the_running_node(tmp_path):
    with plugin(tmp_path, "attaching_plugin", ATTACHING):
        cfg = make_config(tmp_path, plugins=["attaching_plugin"],
                          plugin_settings={"attaching_plugin": {"greeting": "hi", "max_words": 2}})
        with TestClient(create_app(cfg)) as c:
            events = sys.modules["attaching_plugin"].events
            assert events == ["started"]  # the startup hook ran with the node
            # its route is served, behind the node's token check, and reads its own settings
            assert c.get("/api/v1/demo/hello").status_code == 401
            assert c.get("/api/v1/demo/hello", headers=H(VIEWER)).json() == {
                "greeting": "hi", "node": "test-node", "same_node": True, "rooms": 0}
            # its admission check refuses like a built-in rule: 422, and on record
            body = {"agent": "echo", "instruction": "far too many words"}
            refused = c.post("/api/v1/tasks", headers=H(OPERATOR), json=body)
            assert refused.status_code == 422 and refused.json()["detail"] == "more than 2 words"
            assert c.post("/api/v1/tasks", headers=H(OPERATOR), json={**body, "instruction": "two words"}).status_code == 201
        assert events == ["started", "stopping", "stopped"]  # shutdown hooks: last registered first


def test_a_plugin_without_setup_only_registers_its_kinds(tmp_path):
    """Importing is the whole integration, as before; a plain notifier needs no chat bot."""
    with plugin(tmp_path, "kinds_only_plugin", KINDS_ONLY):
        cfg = make_config(tmp_path, plugins=["kinds_only_plugin"], default_callbacks=["rec"],
                          notifiers={"rec": {"kind": "recorder"}},
                          plugin_settings={"kinds_only_plugin": {"unused": True}})  # settings nobody reads are fine
        try:
            with TestClient(create_app(cfg)) as c:
                body = {"agent": "echo", "instruction": "deploy it"}  # needs approval, which notifies
                assert c.post("/api/v1/tasks", headers=H(OPERATOR), json=body).status_code == 201
                seen = sys.modules["kinds_only_plugin"].seen
                for _ in range(200):  # notifications are sent from a background thread
                    if seen:
                        break
                    time.sleep(0.01)
                assert seen == [("approval.requested", "deploy it")]
        finally:
            NOTIFIERS.pop("recorder", None)


def test_plugin_settings_load_from_toml(tmp_path):
    from a2a_fleet.config import load_config

    (tmp_path / "fleet.toml").write_text('''
node_name = "n"
plugins = ["my_pkg.my_plugin"]

[plugin_settings."my_pkg.my_plugin"]
key = "value"
limit = 3
''', encoding="utf-8")
    cfg = load_config(tmp_path / "fleet.toml")
    assert cfg.plugin_settings == {"my_pkg.my_plugin": {"key": "value", "limit": 3}}
