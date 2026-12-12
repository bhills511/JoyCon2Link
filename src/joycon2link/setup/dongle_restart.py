"""Build the Windows command for restarting one dedicated Bluetooth dongle."""

from __future__ import annotations

import base64
import ctypes
import os
from pathlib import Path
import subprocess
import sys

from joycon2link.ble.dongles import KNOWN_GOOD_IDS


def is_elevated() -> bool:
    return sys.platform == "win32" and bool(ctypes.windll.shell32.IsUserAnAdmin())


def start_elevated_session() -> bool:
    args = list(sys.argv[1:])
    if "--wait-for-exit" in args:
        index = args.index("--wait-for-exit")
        del args[index:index + 2]
    args.extend(("--wait-for-exit", str(os.getpid())))
    if not getattr(sys, "frozen", False):
        args[:0] = ["-m", "joycon2link"]
    launch = ctypes.windll.shell32.ShellExecuteW
    launch.argtypes = [
        ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
        ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int,
    ]
    launch.restype = ctypes.c_void_p
    result = launch(None, "runas", sys.executable, subprocess.list2cmdline(args), os.getcwd(), 1)
    return bool(result and result > 32)


def wait_for_previous_session(pid: int) -> bool:
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.WaitForSingleObject.restype = ctypes.c_ulong
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        return True
    try:
        return kernel.WaitForSingleObject(handle, 10000) == 0
    finally:
        kernel.CloseHandle(handle)


def restart_command(vidpid: tuple[int, int], *, elevated: bool) -> tuple[str, list[str]]:
    if vidpid not in KNOWN_GOOD_IDS:
        raise ValueError("This USB Bluetooth adapter is not supported by the restart action.")
    vendor, product = vidpid
    powershell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = rf"""
$ErrorActionPreference = 'Stop'
$tool = Join-Path ([Environment]::SystemDirectory) 'pnputil.exe'
$connected = & $tool /enum-devices /connected
if ($LASTEXITCODE -ne 0) {{ exit 3 }}
$pattern = '\bUSB\\VID_{vendor:04X}&PID_{product:04X}\\[A-Z0-9&_.-]+\s*$'
$instances = @($connected | ForEach-Object {{
    if ($_ -match $pattern) {{ $Matches[0].Trim() }}
}} | Sort-Object -Unique)
if ($instances.Count -eq 0) {{ exit 4 }}
if ($instances.Count -ne 1) {{ exit 5 }}
if ({"$true" if elevated else "$false"}) {{
    & $tool /restart-device $instances[0]
    if ($LASTEXITCODE -ne 0) {{ exit 7 }}
    exit 0
}}
try {{
    $result = Start-Process -FilePath $tool -Verb RunAs -WindowStyle Hidden -PassThru -Wait `
        -ArgumentList @('/restart-device', ('"' + $instances[0] + '"'))
    if ($result.ExitCode -ne 0) {{ exit 7 }}
}} catch {{
    if ($_.Exception.NativeErrorCode -eq 1223) {{ exit 6 }}
    exit 7
}}
exit 0
"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return str(powershell), ["-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
