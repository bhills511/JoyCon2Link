"""Start with Windows via the current user's Run key.

The preference is always stored in joycon2link.toml. The registry write only
happens on Windows, and only when the window saves the checkbox.
"""

from __future__ import annotations

import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "JoyCon2Link"


def startup_command(executable: str, *, frozen: bool | None = None) -> str:
    """Command line the Run key should launch. `--minimized` hides to the tray."""

    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        return f'"{executable}" --minimized'
    return f'"{executable}" -m joycon2link --minimized'


def apply_start_with_windows(enabled: bool, executable: str | None = None) -> str:
    """Create or remove the Run value. Returns a sentence for the log."""

    if sys.platform != "win32":
        if enabled:
            return (
                "Start with Windows is saved. The Run key is written when this "
                "copy is launched on Windows."
            )
        return "Start with Windows is off. No registry change on this machine."
    import winreg

    exe = executable or sys.executable
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        )
    except OSError as exc:
        return f"Could not open the Windows Run key: {exc}"
    try:
        if enabled:
            command = startup_command(exe)
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)
            return "JoyCon2Link will start with Windows."
        try:
            winreg.DeleteValue(key, VALUE_NAME)
        except OSError:
            pass
        return "Removed the Windows startup entry."
    finally:
        winreg.CloseKey(key)
