"""The web UIs have no build step, so nothing else would catch a syntax error."""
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
        for name in ("app.js", "style.css", "icon.svg", "manifest.webmanifest"):
            assert name in html and (base / name).is_file(), f"{page.name}: {name}"
