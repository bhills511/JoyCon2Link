"""Hold a pair of buttons to switch grip, e.g. dual pad to one Joy-Con per player.

SL and SR sit on the rail and are only used while the Joy-Con is sideways, so
holding both is a deliberate act in either grip and never happens during play.
The same physical bits are watched whatever the grip, because this reads the
report before any sideways remapping.
"""

from __future__ import annotations

DEFAULT_BUTTONS = "sl+sr"


def _bits(buttons: int, name: str) -> bool:
    """SL/SR are reported per side; either rail button counts for that side."""

    from joycon2link.protocol.report import Button

    mask = Button(buttons)
    left = Button.SL_L | Button.SR_L
    right = Button.SL_R | Button.SR_R
    if name == "sl+sr":
        return (mask & left) == left or (mask & right) == right
    if name == "capture":
        return bool(mask & (Button.CAPTURE | Button.CHAT))
    if name == "stick":
        return bool(mask & (Button.STICK_L | Button.STICK_R))
    return False


class ModeGesture:
    """Fires once per hold, and not again until the buttons come back up."""

    def __init__(self, hold_s: float = 1.2, buttons: str = DEFAULT_BUTTONS) -> None:
        self.hold_s = float(hold_s)
        self.buttons = buttons
        self._started: float | None = None
        self._armed = True

    def reset(self) -> None:
        self._started = None
        self._armed = True

    def feed(self, buttons: int, now: float) -> bool:
        down = _bits(buttons, self.buttons)
        if not down:
            self._started = None
            self._armed = True
            return False
        if not self._armed:
            return False
        if self._started is None:
            self._started = now
            return False
        if now - self._started >= max(0.2, self.hold_s):
            self._armed = False
            self._started = None
            return True
        return False

    def progress(self, buttons: int, now: float) -> float:
        """0..1, so the UI can show the hold filling up."""

        if not _bits(buttons, self.buttons) or self._started is None:
            return 0.0
        return max(0.0, min(1.0, (now - self._started) / max(0.2, self.hold_s)))
