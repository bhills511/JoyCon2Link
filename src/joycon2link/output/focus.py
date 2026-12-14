"""Focus-aware hand-off between Lichii Direct and the virtual Xbox pad.

With Lichii Direct on, the Joy-Cons reach Lichii natively and Steam (or any
other app) sees the virtual Xbox pad. Without a hand-off both get the same
input. Many people run Lichii from Steam as a non-Steam game, for the library
and the Steam overlay, so the overlay still needs a working pad over Lichii.

Routes, chosen from the foreground window:

* "lichii": a Lichii* process is in front. Lichii Direct is live. The Xbox
  pad is idle except Guide: a short Home press sends a Guide tap, so Steam opens
  its overlay over Lichii. While Steam is not running Home simply goes to
  Lichii.
* "overlay": after that Home tap the overlay is assumed open, so the Xbox pad
  gets the full Joy-Cons (navigate the overlay) and Lichii Direct is neutral.
  The next short Home press sends Guide again (closes the overlay) and hands
  control back to Lichii. Holding Home for HOME_LONG_S or longer returns to
  Lichii without a Guide tap, which recovers if the overlay was closed another
  way (B, mouse). Switching windows also ends overlay mode.
* "pad": any other window is in front. The Xbox pad is fully live and Lichii
  Direct is neutral (connected, no buttons, centred sticks, no motion).

Capture + Home while Lichii is in front sends HOME to Lichii (the Switch HOME
menu) instead of Guide.

The Steam overlay draws inside the game's window, and Steam exposes no public
"overlay open" signal, so overlay mode follows the Home taps.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import replace
from typing import Callable

from joycon2link.output.pad import PadState
from joycon2link.protocol.report import Button

log = logging.getLogger(__name__)

HOME = int(Button.HOME)
CAPTURE = int(Button.CAPTURE)
HOME_LONG_S = 0.8
GUIDE_TAP_S = 0.15
FOREGROUND_POLL_S = 0.15

ROUTE_LICHII = "lichii"
ROUTE_OVERLAY = "overlay"
ROUTE_PAD = "pad"


def is_lichii_exe(name: str | None) -> bool:
    if not name:
        return False
    base = os.path.basename(name.replace("\\", "/")).lower()
    return base.startswith("lichii")


def foreground_exe() -> str | None:
    """Image name of the foreground window's process, or None (Windows only)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        k32.OpenProcess.restype = wintypes.HANDLE
        handle = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if not k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return None
            return os.path.basename(buf.value)
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return None


def handoff_active(cfg_value: bool, direct_active: bool) -> bool:
    """The hand-off only means something while Lichii Direct is on."""
    return bool(cfg_value) and direct_active


class FocusHandoff:
    def __init__(
        self,
        *,
        steam: Callable[[], bool] = lambda: True,
        foreground: Callable[[], str | None] = foreground_exe,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._steam = steam
        self._foreground = foreground
        self._clock = clock
        self._polled = -1e9
        self._exe: str | None = None
        self.lichii_front = False
        self.overlay = False
        self._buttons = [0, 0]
        self._home_down_at: float | None = None
        self._home_chord = False
        self._guide_until = 0.0
        self._route_logged: str | None = None

    # --- inputs -----------------------------------------------------------
    def poll(self, force: bool = False) -> None:
        now = self._clock()
        if not force and now - self._polled < FOREGROUND_POLL_S:
            return
        self._polled = now
        exe = self._foreground()
        front = is_lichii_exe(exe)
        if front != self.lichii_front:
            self.lichii_front = front
            if self.overlay:
                self.overlay = False
            self._home_down_at = None
            self._home_chord = False
        self._exe = exe
        self._log_route()

    def observe(self, side: int, buttons: int) -> None:
        """Feed one hand's buttons (side 0 left, 1 right) on every report."""
        self.poll()
        side = 1 if side else 0
        before = self._buttons[0] | self._buttons[1]
        self._buttons[side] = int(buttons)
        after = self._buttons[0] | self._buttons[1]
        if not self.lichii_front or not self._steam():
            self._home_down_at = None
            self._home_chord = False
            if self.overlay and not self._steam():
                self.overlay = False
                self._log_route()
            return
        now = self._clock()
        pressed = bool(after & HOME) and not (before & HOME)
        released = bool(before & HOME) and not (after & HOME)
        if pressed:
            if after & CAPTURE and not self.overlay:
                self._home_chord = True
            else:
                self._home_down_at = now
        elif released:
            if self._home_chord:
                self._home_chord = False
            elif self._home_down_at is not None:
                held = now - self._home_down_at
                self._home_down_at = None
                if held < HOME_LONG_S:
                    self._guide_until = now + GUIDE_TAP_S
                    self.overlay = not self.overlay
                    log.info("focus hand-off: Home tap sent as Guide; %s",
                             "Steam overlay assumed open, Xbox pad now drives it" if self.overlay
                             else "back to Lichii")
                else:
                    if self.overlay:
                        log.info("focus hand-off: Home held, back to Lichii (no Guide)")
                    self.overlay = False
                self._log_route()

    # --- outputs ----------------------------------------------------------
    @property
    def route(self) -> str:
        if not self.lichii_front:
            return ROUTE_PAD
        return ROUTE_OVERLAY if self.overlay else ROUTE_LICHII

    def direct_live(self) -> bool:
        return self.route == ROUTE_LICHII

    def direct_buttons(self, buttons: int) -> int | None:
        """Buttons for Lichii Direct, or None for neutral."""
        if not self.direct_live():
            return None
        if not self._steam():
            return int(buttons)
        if self._home_chord:
            return int(buttons) & ~CAPTURE
        return int(buttons) & ~HOME

    def guide_active(self) -> bool:
        return self._clock() < self._guide_until

    def filter_pad(self, state: PadState, *, guide: bool = True) -> PadState:
        route = self.route
        if route == ROUTE_PAD:
            return state
        if route == ROUTE_OVERLAY:
            out = replace(state)
        else:
            out = PadState()
        out.home = bool(guide and self.guide_active())
        return out

    def filter_targets(
        self, combined: PadState | None, devices: dict[str, PadState]
    ) -> tuple[PadState | None, dict[str, PadState]]:
        if self.route == ROUTE_PAD:
            return combined, devices
        guide_on_devices = combined is None
        new_combined = None if combined is None else self.filter_pad(combined)
        new_devices = {key: self.filter_pad(state, guide=guide_on_devices) for key, state in devices.items()}
        return new_combined, new_devices

    def status(self) -> str:
        return {
            ROUTE_PAD: "other app in front: Xbox pad live, Lichii Direct idle",
            ROUTE_LICHII: "Lichii in front: Lichii Direct live, Xbox pad Guide only (Home)",
            ROUTE_OVERLAY: "Steam overlay over Lichii: Xbox pad live, Lichii Direct idle",
        }[self.route]

    def _log_route(self) -> None:
        route = self.route
        if route != self._route_logged:
            self._route_logged = route
            log.info("focus hand-off: %s (foreground %s)", self.status(), self._exe or "unknown")
