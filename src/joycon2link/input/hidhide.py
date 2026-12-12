"""Optional HidHide cloak so a game does not also see the physical pad.

Absent on this machine, or not installed on Windows, is a note, not a failure.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def hidhide_cli() -> Path | None:
    if sys.platform != "win32":
        return None
    roots = [
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ]
    relative = Path("Nefarius Software Solutions") / "HidHide" / "x64" / "HidHideCLI.exe"
    for root in roots:
        if not root:
            continue
        candidate = Path(root) / relative
        if candidate.is_file():
            return candidate
    return None


def hidhide_status() -> str:
    if sys.platform != "win32":
        return "HidHide is a Windows driver. This machine does not cloak HID devices."
    cli = hidhide_cli()
    if cli is None:
        return (
            "HidHide is not installed. Games will also see the physical pad. "
            "Install HidHide and turn it on in Settings if that double-input matters."
        )
    return f"HidHide CLI found at {cli}"


def hidhide_plan(exe: str, device_path: str, *, hide: bool) -> list[list[str]]:
    """CLI argv lists. Whitelist this program, then hide or show one device."""

    if hide:
        return [
            ["--app-reg", exe],
            ["--dev-hide", device_path],
            ["--cloak-on"],
        ]
    return [["--dev-unhide", device_path]]


def program_exe() -> str:
    """The process HidHide must still allow to see the physical pad."""

    return sys.executable


def hidhide_set(device_path: str, hide: bool, exe: str | None = None) -> str:
    """Hide or show one physical device. Never raises."""

    cli = hidhide_cli()
    if cli is None:
        return hidhide_status()
    import subprocess

    from joycon2link.ui.console_window import hidden_subprocess_kwargs

    hidden = hidden_subprocess_kwargs()
    try:
        for args in hidhide_plan(exe or program_exe(), device_path, hide=hide):
            subprocess.run([str(cli), *args], check=False, timeout=5, capture_output=True, **hidden)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"HidHide did not change {device_path} ({exc}). The physical pad stays as it was."
    if hide:
        return f"HidHide is hiding {device_path} from other programs. This app stays on the allow list."
    return f"HidHide is no longer hiding {device_path}."


def hidhide_cloak(device_paths: list[str]) -> str:
    """Ask HidHide to hide these device paths. Never raises."""

    cli = hidhide_cli()
    if cli is None:
        return hidhide_status()
    import subprocess

    from joycon2link.ui.console_window import hidden_subprocess_kwargs

    hidden = hidden_subprocess_kwargs()
    try:
        subprocess.run([str(cli), "--cloak-on"], check=False, timeout=5, capture_output=True, **hidden)
        for path in device_paths:
            subprocess.run(
                [str(cli), "--dev-hide", path],
                check=False,
                timeout=5,
                capture_output=True,
                **hidden,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"HidHide did not hide the pad ({exc}). The physical device stays visible."
    if not device_paths:
        return "HidHide cloak is on. No device path was passed."
    return f"Asked HidHide to hide {len(device_paths)} device path(s)."
