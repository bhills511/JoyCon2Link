"""Inject mouse motion with SendInput.

Both targets use the same Windows call. A focused game that reads raw mouse
input receives these events, and the cursor moves as well. Windows has no
supported way to feed raw input to one window without also moving the pointer
unless a separate driver is installed. This program does not install one.

There is no public cemuhook / Eden field for a Switch 2 optical mouse.
`emulator_mouse_protocol` stays None until one exists.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes


def emulator_mouse_protocol() -> None:
    """No public emulator protocol for this sensor was found."""

    return None


class _MouseInput(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    )


class _Input(ctypes.Structure):
    _fields_ = (("type", wintypes.DWORD), ("mi", _MouseInput))


_INPUT_MOUSE = 0
_MOVE = 0x0001
_LEFTDOWN = 0x0002
_LEFTUP = 0x0004
_RIGHTDOWN = 0x0008
_RIGHTUP = 0x0010
_MIDDLEDOWN = 0x0020
_MIDDLEUP = 0x0040
_WHEEL = 0x0800
_WHEEL_DELTA = 120


class SendInputMouse:
    """Windows cursor / foreground raw-input injection. No-ops elsewhere."""

    def __init__(self) -> None:
        self.available = sys.platform == "win32"
        self.events: list[tuple] = []

    def move(self, dx: int, dy: int, *, target: str = "cursor") -> None:
        if dx == 0 and dy == 0:
            return
        self.events.append(("move", dx, dy, target))
        self._send(_MouseInput(dx, dy, 0, _MOVE, 0, None))

    def button(self, name: str, down: bool) -> None:
        flag = {
            ("left", True): _LEFTDOWN,
            ("left", False): _LEFTUP,
            ("right", True): _RIGHTDOWN,
            ("right", False): _RIGHTUP,
            ("middle", True): _MIDDLEDOWN,
            ("middle", False): _MIDDLEUP,
        }.get((name, down))
        if flag is None:
            return
        self.events.append(("button", name, down))
        self._send(_MouseInput(0, 0, 0, flag, 0, None))

    def wheel(self, steps: int) -> None:
        if steps == 0:
            return
        self.events.append(("wheel", steps))
        self._send(_MouseInput(0, 0, steps * _WHEEL_DELTA, _WHEEL, 0, None))

    def _send(self, mouse: _MouseInput) -> None:
        if not self.available:
            return
        event = _Input(_INPUT_MOUSE, mouse)
        ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event))
