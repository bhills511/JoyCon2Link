"""Per-controller mouse mode: scale deltas, map buttons, pause when lifted.

SendInput itself lives in output/win_mouse.py and only runs on Windows.
This module decides what to inject. Nothing here has been checked against a
real optical sensor.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from joycon2link.protocol.report import Button


CLICKS = ("left", "right", "middle", "wheel_up", "wheel_down")

# Vertical grip. The names are Button member names.
DEFAULT_CLICK_MAP = {
    "right": {
        "A": "left",
        "B": "right",
        "X": "middle",
        "ZR": "wheel_up",
        "ZL": "wheel_down",
    },
    "left": {
        "RIGHT": "left",
        "LEFT": "right",
        "UP": "middle",
        "L": "wheel_up",
        "ZL": "wheel_down",
    },
}


def scale_delta(dx: float, dy: float, sensitivity: float, acceleration: float) -> tuple[float, float]:
    """sensitivity 1, acceleration 1 leaves the delta unchanged.

    acceleration above 1 speeds up larger motions. 0 would stall; it is clamped.
    """

    acceleration = max(0.25, acceleration)
    sensitivity = max(0.0, sensitivity)
    magnitude = math.hypot(dx, dy)
    if magnitude == 0 or sensitivity == 0:
        return 0.0, 0.0
    gain = sensitivity * (magnitude ** (acceleration - 1.0))
    return dx * gain, dy * gain


@dataclass
class PointerAccumulator:
    sensitivity: float = 1.0
    acceleration: float = 1.0
    _fx: float = 0.0
    _fy: float = 0.0

    def feed(self, dx: float, dy: float) -> tuple[int, int]:
        sx, sy = scale_delta(dx, dy, self.sensitivity, self.acceleration)
        self._fx += sx
        self._fy += sy
        ix = math.trunc(self._fx)
        iy = math.trunc(self._fy)
        self._fx -= ix
        self._fy -= iy
        return ix, iy


def combo_held(button_names: set[str], combo: str) -> bool:
    parts = [part.strip().upper() for part in combo.replace("+", " ").split() if part.strip()]
    if not parts:
        return False
    # SL+SR matches SL_L/SL_R and SR_L/SR_R so one setting works on both hands.
    expanded = set(button_names)
    if any(name.startswith("SL_") for name in button_names):
        expanded.add("SL")
    if any(name.startswith("SR_") for name in button_names):
        expanded.add("SR")
    return all(part in expanded for part in parts)


def normalize_mouse_combo(combo: str) -> str:
    parts = combo.upper().replace("+", " ").split()
    valid = set(Button.__members__) | {"SL", "SR"}
    if not parts or any(part not in valid for part in parts):
        raise ValueError("Enter Joy-Con buttons such as SL + SR, L + UP, or STICK_L.")
    return "+".join(dict.fromkeys(parts)).lower()


@dataclass
class MouseSwitch:
    """Combo toggles the mode. Lift pauses motion without turning the mode off."""

    hold_s: float = 0.4
    active: bool = False
    _since: float | None = None
    _latched: bool = False

    def update(self, now: float, combo_down: bool) -> bool:
        """Return True when this call toggled the mode."""

        if not combo_down:
            self._since = None
            self._latched = False
            return False
        if self._latched:
            return False
        if self._since is None:
            self._since = now
            return False
        if (now - self._since) >= self.hold_s:
            self.active = not self.active
            self._latched = True
            return True
        return False


@dataclass
class ClickState:
    down: set[str] = field(default_factory=set)
    wheel_down: set[str] = field(default_factory=set)

    def edges(self, names: set[str], mapping: dict[str, str]) -> tuple[dict[str, bool], int]:
        """Return desired button levels and a wheel step (+1 up).

        A wheel notch is an edge, not a level: emitting one per report turned a
        held ZL into 133 notches a second.
        """

        wanted: dict[str, bool] = {"left": False, "right": False, "middle": False}
        wheels: set[str] = set()
        for name in names:
            action = mapping.get(name)
            if action in wanted:
                wanted[action] = True
            elif action in ("wheel_up", "wheel_down"):
                wheels.add(action)
        changed = {key: value for key, value in wanted.items() if (key in self.down) != value}
        self.down = {key for key, value in wanted.items() if value}
        fresh = wheels - self.wheel_down
        self.wheel_down = wheels
        wheel = (1 if "wheel_up" in fresh else 0) - (1 if "wheel_down" in fresh else 0)
        return changed, wheel


def suppressed_names(mapping: dict[str, str]) -> set[str]:
    return set(mapping)
