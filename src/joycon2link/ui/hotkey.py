"""Optional global hotkey that cycles the Joy-Con player layout.

Empty means off. On Windows the binding is RegisterHotKey, so it still fires
when the window is in the tray. Elsewhere the same text is an application
shortcut while JoyCon2Link is focused.
"""

from __future__ import annotations

import sys

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

_MODIFIERS = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
    "super": MOD_WIN,
}


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """Return (win32 modifier mask, virtual-key) or None when the text is empty or invalid."""

    raw = str(text or "").strip().lower()
    if not raw or raw in {"off", "none", "disabled"}:
        return None
    parts = [part.strip() for part in raw.replace(" ", "").split("+") if part.strip()]
    if not parts:
        return None
    modifiers = 0
    key = parts[-1]
    for part in parts[:-1]:
        bit = _MODIFIERS.get(part)
        if bit is None:
            return None
        modifiers |= bit
    vk = _virtual_key(key)
    if vk is None:
        return None
    return modifiers, vk


def register_win_hotkey(hwnd: int, spec: str) -> str:
    """Register a system-wide hotkey. No-op off Windows. Returns a short status."""

    parsed = parse_hotkey(spec)
    if parsed is None:
        unregister_win_hotkey(hwnd)
        return ""
    if sys.platform != "win32" or not hwnd:
        return "Layout hotkey works while JoyCon2Link is focused."
    import ctypes

    modifiers, vk = parsed
    unregister_win_hotkey(hwnd)
    ok = ctypes.windll.user32.RegisterHotKey(int(hwnd), 1, modifiers, vk)
    if not ok:
        return "Windows did not register that layout hotkey. It may already be in use."
    return "Layout hotkey is registered system-wide."


def unregister_win_hotkey(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    ctypes.windll.user32.UnregisterHotKey(int(hwnd), 1)


def _virtual_key(key: str) -> int | None:
    if len(key) == 1 and "a" <= key <= "z":
        return ord(key.upper())
    if len(key) == 1 and "0" <= key <= "9":
        return ord(key)
    if key.startswith("f") and key[1:].isdigit():
        number = int(key[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1
    named = {
        "space": 0x20,
        "tab": 0x09,
        "esc": 0x1B,
        "escape": 0x1B,
        "left": 0x25,
        "up": 0x26,
        "right": 0x27,
        "down": 0x28,
    }
    return named.get(key)
