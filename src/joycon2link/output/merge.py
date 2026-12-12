"""Merge Joy-Con reports into one pad, and build one DSU sample per hand."""

from __future__ import annotations

from dataclasses import dataclass

from joycon2link.dsu.codec import (
    BTN_A,
    BTN_B,
    BTN_DOWN,
    BTN_L1,
    BTN_L2,
    BTN_L3,
    BTN_LEFT,
    BTN_OPTIONS,
    BTN_R1,
    BTN_R2,
    BTN_R3,
    BTN_RIGHT,
    BTN_SHARE,
    BTN_UP,
    BTN_X,
    BTN_Y,
    MODEL_FULL_GYRO,
    MODEL_NONE,
    PadSample,
)
from joycon2link.output.pad import PadState, _or_button
from joycon2link.protocol.ids import Model
from joycon2link.protocol.motion import MotionSample
from joycon2link.protocol.sticks import stick_byte


@dataclass
class Hand:
    model: Model
    buttons: int
    stick: tuple[float, float]
    motion: MotionSample | None
    mac: bytes
    battery: int
    connected: bool = True


def _analog(pressed: bool) -> int:
    return 255 if pressed else 0


def merge_hands(hands: list[Hand]) -> PadState:
    state = PadState()
    for hand in hands:
        if not hand.connected:
            continue
        from joycon2link.protocol.report import Button

        _or_button(
            state,
            Button(hand.buttons),
            hand.model is Model.LEFT,
            hand.model is Model.RIGHT,
        )
        if hand.model is Model.LEFT:
            state.left_stick = hand.stick
        elif hand.model is Model.RIGHT:
            state.right_stick = hand.stick
        elif hand.model in (Model.PRO, Model.GAMECUBE):
            # Pro reports both sticks. `stick` is the left one; the right one
            # is carried in a parallel field via buttons path. See HandPair.
            state.left_stick = hand.stick
    return state


@dataclass
class HandPair:
    """A Pro Controller contributes two sticks. Joy-Cons contribute one."""

    model: Model
    buttons: int
    left_stick: tuple[float, float]
    right_stick: tuple[float, float]
    motion: MotionSample | None
    mac: bytes
    battery: int
    connected: bool = True


def merge_pairs(hands: list[HandPair]) -> PadState:
    state = PadState()
    from joycon2link.protocol.report import Button

    for hand in hands:
        if not hand.connected:
            continue
        _or_button(state, Button(hand.buttons), False, False)
        if hand.model is Model.LEFT:
            state.left_stick = hand.left_stick
        elif hand.model is Model.RIGHT:
            state.right_stick = hand.right_stick
        else:
            state.left_stick = hand.left_stick
            state.right_stick = hand.right_stick
    return state


def dsu_from_hand(
    hand: HandPair,
    slot: int,
    *,
    timestamp_us: int,
    packet_number: int = 0,
    mirror_stick: bool = True,
    rail_buttons: int = 0,
) -> PadSample:
    from joycon2link.protocol.report import Button

    buttons = Button(hand.buttons)
    b0 = 0
    b1 = 0
    if buttons & Button.LEFT:
        b0 |= BTN_LEFT
    if buttons & Button.DOWN:
        b0 |= BTN_DOWN
    if buttons & Button.RIGHT:
        b0 |= BTN_RIGHT
    if buttons & Button.UP:
        b0 |= BTN_UP
    if buttons & Button.PLUS:
        b0 |= BTN_OPTIONS
    if buttons & Button.STICK_R:
        b0 |= BTN_R3
    if buttons & Button.STICK_L:
        b0 |= BTN_L3
    if buttons & Button.MINUS:
        b0 |= BTN_SHARE
    # Label map: the bit named A is Nintendo A.
    if buttons & Button.X:
        b1 |= BTN_Y
    if buttons & Button.A:
        b1 |= BTN_B
    if buttons & Button.B:
        b1 |= BTN_A
    if buttons & Button.Y:
        b1 |= BTN_X
    if buttons & Button.R:
        b1 |= BTN_R1
    if buttons & Button.L:
        b1 |= BTN_L1
    if buttons & Button.ZR:
        b1 |= BTN_R2
    if buttons & Button.ZL:
        b1 |= BTN_L2
    # A native Joy-Con has two unused shoulder channels on its DSU slot.
    # Give its rail buttons distinct bindings without changing the virtual pad.
    if rail_buttons & Button.SL_L:
        b1 |= BTN_R1
    if rail_buttons & Button.SR_L:
        b1 |= BTN_R2
    if rail_buttons & Button.SL_R:
        b1 |= BTN_L1
    if rail_buttons & Button.SR_R:
        b1 |= BTN_L2
    motion = hand.motion
    accel = motion.accel_g if motion else (0.0, -1.0, 0.0)
    pitch = motion.pitch_dps if motion else 0.0
    yaw = motion.yaw_dps if motion else 0.0
    roll = motion.roll_dps if motion else 0.0
    left = hand.left_stick
    right = hand.right_stick
    # A lone Joy-Con's stick also drives the other axis of its own slot so a
    # client that only reads one side still sees it. The merged ViGEm pad does
    # not do this; each hand keeps its own side there.
    if mirror_stick and hand.model is Model.RIGHT and left == (0.0, 0.0):
        left = right
    if mirror_stick and hand.model is Model.LEFT and right == (0.0, 0.0):
        right = left
    return PadSample(
        slot=slot,
        connected=hand.connected,
        mac=hand.mac,
        battery=hand.battery,
        packet_number=packet_number,
        buttons0=b0,
        buttons1=b1,
        home=1 if buttons & Button.HOME else 0,
        touch=1 if buttons & Button.CAPTURE else 0,
        left_x=stick_byte(left[0]),
        left_y=stick_byte(left[1]),
        right_x=stick_byte(right[0]),
        right_y=stick_byte(right[1]),
        analog_dpad=(
            _analog(bool(buttons & Button.LEFT)),
            _analog(bool(buttons & Button.DOWN)),
            _analog(bool(buttons & Button.RIGHT)),
            _analog(bool(buttons & Button.UP)),
        ),
        analog_face=(
            # Spec order: Y, B, A, X, R1, L1, R2, L2. Bits use the same label map.
            _analog(bool(buttons & Button.X)),
            _analog(bool(buttons & Button.A)),
            _analog(bool(buttons & Button.B)),
            _analog(bool(buttons & Button.Y)),
            _analog(bool(buttons & Button.R)),
            _analog(bool(buttons & Button.L)),
            _analog(bool(buttons & Button.ZR)),
            _analog(bool(buttons & Button.ZL)),
        ),
        timestamp_us=timestamp_us,
        accel=accel,
        pitch=pitch,
        yaw=yaw,
        roll=roll,
        model=MODEL_FULL_GYRO if motion else MODEL_NONE,
    )
