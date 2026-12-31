# PyInstaller: two programs that share one folder. Run through windows_installer.py.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH).parent
icon = str(root / "build" / "fleet.ico")
hidden = ["pystray._win32"]
for package in ("a2a_fleet", "pc_remote", "uvicorn", "mcp.server", "mcp.shared"):
    hidden += collect_submodules(package)

a = Analysis([str(root / "packaging" / "fleet_entry.py")], pathex=[str(root / "src")], hiddenimports=hidden,
             datas=collect_data_files("a2a_fleet") + collect_data_files("pc_remote"))
pyz = PYZ(a.pure)
programs = [EXE(pyz, a.scripts, exclude_binaries=True, name=name, console=console, icon=icon, upx=False)
            for name, console in (("fleet", True), ("fleet-tray", False))]
COLLECT(*programs, a.binaries, a.datas, name="a2a-fleet", upx=False)
