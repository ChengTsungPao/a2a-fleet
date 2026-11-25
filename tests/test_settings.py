"""The Settings page's API: what is installed on a computer (ZeroTier, the agent CLIs) and
installing it. Nothing real is installed: installers and ZeroTier are faked."""
import sys
import time

import pytest
from conftest import ADMIN, OPERATOR, H, make_config, pair
from fastapi.testclient import TestClient

from a2a_fleet import state
from a2a_fleet.app import create_app
from a2a_fleet.config import load_config
from a2a_fleet.host import agents as host_agents
from a2a_fleet.host import zerotier
from a2a_fleet.host.jobs import Jobs

PY = sys.executable
ZT_OFF = {"installed": False, "service": False, "networks": [], "overlay_address": None}


@pytest.fixture(autouse=True)
def no_agent_cli_here(monkeypatch):
    """Whatever this computer really has installed, these tests see none of it."""
    monkeypatch.setattr(host_agents, "resolve_command", lambda command: None)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(zerotier, "status", lambda: ZT_OFF)
    cfg = make_config(tmp_path)
    cfg.state_file = tmp_path / "managed.toml"
    with TestClient(create_app(cfg)) as c:
        yield c


def get(c, token=ADMIN, **params):
    r = c.get("/api/v1/settings", headers=H(token), params=params)
    assert r.status_code == 200, r.text
    return r.json()


