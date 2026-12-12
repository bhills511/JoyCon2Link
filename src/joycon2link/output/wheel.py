"""Work out which motion axis steers, by measuring the grip instead of assuming it.

A wheel shell holds the Joy-Con at whatever angle it likes: the rail can end
up on the bottom edge, the buttons can face a little up or down, and the two
Joy-Cons are mirror images of each other. Mario Kart's tilt control steers
from gravity, so the axis that carries "wheel tilted left" is a property of
the grip, not of the protocol.

Record three poses - level, tilted fully left, tilted fully right - and the
axis is whichever one moves most between the two extremes, with the sign
taken from the direction. That lands the answer on an index into the motion
tuple, which is what `steer_axis` moves onto roll.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WheelPose:
    accel: tuple[float, float, float]
    gyro: tuple[float, float, float]


@dataclass(frozen=True)
class WheelResult:
    axis: str  # pitch | yaw | roll, as `steer_axis` names it
    invert: bool
    swing: float  # how far the winning axis moved, for the "did that work?" check
    level_tilt: float


_AXIS_NAMES = ("pitch", "yaw", "roll")


def _sub(left: tuple[float, float, float], right: tuple[float, float, float]) -> tuple[float, ...]:
    return tuple(a - b for a, b in zip(left, right))


def derive(level: WheelPose, tilt_left: WheelPose, tilt_right: WheelPose) -> WheelResult | None:
    """Pick the axis that separates a left tilt from a right tilt.

    Gravity is the signal, so this reads accel: a left tilt and a right tilt
    must move one component in opposite directions. Gyro is the fallback for
    grips that pivot without much gravity change.
    """

    delta = _sub(tilt_left.accel, tilt_right.accel)
    swing = [abs(value) for value in delta]
    index = max(range(3), key=lambda i: swing[i])
    if swing[index] < 0.25:
        spin = _sub(tilt_left.gyro, tilt_right.gyro)
        swing = [abs(value) for value in spin]
        index = max(range(3), key=lambda i: swing[i])
        delta = spin
        if swing[index] < 5.0:
            return None
    # Left tilt must read positive on the chosen axis; flip if it does not.
    invert = delta[index] < 0
    level = level.accel[index] if abs(level.accel[index]) > 0.05 else 0.0
    return WheelResult(
        axis=_AXIS_NAMES[index],
        invert=invert,
        swing=swing[index],
        level_tilt=level,
    )
