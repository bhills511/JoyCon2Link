# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all

from pathlib import Path

root = Path(SPECPATH)
datas = [(str(root / name), ".") for name in ("joycon2link.toml", "LICENSE", "NOTICE")]
import runpy
win_icon = root / "build" / "joycon2link.ico"
runpy.run_path(str(root / "package/build_icon.py"))["build_icon"](root / "src/joycon2link/ui/joycon2link.svg", win_icon)
for icon in ("tick.svg", "down.svg", "joycon2link.svg"):
    datas.append((str(root / "src/joycon2link/ui" / icon), "joycon2link/ui"))
datas.append((str(root / "firmware"), "firmware"))
datas.append((str(root / "patches"), "patches"))
binaries = []
hiddenimports = []
hiddenimports += collect_submodules('winrt')
tmp_ret = collect_all('bumble')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('libusb_package')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('usb1')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('vgamepad')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('hid')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    [str(root / 'src/joycon2link/__main__.py')],
    pathex=[str(root / "src")],
    binaries=binaries,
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
    [],
    exclude_binaries=True,
    name='JoyCon2Link',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=str(win_icon),
    uac_admin=False,  # Keep the controller UI at the caller's privilege level.
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='JoyCon2Link',
)