def wait_job(c, name, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        job = next((j for j in get(c)["jobs"] if j["name"] == name), None)
        if job and job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError(f"{name} still running")


def test_settings_show_zerotier_first_and_every_agent(client):
    s = get(client, token=OPERATOR)  # reading needs no admin
    assert s["zerotier"] == ZT_OFF and s["node"]["on_overlay"] is False
    assert [a["kind"] for a in s["agents"]] == ["claude", "codex", "antigravity"]
    assert all(not a["installed"] for a in s["agents"])  # conftest: no agent CLI on this computer


def test_installing_an_agent_runs_its_official_installer_then_offers_it(client, monkeypatch):
    ran = []
    # the route names the platform; the status shown on the page does not (it only displays the command)
    monkeypatch.setattr(host_agents, "install_command",
                        lambda kind, platform=None: (platform and ran.append(kind)) or [PY, "-c", "print('installed ok')"])
    monkeypatch.setattr(host_agents, "installed_agents", lambda: ["codex"])  # the CLI is there afterwards
    r = client.post("/api/v1/settings/install", headers=H(ADMIN), json={"what": "codex"})
    assert r.status_code == 200 and r.json()["state"] == "running"
    job = wait_job(client, "codex")
    assert job["state"] == "succeeded" and "installed ok" in job["output"] and ran == ["codex"]
    # offered at once (no restart), and still after one (managed.toml; fleet.toml is untouched)
    assert client.get("/api/v1/node", headers=H(ADMIN)).json()["agents"][-1]["name"] == "codex"
    assert state.load(client.app.service.cfg.state_file).agents == ["codex"]
    assert "settings.install" in client.get("/api/v1/audit", headers=H(ADMIN)).text


def test_a_failed_install_offers_nothing_and_says_why(client, monkeypatch):
    monkeypatch.setattr(host_agents, "install_command", lambda kind, platform=None: [PY, "-c", "import sys; print('no network'); sys.exit(2)"])
    client.post("/api/v1/settings/install", headers=H(ADMIN), json={"what": "claude"})
    job = wait_job(client, "claude")
    assert job["state"] == "failed" and job["exit_code"] == 2 and "no network" in job["output"]
    assert "claude" not in [a["name"] for a in client.get("/api/v1/node", headers=H(ADMIN)).json()["agents"]]


def test_install_refuses_unknown_software_and_other_computers(client):
    r = client.post("/api/v1/settings/install", headers=H(ADMIN), json={"what": "calc.exe"})
    assert r.status_code == 422 and "can install" in r.text
    r = client.post("/api/v1/settings/install", headers=H(ADMIN), params={"node": "laptop"}, json={"what": "claude"})
    assert r.status_code == 422 and "own page" in r.text
    assert client.post("/api/v1/settings/install", headers=H(OPERATOR), json={"what": "claude"}).status_code == 403


def test_use_an_installed_agent_on_this_node(client, monkeypatch):
    assert client.post("/api/v1/settings/agents/antigravity/enable", headers=H(ADMIN)).status_code == 422  # not installed
    monkeypatch.setattr(host_agents, "installed_agents", lambda: ["antigravity"])
    s = client.post("/api/v1/settings/agents/antigravity/enable", headers=H(ADMIN)).json()
    assert "antigravity" in [a["name"] for a in client.get("/api/v1/node", headers=H(ADMIN)).json()["agents"]]
    assert next(a for a in s["agents"] if a["kind"] == "antigravity")["configured"] is True


def test_join_checks_the_network_id_and_reports_zerotier_refusing(client, monkeypatch):
    assert client.post("/api/v1/settings/zerotier/join", headers=H(ADMIN), json={"network": "nope"}).status_code == 422
    monkeypatch.setattr(zerotier, "join_via_api", lambda network: False)
    r = client.post("/api/v1/settings/zerotier/join", headers=H(ADMIN), json={"network": "8056C2E21C000001"})
    assert r.status_code == 409 and "Join New Network" in r.text
    joined = []
    monkeypatch.setattr(zerotier, "join_via_api", lambda network: joined.append(network) or True)
    assert client.post("/api/v1/settings/zerotier/join", headers=H(ADMIN), json={"network": "8056C2E21C000001"}).status_code == 200
    assert joined == ["8056c2e21c000001"]


def test_zerotier_status_reads_the_local_service(monkeypatch):
    monkeypatch.setattr(zerotier, "cli_command", lambda: ["zerotier-cli"])
    monkeypatch.setattr(zerotier.discovery, "overlay_address", lambda: None)
    monkeypatch.setattr(zerotier, "_api_get", lambda path: [
        {"id": "8056c2e21c000001", "name": "home", "status": "REQUESTING_CONFIGURATION", "assignedAddresses": []}])
    s = zerotier.status()
    assert s["installed"] and s["service"] and s["networks"][0]["status"] == "REQUESTING_CONFIGURATION"
    assert s["networks"][0]["central"] == zerotier.central_url("8056c2e21c000001")
    monkeypatch.setattr(zerotier, "_api_get", lambda path: None)  # installed, service not answering
    assert zerotier.status()["service"] is False


def test_install_commands_are_the_vendors_own(monkeypatch):
    win = host_agents.install_command("claude", "win32")
    assert win[0] == "powershell" and win[-1] == "irm https://claude.ai/install.ps1 | iex"
    assert host_agents.install_command("antigravity", "linux") == ["sh", "-c", "curl -fsSL https://antigravity.google/cli/install.sh | bash"]
    assert host_agents.install_command("codex", "darwin")[-1].startswith("curl -fsSL https://chatgpt.com/codex/install.sh")


def test_a_job_runs_its_steps_in_order_and_stops_at_a_failure(tmp_path):
    jobs = Jobs(tmp_path)
    jobs.start("x", [[PY, "-c", "print('one')"], [PY, "-c", "import sys; sys.exit(3)"], [PY, "-c", "print('never')"]])
    with pytest.raises(RuntimeError):
        jobs.start("x", [[PY, "-c", "pass"]])  # one at a time per name
    for _ in range(400):
        if jobs.get("x")["state"] != "running":
            break
        time.sleep(0.05)
    job = jobs.get("x")
    assert job["state"] == "failed" and job["exit_code"] == 3 and "one" in job["output"] and "never" not in job["output"]


def test_managed_agents_load_after_a_restart_but_fleet_toml_wins(tmp_path):
    cfg_file = tmp_path / "fleet.toml"
    cfg_file.write_text('node_name = "n"\n[agents.mine]\nkind = "claude"\n', encoding="utf-8")
    state.enable_agent(tmp_path / "managed.toml", "claude")
    state.enable_agent(tmp_path / "managed.toml", "codex")
    agents = load_config(cfg_file).agents
    assert set(agents) == {"mine", "codex"}  # claude is offered by fleet.toml's own entry already


def test_settings_of_a_paired_node_are_read_from_this_one(two, monkeypatch):
    monkeypatch.setattr(zerotier, "status", lambda: ZT_OFF)
    a, b = two
    pair(a, b)
    s = a.api("GET", "/settings", params={"node": "lap"}).json()
    assert s["node"]["name"] == "lap" and [x["kind"] for x in s["agents"]] == ["claude", "codex", "antigravity"]
