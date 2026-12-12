"""Raw Joy-Con IMU to the cemuhook DS4 frame.

The axis strings below were checked on Joy-Con 2 hardware (2026-12-04):

  accel_map (-x, -z, +y)
    flat, buttons up  -> wire y = -1
    tip up            -> wire z = +1   (body +Y; the accelerometer reads +Y)
    SL/SR rail down   -> wire x = +1 on L and -1 on R

  gyro_map (+x, -z, +y)
    Yuzu / Eden udp_client consumes gyro as (pitch, roll, -yaw) and accel as
    (x, -z, y). Because of that client, DSU roll and yaw are opposite the
    right-hand rule. The previous signs (the pure pseudovector image of the
    accel map, which would put a minus on yaw the other way) caused phantom
    punches in Switch Sports. These signs are the ones that played correctly.

The accel basis change has determinant -1 (a reflection). A right-handed gyro
map would be -M. The verified gyro_map is that image with the yaw sign kept
as -z, which is what the emulator's negated yaw expects. gyro_gain and the
axis-map strings still let a session flip one axis without a code change.

Body frame implied by those poses (same raw axes on L and R; the rail-down
sign differs because the two IMUs are mounted as mirrors):
  +Y toward the tip, +Z out of the button face.
  On R, +X points away from the SL/SR rail. On L, +X points toward the rail.
"""

from __future__ import annotations

from dataclasses import dataclass

from joycon2link.protocol.ids import ACCEL_LSB_PER_G, GYRO_DPS_PER_LSB

Vec3 = tuple[float, float, float]
Raw3 = tuple[int, int, int]

_AXIS = {"x": 0, "y": 1, "z": 2}


def parse_axis(spec: str) -> tuple[int, int]:
    text = spec.strip().lower()
    if not text or text[-1] not in _AXIS:
        raise ValueError(f"axis map entry {spec!r} must look like -x, +y, or z")
    sign = -1 if text[0] == "-" else 1
    return sign, _AXIS[text[-1]]


def apply_map(raw: Vec3, mapping: tuple[str, str, str]) -> Vec3:
    out = []
    for spec in mapping:
        sign, index = parse_axis(spec)
        out.append(sign * raw[index])
    return (out[0], out[1], out[2])


def rotate_z(vector: Vec3, quarter: int) -> Vec3:
    """Rotate about +Z (out of the button face) by quarter * 90 degrees.

    quarter +1 is right-handed +90°. -1 is the opposite turn. 0 leaves it.
    """

    quarter = quarter % 4
    x, y, z = vector
    if quarter == 1:
        return (-y, x, z)
    if quarter == 2:
        return (-x, -y, z)
    if quarter == 3:
        return (y, -x, z)
    return (x, y, z)


@dataclass(frozen=True)
class MotionSample:
    accel_g: Vec3
    pitch_dps: float
    yaw_dps: float
    roll_dps: float


@dataclass(frozen=True)
class MotionConfig:
    accel_lsb_per_g: float = ACCEL_LSB_PER_G
    gyro_dps_per_lsb: float = GYRO_DPS_PER_LSB
    gyro_gain: float = 1.0
    # Wire X, Y, Z from the body frame.
    accel_map: tuple[str, str, str] = ("-x", "-z", "+y")
    # Pitch, yaw, roll. Hardware-checked 2026-12-04 against Yuzu/Eden
    # udp_client, which uses gyro (pitch, roll, -yaw). See the module note.
    gyro_map: tuple[str, str, str] = ("+x", "-z", "+y")


def convert_scaled(
    accel_g: Vec3,
    gyro_dps: Vec3,
    config: MotionConfig | None = None,
    *,
    sideways_quarter: int = 0,
) -> MotionSample:
    """Map body-frame g and °/s (bias already removed) into the cemuhook frame."""

    config = config or MotionConfig()
    accel_g = rotate_z(accel_g, sideways_quarter)
    gyro_dps = rotate_z(gyro_dps, sideways_quarter)
    wire_accel = apply_map(accel_g, config.accel_map)
    pitch, yaw, roll = apply_map(gyro_dps, config.gyro_map)
    return MotionSample(accel_g=wire_accel, pitch_dps=pitch, yaw_dps=yaw, roll_dps=roll)


def convert_motion(
    accel_raw: Raw3,
    gyro_raw: Raw3,
    config: MotionConfig | None = None,
    *,
    gyro_bias_dps: Vec3 = (0.0, 0.0, 0.0),
    sideways_quarter: int = 0,
) -> MotionSample:
    config = config or MotionConfig()
    accel_g = tuple(v / config.accel_lsb_per_g for v in accel_raw)
    gyro_dps = tuple(
        v * config.gyro_dps_per_lsb * config.gyro_gain - gyro_bias_dps[i]
        for i, v in enumerate(gyro_raw)
    )
    # Bias is in the body frame, before the grip rotation inside convert_scaled.
    return convert_scaled(
        accel_g, gyro_dps, config, sideways_quarter=sideways_quarter
    )
