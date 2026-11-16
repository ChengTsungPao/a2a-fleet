"""What the Map page is drawn from: each node reports its connections.
Also: memory providers are off unless configured, and can be switched off."""
import pytest
from conftest import OPERATOR, make_config
from fastapi.testclient import TestClient

from a2a_fleet.app import create_app
from a2a_fleet.config import INIT_TEMPLATE, MemoryProviderConfig
from a2a_fleet.core.memory import MemoryError_, MemoryResolver


def H(t):
    return {"Authorization": f"Bearer {t}"}


def test_a_node_reports_its_links(tmp_path):
    cfg = make_config(tmp_path, node_name="desk",
                      peers=[{"name": "laptop", "url": "http://127.0.0.1:1", "token": "t" * 20},
                             {"name": "nat-box", "transport": "mailbox"}],
                      uplinks=[{"name": "hub", "url": "http://127.0.0.1:1", "token_env": "X"}])
    with TestClient(create_app(cfg)) as c:
        links = c.get("/api/v1/node", headers=H(OPERATOR)).json()["links"]
        assert links == [{"to": "laptop", "transport": "http", "uplink": False},
                         {"to": "nat-box", "transport": "mailbox", "uplink": False},
                         {"to": "hub", "transport": "http", "uplink": True}]
        nodes = c.get("/api/v1/nodes", headers=H(OPERATOR)).json()
        assert nodes[0]["self"] and nodes[0]["links"] == links
        assert [(n["name"], n["online"]) for n in nodes[1:]] == [("laptop", False), ("nat-box", False), ("hub", False)]


def test_a_single_node_has_no_links(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as c:
        assert c.get("/api/v1/node", headers=H(OPERATOR)).json()["links"] == []


def test_memory_is_off_until_configured_and_can_be_switched_off(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "note.md").write_text("hello", encoding="utf-8")
    on = MemoryProviderConfig(namespace="*", kind="file", root=str(tmp_path))
    assert MemoryResolver([on]).resolve("mem://proj/note") == "hello"
    for providers in ([], [on.model_copy(update={"enabled": False})]):  # nothing configured, or configured but off
        with pytest.raises(MemoryError_, match="no memory provider"):
            MemoryResolver(providers).validate(["mem://proj/note"])
    # a fresh install enables nothing: every [[memory]] block in the template is commented out
    assert all(line.startswith("#") for line in INIT_TEMPLATE.splitlines() if "memory" in line.lower())
