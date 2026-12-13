"""Request the optional fixed device restart action as the logged-in user."""
import subprocess
import sys
from pathlib import Path

from .dongles import KNOWN_GOOD_IDS

_REQUEST = r"""
$ErrorActionPreference = 'Stop'
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$folder = $service.GetFolder('\')
$name = "JoyCon2Link-Recover-$sid"
$task = $folder.GetTask($name)
if ($task.State -ne 3 -or $task.Definition.Actions.Count -ne 1) {exit 1}
$action = $task.Definition.Actions.Item(1)
if ($action.Path -ne (Join-Path ([Environment]::SystemDirectory) 'pnputil.exe')) {exit 1}
$devices = @(Get-PnpDevice -PresentOnly | Where-Object {
    $_.InstanceId -match '^USB\\VID_@VID@&PID_@PID@\\[a-z0-9&_-]+$' -and $_.Service -eq 'WinUSB'
})
if ($devices.Count -ne 1 -or $action.Arguments -ne ('/restart-device "' + $devices[0].InstanceId + '"')) {exit 1}
$before = $task.LastRunTime
$job = $task.Run($null)
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 250
    $task = $folder.GetTask($name)
    if ($task.State -eq 3 -and $task.LastRunTime -gt $before) {
        if ($task.LastTaskResult -eq 0) {exit 0}
        exit 1
    }
}
exit 1
"""


def request_restart(vidpid, devices):
    if (sys.platform != "win32" or vidpid not in KNOWN_GOOD_IDS
            or sum(d.vidpid == vidpid for d in devices) != 1):
        return False
    import ctypes
    directory = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory)):
        return False
    shell = Path(directory.value) / "WindowsPowerShell/v1.0/powershell.exe"
    script = _REQUEST.replace("@VID@", f"{vidpid[0]:04x}").replace("@PID@", f"{vidpid[1]:04x}")
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=25,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
