"""Sideways grip for one Joy-Con.

A horizontal Joy-Con is rotated so the SL/SR rail is the top edge (the
bumpers) and the stick sits on the left. Left and right Joy-Cons turn
opposite ways to reach that grip.

The rotation is derived from the hardware-checked body frame:

  +Y toward the tip, +Z out of the buttons.
  On R, +X points away from the rail. On L, +X points toward the rail.

Rail-up (the new "nose up") has to land on wire z=+1, and buttons-up has to
stay wire y=-1. That is a +90° turn about Z for the left Joy-Con and a -90°
turn for the right, applied in the body frame before accel_map / gyro_map.

Stick +x/+y are the calibrator's right/up. They rotate with the same turn.
Face buttons follow the diamond around that turn, and SL/SR become L/R.
The original shoulder and trigger bits are kept as well.

`TURNS` adds one more quarter turn per side on top of that, because an
emulator's idea of "sideways" is not always the console's. The face cluster
and the arrows are positions on a diamond, so every combination is the same
rotation arithmetic.
"""

from __future__ import annotations

from joycon2link.protocol.ids import Model
from joycon2link.protocol.report import Button

# Extra turn per side: the grip itself is already included.
TURNS = {"auto": 0, "off": 0, "cw": 1, "ccw": -1}

# Position around a diamond, clockwise from the top.
_NORTH, _EAST, _SOUTH, _WEST = 0, 1, 2, 3

# The right Joy-Con's cluster sits X north, A east, B south, Y west.
_FACE_POS = {Button.X: _NORTH, Button.A: _EAST, Button.B: _SOUTH, Button.Y: _WEST}
# The left Joy-Con's cluster is a d-pad in the same four places.
_ARROW_POS = {Button.UP: _NORTH, Button.RIGHT: _EAST, Button.DOWN: _SOUTH, Button.LEFT: _WEST}
# What the virtual pad reports at each of those four positions.
_VIRTUAL_AT = {_NORTH: Button.X, _EAST: Button.A, _SOUTH: Button.B, _WEST: Button.Y}

# Buttons that are not part of the face cluster or the rail.
_KEEP = (
    Button.MINUS,
    Button.PLUS,
    Button.HOME,
    Button.CAPTURE,
    Button.CHAT,
    Button.L,
    Button.R,
    Button.ZL,
    Button.ZR,
)


def extra_quarter(mode: str) -> int:
    return TURNS.get(str(mode or "auto").lower(), 0)


def grip_quarter(model: Model) -> int:
    """Body-frame quarter turns. +1 is +90° about the button axis."""

    if model is Model.LEFT:
        return 1
    if model is Model.RIGHT:
        return -1
    return 0


def rotate_stick(x: float, y: float, quarter: int) -> tuple[float, float]:
    """Rotate a stick vector about the button axis. +quarter is CCW."""

    quarter %= 4
    if quarter == 1:
        return (-y, x)
    if quarter == 2:
        return (-x, -y)
    if quarter == 3:
        return (y, -x)
    return (x, y)


def sideways_stick(model: Model, x: float, y: float, extra: int = 0) -> tuple[float, float]:
    return rotate_stick(x, y, grip_quarter(model) + extra)


def remap_sideways_buttons(model: Model, buttons: Button, extra: int = 0) -> Button:
    """Map one Joy-Con's bits onto a horizontal pad. Pro reports pass through."""

    if model not in (Model.LEFT, Model.RIGHT):
        return buttons
    out = Button(0)
    for bit in _KEEP:
        if buttons & bit:
            out |= bit
    # The grip turns R one way and L the other, so both end up nose-up.
    turn = (1 if model is Model.RIGHT else -1) + extra
    cluster = _FACE_POS if model is Model.RIGHT else _ARROW_POS
    for bit, position in cluster.items():
        if buttons & bit:
            out |= _VIRTUAL_AT[(position + turn) % 4]
    if model is Model.RIGHT:
        rail = ((Button.SR_R, Button.L), (Button.SL_R, Button.R), (Button.STICK_R, Button.STICK_L))
    else:
        rail = ((Button.SL_L, Button.L), (Button.SR_L, Button.R), (Button.STICK_L, Button.STICK_L))
    for source, dest in rail:
        if buttons & source:
            out |= dest
    return out


def steer_axis(values: tuple[float, float, float], axis: str, invert: bool = False) -> tuple[float, float, float]:
    """Move one motion axis onto roll, which is where emulators steer from.

    A wheel turns about the axis sticking out of its face. Which of our three
    axes that lands on depends on how the pad sits in the shell, so the user
    picks the one that steers and the tuple is permuted to match.
    """

    slot = {"pitch": 0, "yaw": 1, "roll": 2}.get(str(axis).lower(), 2)
    out = [values[0], values[1], values[2]]
    out[2], out[slot] = out[slot], out[2]
    if invert:
        out[2] = -out[2]
    return (out[0], out[1], out[2])
