"""Reverse link (hub cannot dial the edge) and automatic placement."""
import asyncio

import httpx
import pytest
from conftest import OPERATOR, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.auth import Principal, hash_token
from a2a_fleet.config import TokenConfig
from a2a_fleet.net.transports import PeerError

EDGE_ON_HUB = "tok-edge-on-hub"


def H(t):
    return {"Authorization": f"Bearer {t}"}


def test_hub_reaches_an_edge_that_only_dials_out(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_TOKEN", EDGE_ON_HUB)
    (tmp_path / "hub").mkdir()
    (tmp_path / "edge").mkdir()
    cfg_hub = make_config(tmp_path / "hub", node_name="hub", node_kind="cloud",
                          peers=[{"name": "edge", "transport": "mailbox"}])
    cfg_hub.auth.tokens.append(TokenConfig(name="edge", role="operator", token_sha256=hash_token(EDGE_ON_HUB)))
    cfg_edge = make_config(tmp_path / "edge", node_name="edge", remote={"features": ["status", "screenshot"]},
                           uplinks=[{"name": "hub", "url": "http://hub", "token_env": "HUB_TOKEN", "poll_wait_s": 1}])

    async def scenario():
        hub = create_app(cfg_hub)
        to_hub = httpx.AsyncClient(transport=httpx.ASGITransport(app=hub), base_url="http://hub")
        edge = create_app(cfg_edge, link_http=to_hub)
        hub.service.start()
        edge.service.start()
        try:
            body = {"target_node": "edge", "agent": "echo", "instruction": "over the link"}
            # before the edge dials in, the hub reports it as unreachable
            r = await to_hub.post("/api/v1/tasks", headers=H(OPERATOR), json=body)
            assert r.status_code == 502 and "not linked" in r.json()["detail"]
            nodes = (await to_hub.get("/api/v1/nodes", headers=H(OPERATOR))).json()
            assert [(n["name"], n["online"]) for n in nodes] == [("hub", True), ("edge", False)]

            link = asyncio.create_task(edge.links[0].run())
            for _ in range(100):
                if edge.links[0].connected:
                    break
                await asyncio.sleep(0.05)
            r = await to_hub.post("/api/v1/tasks", headers=H(OPERATOR), json=body)
            assert r.status_code == 201, r.text
            task = r.json()
            assert task["node"] == "edge" and task["requester"] == "hub>desktop"
            for _ in range(400):
                task = (await to_hub.get(f"/api/v1/tasks/{task['id']}", params={"node": "edge"},
                                         headers=H(OPERATOR))).json()
                if task["status"] not in ("queued", "running"):
                    break
                await asyncio.sleep(0.05)
            assert task["status"] == "succeeded" and task["summary"] == "OVER THE LINK"
            nodes = (await to_hub.get("/api/v1/nodes", headers=H(OPERATOR))).json()
            assert nodes[1]["online"] and nodes[0]["kind"] == "cloud" and nodes[1]["kind"] == "edge"
            # errors keep their status across the link
            r = await to_hub.post("/api/v1/tasks", headers=H(OPERATOR), json={**body, "agent": "nope"})
            assert r.status_code == 422
            # a file-returning endpoint cannot travel over the JSON link, and says so
            monkeypatch.setattr("pc_remote.system.screenshot_jpeg", lambda scale=0.5: b"jpeg-bytes")
            with pytest.raises(PeerError) as refused:
                await hub.fleet._peer("edge", Principal("desktop", "operator"), "GET", "/remote/screenshot")
            assert refused.value.status == 415 and "open the node directly" in refused.value.detail
            status = await hub.fleet._peer("edge", Principal("desktop", "operator"), "GET", "/remote/status")
            assert status["cpu"]["cores"] >= 1  # JSON endpoints of the same package do work
            # only the edge's own token may collect the edge's mail
            r = await to_hub.post("/api/v1/link/poll", headers=H(OPERATOR), json={"wait_s": 0})
            assert r.status_code == 403
            link.cancel()
        finally:
            await edge.links[0].aclose()
            hub.service.stop()
            edge.service.stop()

    asyncio.run(scenario())


def test_auto_placement_on_one_node(cfg):
    with TestClient(create_app(cfg)) as c:
        ok = c.post("/api/v1/tasks", headers=H(OPERATOR),
                    json={"target_node": "auto", "agent": "echo", "instruction": "x", "requires": ["edge"]})
        assert ok.status_code == 201 and ok.json()["node"] == "test-node"
        none = c.post("/api/v1/tasks", headers=H(OPERATOR),
                      json={"target_node": "auto", "agent": "echo", "instruction": "x", "requires": ["gpu"]})
        assert none.status_code == 503 and "gpu" in none.json()["detail"]  # no capacity, not a bad request


def test_usage_is_metered_per_caller(cfg):
    import time

    with TestClient(create_app(cfg)) as c:
        ids = [c.post("/api/v1/tasks", headers=H(OPERATOR), json={"agent": "echo", "instruction": "x"}).json()["id"]
               for _ in range(2)]
        end = time.time() + 20
        while time.time() < end and any(
                c.get(f"/api/v1/tasks/{i}", headers=H(OPERATOR)).json()["status"] in ("queued", "running") for i in ids):
            time.sleep(0.05)
        rows = c.get("/api/v1/usage", headers=H(OPERATOR)).json()
    assert rows == [{"requester": "desktop", "agent": "echo", "tasks": 2, "succeeded": 2,
                     "run_seconds": rows[0]["run_seconds"], "cost_usd": 0.0}]
    assert rows[0]["run_seconds"] >= 0  # a trivial process can finish in under the 0.1s the total is rounded to
