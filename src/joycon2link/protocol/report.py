"""Decode the common Joy-Con 2 BLE input notification.

The notification is USB input report 0x05 with the report id removed.
Default field offsets follow ndeadly hid_reports.md, which agree with the
joycon2android measurements for buttons (once the documented uint32 base is
taken into account), sticks at 0x0A, and the IMU at 0x30.

joycon2cpp's README places the sticks at 0x08. That layout is selectable with
stick_offset but is not the default. IMU offsets agree across those sources.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntFlag

from joycon2link.protocol.mouse import MouseSample, parse_mouse


class Button(IntFlag):
    """Bits of the little-endian button word at offset 0x04.

    joycon2android lists the same bits as a uint32 at offset 0x03, which shifts
    every mask by 8. Y = 0x00000100 in that write-up is byte 0x04 bit 0 here.
    """

    Y = 0x00000001
    X = 0x00000002
    B = 0x00000004
    A = 0x00000008
    SR_R = 0x00000010
    SL_R = 0x00000020
    R = 0x00000040
    ZR = 0x00000080
    MINUS = 0x00000100
    PLUS = 0x00000200
    STICK_R = 0x00000400
    STICK_L = 0x00000800
    HOME = 0x00001000
    CAPTURE = 0x00002000
    CHAT = 0x00004000
    DOWN = 0x00010000
    UP = 0x00020000
    RIGHT = 0x00040000
    LEFT = 0x00080000
    SR_L = 0x00100000
    SL_L = 0x00200000
    L = 0x00400000
    ZL = 0x00800000
    GR = 0x01000000
    GL = 0x02000000


@dataclass(frozen=True)
class InputReport:
    counter: int
    buttons: Button
    left_stick: tuple[int, int] | None
    right_stick: tuple[int, int] | None
    accel: tuple[int, int, int] | None
    gyro: tuple[int, int, int] | None
    battery_mv: int | None
    charging_state: int | None
    temperature_raw: int | None
    mouse: MouseSample | None = None

    @property
    def imu_present(self) -> bool:
        return self.accel is not None and self.gyro is not None


def unpack_stick(raw: bytes) -> tuple[int, int]:
    """12-bit X then 12-bit Y, little-endian, as measured by joycon2android."""

    if len(raw) < 3:
        raise ValueError("stick field is 3 bytes")
    value = raw[0] | (raw[1] << 8) | (raw[2] << 16)
    return value & 0xFFF, (value >> 12) & 0xFFF


def _i16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little", signed=True)


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little", signed=False)


def parse_input_report(
    data: bytes,
    *,
    stick_offset: int = 0x0A,
    imu_offset: int = 0x30,
) -> InputReport:
    if len(data) < 8:
        raise ValueError(f"input report too short ({len(data)} bytes)")
    counter = int.from_bytes(data[0:4], "little")
    if len(data) >= 8:
        buttons = Button(int.from_bytes(data[4:8], "little") & 0x03FFFFFF)
    else:
        buttons = Button(0)

    left = right = None
    if len(data) >= stick_offset + 6:
        left = unpack_stick(data[stick_offset : stick_offset + 3])
        right = unpack_stick(data[stick_offset + 3 : stick_offset + 6])

    battery = charging = temperature = None
    # These sit at fixed offsets in the common report, ahead of the IMU.
    if len(data) >= 0x22:
        battery = _u16(data, 0x1F)
        charging = data[0x21]
    if len(data) >= 0x30:
        temperature = _i16(data, 0x2E)

    accel = gyro = None
    if len(data) >= imu_offset + 12:
        accel = (
            _i16(data, imu_offset),
            _i16(data, imu_offset + 2),
            _i16(data, imu_offset + 4),
        )
        gyro = (
            _i16(data, imu_offset + 6),
            _i16(data, imu_offset + 8),
            _i16(data, imu_offset + 10),
        )

    return InputReport(
        counter=counter,
        buttons=buttons,
        left_stick=left,
        right_stick=right,
        accel=accel,
        gyro=gyro,
        battery_mv=battery,
        charging_state=charging,
        temperature_raw=temperature,
        mouse=parse_mouse(data),
    )
