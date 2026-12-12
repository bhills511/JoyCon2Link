"""Rotation that makes the current rest pose read flat in the wire frame.

R is applied after the axis map. Gyro (pitch, yaw, roll) is treated as the
wire-frame rate vector and rotated with the same matrix, so a later tilt
stays consistent with the new gravity. A pose that is already flat (0, -1, 0)
produces the identity.
"""

from __future__ import annotations

import math

Vec3 = tuple[float, float, float]
Mat3 = tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]

IDENTITY: Mat3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
FLAT: Vec3 = (0.0, -1.0, 0.0)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(vector: Vec3) -> Vec3:
    length = math.sqrt(_dot(vector, vector))
    if length < 1e-8:
        return FLAT
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _mul(left: Mat3, right: Mat3) -> Mat3:
    rows = []
    for row in left:
        rows.append(tuple(_dot(row, (right[0][col], right[1][col], right[2][col])) for col in range(3)))
    return (rows[0], rows[1], rows[2])


def rotation_from_to(src: Vec3, dst: Vec3) -> Mat3:
    """Matrix R with R @ src_hat = dst_hat. Rodrigues, plus a 180° fallback."""

    a = _norm(src)
    b = _norm(dst)
    cross = _cross(a, b)
    sine_sq = _dot(cross, cross)
    cosine = max(-1.0, min(1.0, _dot(a, b)))
    if cosine > 0.999999:
        return IDENTITY
    if sine_sq < 1e-12:
        # 180°. Pick an axis perpendicular to a.
        helper = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
        axis = _norm(_cross(a, helper))
        # R = 2 outer(axis) - I, which is a 180° rotation about axis.
        return (
            (2 * axis[0] * axis[0] - 1, 2 * axis[0] * axis[1], 2 * axis[0] * axis[2]),
            (2 * axis[1] * axis[0], 2 * axis[1] * axis[1] - 1, 2 * axis[1] * axis[2]),
            (2 * axis[2] * axis[0], 2 * axis[2] * axis[1], 2 * axis[2] * axis[2] - 1),
        )
    factor = (1.0 - cosine) / sine_sq
    skew = (
        (0.0, -cross[2], cross[1]),
        (cross[2], 0.0, -cross[0]),
        (-cross[1], cross[0], 0.0),
    )
    skew_sq = _mul(skew, skew)
    return (
        (
            1.0 + skew_sq[0][0] * factor,
            skew[0][1] + skew_sq[0][1] * factor,
            skew[0][2] + skew_sq[0][2] * factor,
        ),
        (
            skew[1][0] + skew_sq[1][0] * factor,
            1.0 + skew_sq[1][1] * factor,
            skew[1][2] + skew_sq[1][2] * factor,
        ),
        (
            skew[2][0] + skew_sq[2][0] * factor,
            skew[2][1] + skew_sq[2][1] * factor,
            1.0 + skew_sq[2][2] * factor,
        ),
    )


def apply_rotation(matrix: Mat3, vector: Vec3) -> Vec3:
    return (
        _dot(matrix[0], vector),
        _dot(matrix[1], vector),
        _dot(matrix[2], vector),
    )
