"""pc_remote on its own: this file imports nothing from a2a_fleet.

It is what the package's own test suite would be after a split. Everything
goes through `pc_remote.standalone.create_app`, the app `pc-remote serve` runs.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pc_remote import Host, RemoteConfig, build_router
from pc_remote.standalone import create_app

R = "/api/v1/remote"
TOKEN = "a-long-standalone-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client():
    with TestClient(create_app(RemoteConfig(), TOKEN)) as c:
        yield c


def test_every_api_call_needs_the_token(client):
    for path in ("/info", "/status"):
        assert client.get(R + path).status_code == 401
        assert client.get(R + path, headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get(R + path, headers=AUTH).status_code == 200
    assert client.get("/remote/").status_code == 200  # the page itself holds no data
    # before sign-in the page may learn only where its token is kept
    assert client.get("/remote/host.json").json() == {"token_key": "pc_remote.token", "home": None}


def test_info_tells_the_page_what_it_needs(client):
    info = client.get(f"{R}/info", headers=AUTH).json()
    assert info["features"] == ["status"] and info["actions"] == [] and not info["can_upload"]
    assert info["caller"] == {"name": "owner", "role": "control"}
    # Stand-alone there is no other page to share a sign-in with or to link back to.
    assert info["token_key"] == "pc_remote.token" and info["home"] is None


def test_status(client):
    s = client.get(f"{R}/status", headers=AUTH).json()
    assert s["cpu"]["cores"] >= 1 and s["memory"]["total_gb"] > 0 and "top_processes" in s


def test_features_that_are_not_enabled_do_not_exist(client):
    assert client.get(f"{R}/clipboard", headers=AUTH).status_code == 404
    assert client.post(f"{R}/power/lock", headers=AUTH, json={"confirm": True}).status_code == 404


def test_a_host_supplies_identity_the_token_key_and_a_home_link():
    """Any application can embed pc_remote by filling in `Host`."""
    def require(permission):
        if permission != "view":
            raise PermissionError("look, do not touch")
        return "guest"

    app = FastAPI()
    app.include_router(build_router(RemoteConfig(), Host(require=require, token_key="shop.token",
                                                         home={"label": "Shop", "href": "/"})))
    info = TestClient(app).get(f"{R}/info").json()
    assert info["caller"] == {"name": "guest", "role": "view"}
    assert info["token_key"] == "shop.token" and info["home"] == {"label": "Shop", "href": "/"}


def test_a_misspelt_setting_is_an_error():
    with pytest.raises(ValueError, match="feautres"):
        RemoteConfig.model_validate({"feautres": ["clipboard"]})
