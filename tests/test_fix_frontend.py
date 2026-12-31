"""Cheap static and node-level checks for the two web UIs (no browser needed)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / "src"
PAGES = [SRC / "a2a_fleet/web/index.html", SRC / "pc_remote/web/index.html"]
SCRIPTS = sorted([*SRC.glob("a2a_fleet/web/**/*.js"), *SRC.glob("pc_remote/web/**/*.js")])


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.parent.name)
def test_pages_carry_a_csp_that_blocks_inline_script(page):
    html = page.read_text(encoding="utf-8")
    m = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html)
    assert m, "missing Content-Security-Policy meta"
    directives = dict(d.strip().split(" ", 1) for d in m.group(1).split(";") if d.strip())
    assert directives["script-src"] == "'self'"  # no 'unsafe-inline': javascript: URLs cannot run
    assert directives["default-src"] == "'self'"
    assert "blob:" in directives["img-src"]  # PC Remote screenshots
    # The policy must come before anything it governs.
    assert html.index("Content-Security-Policy") < html.index("<link")
    # Nothing inline that the policy would block.
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert not re.search(r"\son[a-z]+=", html)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.parent.name)
def test_toast_live_region_is_never_hidden(page):
    html = page.read_text(encoding="utf-8")
    toast = re.search(r'<div id="toast"[^>]*>', html).group(0)
    assert 'aria-live="polite"' in toast and "hidden" not in toast
    assert 'id="offline"' in html


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_no_html_string_sinks(script):
    code = script.read_text(encoding="utf-8")
    assert not re.search(r"\.(innerHTML|outerHTML)\b|insertAdjacentHTML|document\.write", code)


def test_remote_links_go_through_the_url_check():
    for name in ("fleet.js", "map.js"):
        code = (SRC / "a2a_fleet/web/views" / name).read_text(encoding="utf-8")
        assert "remoteHref(" in code and "/remote/" not in code, name


NODE_CHECK = r"""
import { errorText, remoteHref, uuid } from "./lib.mjs";
const out = {
  js: remoteHref({ remote: ["status"], url: "javascript:fetch('//x?'+localStorage['fleet.token'])//" }),
  js2: remoteHref({ remote: ["status"], url: " JavaScript:alert(1)" }),
  data: remoteHref({ remote: ["status"], url: "data:text/html,<script>1</script>" }),
  relative: remoteHref({ remote: ["status"], url: "/evil" }),
  none: remoteHref({ remote: ["status"] }),
  noRemote: remoteHref({ remote: [], url: "http://10.0.0.2:8765" }),
  http: remoteHref({ remote: ["status"], url: "http://10.0.0.2:8765/" }),
  https: remoteHref({ remote: ["status"], url: "https://hub.example.com/fleet" }),
  self: remoteHref({ remote: ["status"], self: true }),
  e422: errorText(422, [{ loc: ["body", "instruction"], msg: "Field required" }, { loc: ["query", "node"], msg: "bad" }]),
  eText: errorText(400, "no such agent"),
  eNone: errorText(502, undefined),
  eObj: errorText(500, { weird: 1 }),
  uuid: uuid(),
};
Object.defineProperty(globalThis.crypto, "randomUUID", { value: undefined });
out.uuidFallback = uuid();
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_lib_helpers(tmp_path):
    (tmp_path / "lib.mjs").write_text((SRC / "a2a_fleet/web/lib.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "check.mjs").write_text(NODE_CHECK, encoding="utf-8")
    r = subprocess.run(["node", str(tmp_path / "check.mjs")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    for k in ("js", "js2", "data", "relative", "none", "noRemote"):
        assert out[k] is None, k
    assert out["http"] == "http://10.0.0.2:8765/remote/"
    assert out["https"] == "https://hub.example.com/fleet/remote/"
    assert out["self"] == "/remote/"
    assert out["e422"] == "instruction: Field required; node: bad"
    assert out["eText"] == "no such agent"
    assert out["eNone"] == "Request failed (502)"
    assert out["eObj"] == "Request failed (500)"
    v4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
    assert v4.match(out["uuid"]) and v4.match(out["uuidFallback"])


def test_hidden_wins_over_flex_containers():
    """`.actions` is display:flex, so a finished conversation kept showing "Stop conversation"."""
    css = (SRC / "a2a_fleet/web/style.css").read_text(encoding="utf-8")
    assert "[hidden] { display: none !important; }" in css


def test_a_conversation_can_be_started_on_one_machine():
    """Fleet and Map link to the form with every participant preset to that machine."""
    web = SRC / "a2a_fleet/web"
    assert "#/rooms/new?node=" in (web / "lib.js").read_text(encoding="utf-8")
    assert 'q.get("node")' in (web / "views/rooms.js").read_text(encoding="utf-8")
    for name in ("fleet.js", "map.js"):
        assert "talkHref(n)" in (web / "views" / name).read_text(encoding="utf-8")


def test_every_agent_mark_has_a_colour():
    """An avatar without its colour token would be drawn invisible."""
    css = (SRC / "a2a_fleet/web/style.css").read_text(encoding="utf-8")
    marks = re.search(r"AGENT_MARK = \{(.*?)\}", (SRC / "a2a_fleet/web/lib.js").read_text(encoding="utf-8")).group(1)
    for name in [*re.findall(r"(\w+):", marks), "other"]:
        assert f".a-{name} {{ --a: var(--{name}); }}" in css
        assert css.count(f"--{name}: #") == 2  # light and dark
