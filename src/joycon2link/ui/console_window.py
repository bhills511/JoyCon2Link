"""Optional console for a windowed Windows build.

PyInstaller is built with the console off, so sys.stdout is None until the
user asks for one. AllocConsole / FreeConsole are Windows-only. Other
platforms keep logging in the log file.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import sys

_HANDLER_FLAG = "_joycon2link_console"


def configure_process_logging(path) -> None:
    """File log always. A stream handler only when a console already exists."""

    handlers: list[logging.Handler] = [
        RotatingFileHandler(path, maxBytes=4 * 1024 * 1024, backupCount=3, encoding="utf-8"),
    ]
    stream = sys.stderr if sys.stderr is not None else sys.stdout
    if stream is not None:
        handlers.append(logging.StreamHandler(stream))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def set_console_visible(enabled: bool) -> str:
    """Show or hide a console and point the root logger at it.

    Returns a short status line. On non-Windows this is a no-op message.
    """

    if sys.platform != "win32":
        return "A live console window is only available on Windows."
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    root = logging.getLogger()
    if enabled:
        if not kernel.GetConsoleWindow():
            if not kernel.AllocConsole():
                return "Could not open a console window."
        stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout = stdout
        sys.stderr = stdout
        if not any(getattr(handler, _HANDLER_FLAG, False) for handler in root.handlers):
            handler = logging.StreamHandler(stdout)
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
            setattr(handler, _HANDLER_FLAG, True)
            root.addHandler(handler)
        return "Console opened."
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_FLAG, False):
            root.removeHandler(handler)
            handler.close()
    kernel.FreeConsole()
    sys.stdout = None
    sys.stderr = None
    return "Console closed."


def hidden_subprocess_kwargs() -> dict:
    """Flags that keep a child process from flashing a console window."""

    if sys.platform != "win32":
        return {}
    import subprocess

    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0  # SW_HIDE
    return {"startupinfo": info, "creationflags": 0x08000000}  # CREATE_NO_WINDOW


def open_log_file(path) -> str:
    """Show the log in the default editor without a console owned by us."""

    import os
    import subprocess

    text = str(path)
    if sys.platform == "win32":
        os.startfile(text)  # type: ignore[attr-defined]
        return text
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, text], **hidden_subprocess_kwargs())
    return text
