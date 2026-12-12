"""Logical gamepad state shared by ViGEm and the tests.

Face buttons follow the Nintendo label, not the physical position on an Xbox
pad: Joy-Con A becomes Xbox A. Eden's default Xbox profile then matches the
letter printed on the controller. DS4 uses Cross for A, Circle for B, Square
for Y, Triangle for X, which is the usual south-confirm PC layout. If a DS4
profile in the emulator feels swapped, fix it in the emulator's mapping.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from joycon2link.protocol.report import Button


@dataclass
class PadState:
    a: bool = False
    b: bool = False
    x: bool = False
    y: bool = False
    l: bool = False
    r: bool = False
    zl: bool = False
    zr: bool = False
    plus: bool = False
    minus: bool = False
    home: bool = False
    capture: bool = False
    stick_l: bool = False
    stick_r: bool = False
    up: bool = False
    down: bool = False
    left: bool = False
    right: bool = False
    left_stick: tuple[float, float] = (0.0, 0.0)
    right_stick: tuple[float, float] = (0.0, 0.0)

    def pressed_names(self) -> set[str]:
        names = {
            "a",
            "b",
            "x",
            "y",
            "l",
            "r",
            "zl",
            "zr",
            "plus",
            "minus",
            "home",
            "capture",
            "stick_l",
            "stick_r",
            "up",
            "down",
            "left",
            "right",
        }
        return {name for name in names if getattr(self, name)}


def empty_pad() -> PadState:
    return PadState()


def _or_button(state: PadState, buttons: Button, model_is_left: bool, model_is_right: bool) -> None:
    # Each Joy-Con only sets its own bits. OR-ing is safe for a pair and for a
    # Pro Controller, which sets both sides in one report.
    if buttons & Button.A:
        state.a = True
    if buttons & Button.B:
        state.b = True
    if buttons & Button.X:
        state.x = True
    if buttons & Button.Y:
        state.y = True
    if buttons & (Button.L | Button.ZL):
        state.l = state.l or bool(buttons & Button.L)
        state.zl = state.zl or bool(buttons & Button.ZL)
    if buttons & (Button.R | Button.ZR):
        state.r = state.r or bool(buttons & Button.R)
        state.zr = state.zr or bool(buttons & Button.ZR)
    # The two rail buttons stay reachable in the grips that do not turn them
    # into bumpers: SL is the upper one, SR the lower one, on either hand.
    if buttons & (Button.SL_L | Button.SL_R):
        state.l = True
    if buttons & (Button.SR_L | Button.SR_R):
        state.r = True
    if buttons & Button.PLUS:
        state.plus = True
    if buttons & Button.MINUS:
        state.minus = True
    if buttons & Button.HOME:
        state.home = True
    if buttons & Button.CAPTURE:
        state.capture = True
    if buttons & Button.STICK_L:
        state.stick_l = True
    if buttons & Button.STICK_R:
        state.stick_r = True
    if buttons & Button.UP:
        state.up = True
    if buttons & Button.DOWN:
        state.down = True
    if buttons & Button.LEFT:
        state.left = True
    if buttons & Button.RIGHT:
        state.right = True
    del model_is_left, model_is_right


@dataclass
class HoldExtender:
    """Keep a press visible for at least min_hold_s.

    A 7.5 ms radio can deliver a tap and its release in one burst. Games that
    sample at 60 Hz miss that. joycon2android holds a press for 34 ms for the
    same reason; the prior Joy2Win app did too.
    """

    min_hold_s: float = 0.034
    _down_since: dict[str, float] = field(default_factory=dict)

    def apply(self, state: PadState, now: float) -> PadState:
        live = state.pressed_names()
        held = PadState(
            left_stick=state.left_stick,
            right_stick=state.right_stick,
        )
        names = live | set(self._down_since)
        for name in names:
            if name in live:
                self._down_since.setdefault(name, now)
                setattr(held, name, True)
                continue
            started = self._down_since.get(name)
            if started is not None and (now - started) < self.min_hold_s:
                setattr(held, name, True)
            else:
                self._down_since.pop(name, None)
        return held


def vigem_stick(kind: str, x: float, y: float) -> tuple[float, float]:
    """vgamepad's DS4 Y axis is inverted relative to its Xbox axis. +y is up."""

    if kind == "ds4":
        return x, -y
    return x, y
