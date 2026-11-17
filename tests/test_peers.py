"""Two nodes in one process: node A forwards to node B through a transport."""
import asyncio
import time

import pytest
from conftest import ADMIN, OPERATOR, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal, hash_token
from a2a_fleet.config import TokenConfig
from a2a_fleet.core.service import FleetService
from a2a_fleet.net.fleet import Fleet
from a2a_fleet.net.transports import PeerError, PeerTransport, register_transport

PEER_TOKEN = "tok-a-on-b"


@pytest.fixture
def pair(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    cfg_b = make_config(tmp_path / "b", node_name="node-b", labels=["gpu"])
    cfg_b.auth.tokens.append(TokenConfig(
        name="node-a", role="operator", token_sha256=hash_token(PEER_TOKEN), forwarder=True))
    with TestClient(create_app(cfg_b)) as client_b:

        @register_transport("inproc")
        class InProc(PeerTransport):  # stands in for the network; also shows a custom transport
            async def request(self, caller, method, path, params=None, json=None):
                r = client_b.request(method, "/api/v1" + path, json=json,
                                     params={k: v for k, v in (params or {}).items() if v is not None},
                                     headers={"Authorization": f"Bearer {PEER_TOKEN}",
                                              "X-Fleet-On-Behalf-Of": caller})
                if r.status_code >= 400:
                    raise PeerError(r.status_code, r.json().get("detail", ""))
                return r.json()

        cfg_a = make_config(tmp_path / "a", node_name="node-a", peers=[
            {"name": "node-b", "url": "http://unused", "token_env": "X", "transport": "inproc"}])
        with TestClient(create_app(cfg_a)) as client_a:
            yield client_a, client_b


def H(t):
    return {"Authorization": f"Bearer {t}"}


def test_delegation_is_forwarded_and_attributed(pair):
    a, _ = pair
    names = [n["name"] for n in a.get("/api/v1/nodes", headers=H(OPERATOR)).json()]
    assert names == ["node-a", "node-b"]
    r = a.post("/api/v1/tasks", headers=H(OPERATOR),
               json={"target_node": "node-b", "agent": "echo", "instruction": "remote"})
    assert r.status_code == 201
    task = r.json()
    assert task["node"] == "node-b" and task["requester"] == "node-a>desktop"
    end = time.time() + 20
    while task["status"] in ("queued", "running") and time.time() < end:
        time.sleep(0.05)
        task = a.get(f"/api/v1/tasks/{task['id']}", params={"node": "node-b"}, headers=H(OPERATOR)).json()
    assert task["status"] == "succeeded" and task["summary"] == "REMOTE"
    log = a.get(f"/api/v1/tasks/{task['id']}/log", params={"node": "node-b"}, headers=H(OPERATOR)).json()
    assert "REMOTE" in log["text"]
    assert a.get(f"/api/v1/tasks/{task['id']}", headers=H(OPERATOR)).status_code == 404  # not on A


def test_auto_placement_follows_labels_across_nodes(pair):
    a, _ = pair
    body = {"target_node": "auto", "agent": "echo", "instruction": "x"}
    here = a.post("/api/v1/tasks", headers=H(OPERATOR), json=body).json()
    assert here["node"] == "node-a"  # equal load: no network hop
    there = a.post("/api/v1/tasks", headers=H(OPERATOR), json={**body, "requires": ["gpu"]}).json()
    assert there["node"] == "node-b" and there["requester"] == "node-a>desktop"


def test_peer_errors_keep_their_status(pair):
    a, _ = pair
    r = a.post("/api/v1/tasks", headers=H(OPERATOR),
               json={"target_node": "node-b", "agent": "nope", "instruction": "x"})
    assert r.status_code == 422


def test_forwarded_role_is_capped_by_the_peer_token(pair):
    a, _ = pair
    r = a.post("/api/v1/tasks", headers=H(OPERATOR),
               json={"target_node": "node-b", "agent": "echo", "instruction": "deploy"})
    task_id = r.json()["id"]
    # an admin on A is only an operator on B, because A's token on B is an operator token
    r = a.post(f"/api/v1/tasks/{task_id}/approval", params={"node": "node-b"}, headers=H(ADMIN),
               json={"decision": "approve"})
    assert r.status_code == 403


def test_a_peer_answer_is_read_once_and_tolerates_other_versions(tmp_path):
    """Fields a newer peer adds are ignored, ones an older peer lacks take defaults; garbage is a 502."""
    answers = {
        "/tasks/t_new": {"id": "t_new", "node": "far", "status": "running", "requester": "me",
                         "packet": {"agent": "echo", "instruction": "x", "from_the_future": 1}, "shiny": True},
        "/tasks/t_old": {"id": "t_old", "node": "far", "status": "succeeded", "requester": "me",
                         "packet": {"agent": "echo", "instruction": "x"}},  # no cost_usd, meta, ...
        "/tasks/t_bad": {"id": "t_bad"},
    }

    @register_transport("canned")
    class Canned(PeerTransport):
        async def request(self, caller, method, path, params=None, json=None):
            return answers[path]

    cfg = make_config(tmp_path, peers=[{"name": "far", "url": "http://unused", "transport": "canned"}])
    svc = FleetService(cfg)
    try:
        fleet, me = Fleet(cfg, svc), Principal("me", "viewer")
        new = asyncio.run(fleet.get("t_new", "far", me))
        assert new.status == "running" and not hasattr(new, "shiny")
        old = asyncio.run(fleet.get("t_old", "far", me))
        assert old.cost_usd is None and old.meta == {}
        with pytest.raises(PeerError) as bad:
            asyncio.run(fleet.get("t_bad", "far", me))
        assert bad.value.status == 502 and "[far]" in bad.value.detail
    finally:
        svc.store.close()
