"""The web UIs have no build step, so nothing else would catch a syntax error."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / "src"
SCRIPTS = sorted([*SRC.glob("a2a_fleet/web/**/*.js"), *SRC.glob("pc_remote/web/**/*.js")])


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_parses_as_a_module(script, tmp_path):
    module = tmp_path / (script.stem + ".mjs")  # .mjs makes node treat it as an ES module
    module.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(["node", "--check", str(module)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_every_view_is_routed():
    app = (SRC / "a2a_fleet/web/app.js").read_text(encoding="utf-8")
    for view in (SRC / "a2a_fleet/web/views").glob("*.js"):
        assert f'./views/{view.name}"' in app, f"{view.name} is not imported by app.js"


def test_pages_reference_files_that_exist():
    for page, base in ((SRC / "a2a_fleet/web/index.html", SRC / "a2a_fleet/web"), (SRC / "pc_remote/web/index.html", SRC / "pc_remote/web")):
        html = page.read_text(encoding="utf-8")
        for name in ("app.js", "style.css", "icon.svg", "manifest.webmanifest", "apple-touch-icon.png", "icon-192.png"):
            assert name in html and (base / name).is_file(), f"{page.name}: {name}"


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


@pytest.mark.parametrize("web", ["a2a_fleet/web", "pc_remote/web"])
def test_phones_get_png_icons(web):
    """Home screens and web-app wrappers (Hermit, iOS) ignore an SVG-only icon."""
    base = SRC / web
    manifest = json.loads((base / "manifest.webmanifest").read_text(encoding="utf-8"))
    pngs = {(i["sizes"], i.get("purpose", "any")): i["src"] for i in manifest["icons"] if i["type"] == "image/png"}
    for (sizes, _), src in pngs.items():
        side = int(sizes.split("x")[0])
        assert png_size(base / src.rsplit("/", 1)[-1]) == (side, side), src
    assert {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= set(pngs)
    assert png_size(base / "apple-touch-icon.png") == (180, 180)


def test_node_serves_icons_at_the_fixed_addresses(tmp_path):
    from conftest import make_config
    from fastapi.testclient import TestClient

    from a2a_fleet.app import create_app

    with TestClient(create_app(make_config(tmp_path))) as c:
        for path in ("/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
            r = c.get(path)  # no token: the phone asks before anyone signs in
            assert r.status_code == 200 and r.headers["content-type"] == "image/png", path


def test_work_is_the_one_place_for_tasks_sessions_rooms_and_approvals():
    html = (SRC / "a2a_fleet/web/index.html").read_text(encoding="utf-8")
    tabs = html[html.index('<nav class="tabs"'):html.index("</nav>")]
    assert [t.split('"')[0] for t in tabs.split('href="#/')[1:]] == ["work", "fleet", "map", "settings"]
    assert 'data-tab="settings" class="end"' in tabs  # at the bottom of the sidebar on a computer
    app = (SRC / "a2a_fleet/web/app.js").read_text(encoding="utf-8")
    rule = app.split("const movedToWork")[1].split(";")[0]
    for old in ("approvals", "sessions", "tasks", "rooms"):  # old links still land somewhere
        assert f'"{old}"' in rule


def test_ui_files_are_revalidated_so_an_upgrade_reaches_phones(tmp_path):
    """Without Cache-Control a browser kept the old app.js and style.css after an upgrade."""
    from conftest import make_config
    from fastapi.testclient import TestClient

    from a2a_fleet.app import create_app

    with TestClient(create_app(make_config(tmp_path))) as c:
        for path in ("/static/app.js", "/static/style.css", "/static/views/work.js", "/remote/", "/remote/app.js"):
            r = c.get(path)
            assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path
        etag = c.get("/static/app.js").headers["etag"]
        assert c.get("/static/app.js", headers={"If-None-Match": etag}).status_code == 304  # unchanged: nothing resent


def test_the_page_loads_its_code_from_an_address_that_changes_with_it(tmp_path, monkeypatch):
    """A browser that cached app.js before it carried Cache-Control keeps it; a new address
    (and so its module imports, which resolve relative to it) is the only way past that."""
    import re
    import shutil

    from conftest import make_config
    from fastapi.testclient import TestClient

    from a2a_fleet import app as app_module

    with TestClient(app_module.create_app(make_config(tmp_path))) as c:
        page = c.get("/")
        assert page.headers["cache-control"] == "no-cache"
        script = re.search(r'src="(/static/[0-9a-f]{12}/app\.js)"', page.text).group(1)
        style = re.search(r'href="(/static/[0-9a-f]{12}/style\.css)"', page.text).group(1)
        base = script.rsplit("/", 1)[0]
        for path in (script, style, base + "/views/work.js", base + "/lib.js"):
            r = c.get(path)
            assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path
        assert 'href="/static/manifest.webmanifest"' in page.text  # icons and manifest keep their address
    copy = tmp_path / "web"
    shutil.copytree(SRC / "a2a_fleet/web", copy)
    monkeypatch.setattr(app_module, "WEB_DIR", copy)
    before = app_module.asset_version()
    (copy / "app.js").write_text((copy / "app.js").read_text(encoding="utf-8") + "\n// changed\n", encoding="utf-8")
    assert app_module.asset_version() != before
