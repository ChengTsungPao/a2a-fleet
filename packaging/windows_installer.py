"""Build the Windows installer (needs Inno Setup 6 and PyInstaller):

    uv run --with pyinstaller python packaging/windows_installer.py

1. the icon, from the web icon
2. dist/a2a-fleet/: fleet.exe (console) and fleet-tray.exe (no console) sharing one set of files
3. dist/fleet-windows-x86_64-setup.exe
"""
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).parent.parent


def iscc() -> str:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 str(Path(os.environ["LOCALAPPDATA"]) / "Programs")):
        exe = Path(base or "") / "Inno Setup 6" / "ISCC.exe"
        if exe.is_file():
            return str(exe)
    return shutil.which("ISCC") or sys.exit("Inno Setup 6 was not found: https://jrsoftware.org/isdl.php")


def main() -> None:
    compiler = iscc()
    (ROOT / "build").mkdir(exist_ok=True)
    with Image.open(ROOT / "src/a2a_fleet/web/icon-512.png") as image:
        image.save(ROOT / "build/fleet.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(ROOT / "dist"),
                    "--workpath", str(ROOT / "build/installer"), str(ROOT / "packaging/windows.spec")], check=True, cwd=ROOT)
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    subprocess.run([compiler, "/Qp", f"/DVersion={version}", str(ROOT / "packaging/windows.iss")], check=True, cwd=ROOT)


if __name__ == "__main__":
    main()
