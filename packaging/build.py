"""Build the standalone `fleet` executable for the current operating system.

    uv run --with pyinstaller python packaging/build.py

Produces dist/fleet(.exe): one file, no Python needed on the target machine.
The web UIs are data files, so they are collected explicitly; uvicorn and the
MCP SDK load modules by name, so their submodules are collected too.
"""
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def main() -> None:
    target = f"fleet-{platform.system().lower()}-{platform.machine().lower()}"
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--name", "fleet",
        "--paths", str(ROOT / "src"),
        "--collect-data", "a2a_fleet", "--collect-data", "pc_remote",
        "--collect-submodules", "a2a_fleet", "--collect-submodules", "pc_remote",
        "--collect-submodules", "uvicorn", "--collect-submodules", "mcp.server", "--collect-submodules", "mcp.shared",
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build" / "pyinstaller"),
        "--specpath", str(ROOT / "build"),
        str(ROOT / "packaging" / "fleet_entry.py"),
    ]
    subprocess.run(cmd, check=True, cwd=ROOT)
    print(f"built dist/fleet for {target}")


if __name__ == "__main__":
    main()
