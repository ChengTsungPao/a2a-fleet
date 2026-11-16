# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_submodules

datas = []
hiddenimports = []
datas += collect_data_files('a2a_fleet')
datas += collect_data_files('pc_remote')
hiddenimports += collect_submodules('a2a_fleet')
hiddenimports += collect_submodules('pc_remote')
hiddenimports += collect_submodules('uvicorn')
hiddenimports += collect_submodules('mcp.server')
hiddenimports += collect_submodules('mcp.shared')


a = Analysis(
    ['D:/program/Github/a2a-fleet/packaging/fleet_entry.py'],
    pathex=['D:/program/Github/a2a-fleet/src'],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='fleet',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
