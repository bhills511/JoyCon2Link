"""HID report parsers for pads Windows pairs on its own radio.

DS4 and the classic Switch Pro / Joy-Con 1 speak HID, not the Joy-Con 2
BLE common report. Scales and axis maps below are the published ones.
They are not checked on hardware in this project. A short or third-party
report simply omits motion instead of failing the pad.
"""

from __future__ import annotations

from dataclasses import dataclass

from joycon2link.protocol.motion import apply_map
from joycon2link.protocol.report import Button

# Sony DualShock 4. USB 0x01 and Bluetooth 0x11.
DS4_VID = 0x054C
DS4_PIDS = {0x05C4, 0x09CC, 0x0BA0}
DUALSENSE_PIDS = {0x0CE6, 0x0DF2}
# Classic Switch HID. Joy-Con 2 does not use these product ids.
SWITCH_VID = 0x057E
JOYCON_L_PID = 0x2006
JOYCON_R_PID = 0x2007
PRO_PID = 0x2009

# Published DS4 scales. Accel is about 8192 LSB/g. Gyro is about 16 LSB per °/s
# in the write-ups DS4Windows and the Linux driver are usually cited from.
DS4_ACCEL_LSB_PER_G = 8192.0
DS4_GYRO_DPS_PER_LSB = 1.0 / 16.0
# Classic Joy-Con / Pro full report, the figures dekuNukem published.
PRO_ACCEL_LSB_PER_G = 4096.0
PRO_GYRO_DPS_PER_LSB = 0.070

# Body-style axes to the same wire convention as Joy-Con 2 (flat -> y=-1).
# UNVERIFIED on a DS4 or a Pro. Flip entries in code if a hardware pass disagrees.
DS4_ACCEL_MAP = ("-x", "-z", "-y")
DS4_GYRO_MAP = ("+x", "-z", "+y")
PRO_ACCEL_MAP = ("+x", "+z", "-y")
PRO_GYRO_MAP = ("+x", "+z", "-y")


@dataclass(frozen=True)
class HidSample:
    kind: str
    model: str
    buttons: int
    left_stick: tuple[float, float]
    right_stick: tuple[float, float]
    accel_g: tuple[float, float, float] | None
    gyro_dps: tuple[float, float, float] | None
    triggers: tuple[float, float] = (0.0, 0.0)
    touches: tuple[tuple[float, float], ...] = ()
    raw_left: tuple[int, int] | None = None
    raw_right: tuple[int, int] | None = None
    no_motion: bool = False

    @property
    def has_imu(self) -> bool:
        return self.accel_g is not None and self.gyro_dps is not None


def _axis(value: int, *, invert: bool = False) -> float:
    scaled = (int(value) - 128) / 127.0
    if invert:
        scaled = -scaled
    return max(-1.0, min(1.0, scaled))


def _i16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little", signed=True)


def _deadzone(x: float, y: float, deadzone: float) -> tuple[float, float]:
    if (x * x + y * y) ** 0.5 < deadzone:
        return 0.0, 0.0
    return x, y


def parse_hid(
    data: bytes,
    vendor: int,
    product: int,
    *,
    deadzone: float = 0.06,
    descriptor: bytes | None = None,
) -> HidSample | None:
    if not data:
        return None
    # VID is required. A report that merely starts with 0x01 is not a DS4:
    # ViGEm's Xbox 360 HID node does that, and parsing it as a DS4 is what
    # made each virtual pad spawn another one.
    if vendor == DS4_VID and product in DUALSENSE_PIDS:
        sample = _parse_dualsense(data, deadzone)
        if sample is not None:
            return sample
    if vendor == DS4_VID and product in DS4_PIDS and _looks_like_ds4(data):
        sample = _parse_ds4(data, deadzone)
        if sample is not None:
            return sample
    from joycon2link.input.switch_proto import descriptor_is_switch

    # 0x21 is a subcommand reply, not a stick report. 0x3F and a long 0x30
    # are the Switch Pro protocol even when the vendor is not Nintendo.
    if data[0] == 0x21 and vendor != DS4_VID:
        return None
    simple_switch = data[0] == 0x3F and len(data) >= 4 and vendor != DS4_VID
    long_switch = data[0] in (0x30, 0x31, 0x32, 0x33) and len(data) >= 49 and vendor != DS4_VID and (
        vendor == SWITCH_VID or descriptor_is_switch(descriptor or b"") or True
    )
    if simple_switch and vendor != SWITCH_VID:
        return _parse_switch_simple(data, "pro")
    if vendor != SWITCH_VID and not long_switch:
        return _parse_generic(data, descriptor)
    if data[0] in (0x30, 0x31, 0x32, 0x33) and len(data) >= 12:
        kind = "pro"
        model = "pro"
        if vendor == SWITCH_VID and product == JOYCON_L_PID:
            kind, model = "joycon", "left"
        elif vendor == SWITCH_VID and product == JOYCON_R_PID:
            kind, model = "joycon", "right"
        elif vendor == SWITCH_VID and product == PRO_PID:
            kind, model = "pro", "pro"
        elif vendor not in {0, SWITCH_VID}:
            kind = "generic"
        return _parse_switch_full(data, kind, model, deadzone)
    if data[0] == 0x3F and len(data) >= 3:
        model = "pro"
        if vendor == SWITCH_VID and product == JOYCON_L_PID:
            model = "left"
        elif vendor == SWITCH_VID and product == JOYCON_R_PID:
            model = "right"
        return _parse_switch_simple(data, model)
    return None


def _parse_generic(data: bytes, descriptor: bytes | None) -> HidSample | None:
    from joycon2link.input.hid_generic import heuristic_sample, parse_report_descriptor, sample_from_layout

    if descriptor:
        laid_out = sample_from_layout(data, parse_report_descriptor(descriptor))
        if laid_out is not None:
            return laid_out
    return heuristic_sample(data)


def _looks_like_ds4(data: bytes) -> bool:
    if data[0] == 0x01:
        return len(data) >= 10
    if data[0] == 0x11:
        return len(data) >= 13
    return False


def _parse_dualsense(data: bytes, deadzone: float) -> HidSample | None:
    """USB report 0x01 sticks and face buttons. IMU offsets are not confirmed here."""

    if not data or data[0] != 0x01 or len(data) < 11:
        return None
    lx, ly = _deadzone(_axis(data[1]), _axis(data[2], invert=True), deadzone)
    rx, ry = _deadzone(_axis(data[3]), _axis(data[4], invert=True), deadzone)
    hat = data[8] & 0x0F
    face = data[8] >> 4
    misc = data[9]
    extra = data[10]
    buttons = Button(0)
    if hat in {7, 0, 1}:
        buttons |= Button.UP
    if hat in {1, 2, 3}:
        buttons |= Button.RIGHT
    if hat in {3, 4, 5}:
        buttons |= Button.DOWN
    if hat in {5, 6, 7}:
        buttons |= Button.LEFT
    if face & 0x01:
        buttons |= Button.Y
    if face & 0x02:
        buttons |= Button.A
    if face & 0x04:
        buttons |= Button.B
    if face & 0x08:
        buttons |= Button.X
    if misc & 0x01:
        buttons |= Button.L
    if misc & 0x02:
        buttons |= Button.R
    if misc & 0x04:
        buttons |= Button.ZL
    if misc & 0x08:
        buttons |= Button.ZR
    if misc & 0x10:
        buttons |= Button.MINUS
    if misc & 0x20:
        buttons |= Button.PLUS
    if misc & 0x40:
        buttons |= Button.STICK_L
    if misc & 0x80:
        buttons |= Button.STICK_R
    if extra & 0x01:
        buttons |= Button.HOME
    if extra & 0x02:
        buttons |= Button.CAPTURE
    triggers = (0.0, 0.0)
    if len(data) > 6:
        triggers = (data[5] / 255.0, data[6] / 255.0)
    return HidSample("ds4", "pro", int(buttons), (lx, ly), (rx, ry), None, None, triggers, ())


def _parse_ds4(data: bytes, deadzone: float) -> HidSample | None:
    if data[0] == 0x01 and len(data) >= 10:
        base = 1
    elif data[0] == 0x11 and len(data) >= 13:
        base = 3
    else:
        return None
    if len(data) < base + 9:
        return None
    lx = _axis(data[base])
    ly = _axis(data[base + 1], invert=True)
    rx = _axis(data[base + 2])
    ry = _axis(data[base + 3], invert=True)
    lx, ly = _deadzone(lx, ly, deadzone)
    rx, ry = _deadzone(rx, ry, deadzone)
    hat = data[base + 4] & 0x0F
    face = data[base + 4] >> 4
    misc = data[base + 5]
    extra = data[base + 6] if len(data) > base + 6 else 0
    buttons = Button(0)
    # 0 north, then clockwise, 8 released.
    if hat in {7, 0, 1}:
        buttons |= Button.UP
    if hat in {1, 2, 3}:
        buttons |= Button.RIGHT
    if hat in {3, 4, 5}:
        buttons |= Button.DOWN
    if hat in {5, 6, 7}:
        buttons |= Button.LEFT
    if face & 0x01:
        buttons |= Button.Y  # square, west
    if face & 0x02:
        buttons |= Button.A  # cross, south
    if face & 0x04:
        buttons |= Button.B  # circle, east
    if face & 0x08:
        buttons |= Button.X  # triangle, north
    if misc & 0x01:
        buttons |= Button.L
    if misc & 0x02:
        buttons |= Button.R
    if misc & 0x04:
        buttons |= Button.ZL
    if misc & 0x08:
        buttons |= Button.ZR
    if misc & 0x10:
        buttons |= Button.MINUS
    if misc & 0x20:
        buttons |= Button.PLUS
    if misc & 0x40:
        buttons |= Button.STICK_L
    if misc & 0x80:
        buttons |= Button.STICK_R
    if extra & 0x01:
        buttons |= Button.HOME
    if extra & 0x02:
        buttons |= Button.CAPTURE
    accel = gyro = None
    imu_at = base + 12
    if len(data) >= imu_at + 12:
        raw_accel = (
            _i16(data, imu_at + 6) / DS4_ACCEL_LSB_PER_G,
            _i16(data, imu_at + 8) / DS4_ACCEL_LSB_PER_G,
            _i16(data, imu_at + 10) / DS4_ACCEL_LSB_PER_G,
        )
        raw_gyro = (
            _i16(data, imu_at) * DS4_GYRO_DPS_PER_LSB,
            _i16(data, imu_at + 2) * DS4_GYRO_DPS_PER_LSB,
            _i16(data, imu_at + 4) * DS4_GYRO_DPS_PER_LSB,
        )
        accel = apply_map(raw_accel, DS4_ACCEL_MAP)
        pitch, yaw, roll = apply_map(raw_gyro, DS4_GYRO_MAP)
        gyro = (pitch, yaw, roll)
    triggers = (0.0, 0.0)
    if len(data) > base + 8:
        triggers = (data[base + 7] / 255.0, data[base + 8] / 255.0)
    # USB touch counter sits at byte 33. Bluetooth 0x11 is the same block two bytes later.
    touches = _ds4_touches(data, base + 32)
    return HidSample("ds4", "pro", int(buttons), (lx, ly), (rx, ry), accel, gyro, triggers, touches)


def _ds4_touches(data: bytes, counter_at: int) -> tuple[tuple[float, float], ...]:
    """Two fingers after the touch counter. Bit 7 set means that finger is up."""

    points: list[tuple[float, float]] = []
    for finger in range(2):
        at = counter_at + 1 + finger * 4
        if at + 3 >= len(data):
            break
        if data[at] & 0x80:
            continue
        raw_x = data[at + 1] | ((data[at + 2] & 0x0F) << 8)
        raw_y = (data[at + 2] >> 4) | (data[at + 3] << 4)
        points.append((max(0.0, min(1.0, raw_x / 1919.0)), max(0.0, min(1.0, raw_y / 942.0))))
    return tuple(points)


def _stick12(data: bytes, offset: int) -> tuple[float, float]:
    x = data[offset] | ((data[offset + 1] & 0x0F) << 8)
    y = (data[offset + 1] >> 4) | (data[offset + 2] << 4)
    return _axis(int(x * 255 / 4095)), _axis(int(y * 255 / 4095))


def _parse_switch_full(data: bytes, kind: str, model: str, deadzone: float) -> HidSample | None:
    if len(data) < 12:
        return None
    b0, b1, b2 = data[3], data[4], data[5]
    buttons = Button(0)
    # Right cluster in byte 3, shared in byte 4, left cluster in byte 5.
    if b0 & 0x01:
        buttons |= Button.Y
    if b0 & 0x02:
        buttons |= Button.X
    if b0 & 0x04:
        buttons |= Button.B
    if b0 & 0x08:
        buttons |= Button.A
    if b0 & 0x40:
        buttons |= Button.R
    if b0 & 0x80:
        buttons |= Button.ZR
    if b1 & 0x01:
        buttons |= Button.MINUS
    if b1 & 0x02:
        buttons |= Button.PLUS
    if b1 & 0x04:
        buttons |= Button.STICK_R
    if b1 & 0x08:
        buttons |= Button.STICK_L
    if b1 & 0x10:
        buttons |= Button.HOME
    if b1 & 0x20:
        buttons |= Button.CAPTURE
    if b2 & 0x01:
        buttons |= Button.DOWN
    if b2 & 0x02:
        buttons |= Button.UP
    if b2 & 0x04:
        buttons |= Button.RIGHT
    if b2 & 0x08:
        buttons |= Button.LEFT
    if b2 & 0x40:
        buttons |= Button.L
    if b2 & 0x80:
        buttons |= Button.ZL
    if model == "left":
        if b2 & 0x10:
            buttons |= Button.SR_L
        if b2 & 0x20:
            buttons |= Button.SL_L
    elif model == "right":
        if b0 & 0x10:
            buttons |= Button.SR_R
        if b0 & 0x20:
            buttons |= Button.SL_R
    left = right = (0.0, 0.0)
    if len(data) >= 12:
        lx, ly = _stick12(data, 6)
        rx, ry = _stick12(data, 9)
        left = _deadzone(lx, ly, deadzone)
        right = _deadzone(rx, ry, deadzone)
    accel = gyro = None
    # Three IMU frames of 12 bytes start at byte 13. All zeros means the IMU
    # is off, not a real sample sitting at the origin.
    if len(data) >= 13 + 36 and any(data[13:49]):
        frame = 13 + 24
        raw_accel = (
            _i16(data, frame) / PRO_ACCEL_LSB_PER_G,
            _i16(data, frame + 2) / PRO_ACCEL_LSB_PER_G,
            _i16(data, frame + 4) / PRO_ACCEL_LSB_PER_G,
        )
        raw_gyro = (
            _i16(data, frame + 6) * PRO_GYRO_DPS_PER_LSB,
            _i16(data, frame + 8) * PRO_GYRO_DPS_PER_LSB,
            _i16(data, frame + 10) * PRO_GYRO_DPS_PER_LSB,
        )
        accel = apply_map(raw_accel, PRO_ACCEL_MAP)
        pitch, yaw, roll = apply_map(raw_gyro, PRO_GYRO_MAP)
        gyro = (pitch, yaw, roll)
    return HidSample(kind, model, int(buttons), left, right, accel, gyro)


def _parse_switch_simple(data: bytes, model: str) -> HidSample:
    """0x3F is the pre-init report. Buttons only, no IMU. Layout is best-effort."""

    buttons = Button(0)
    first = data[1] if len(data) > 1 else 0
    second = data[2] if len(data) > 2 else 0
    if first & 0x01:
        buttons |= Button.DOWN
    if first & 0x02:
        buttons |= Button.RIGHT
    if first & 0x04:
        buttons |= Button.LEFT
    if first & 0x08:
        buttons |= Button.UP
    if second & 0x01:
        buttons |= Button.MINUS
    if second & 0x02:
        buttons |= Button.PLUS
    if second & 0x04:
        buttons |= Button.STICK_L
    if second & 0x08:
        buttons |= Button.STICK_R
    kind = "joycon" if model in {"left", "right"} else "pro"
    return HidSample(kind, model, int(buttons), (0.0, 0.0), (0.0, 0.0), None, None)


def switch_output(counter: int, subcommand: int, argument: int) -> bytes:
    """Classic UART-over-HID output report 0x01. Sent again on every reconnect."""

    return bytes([0x01, counter & 0xFF, *bytes(8), subcommand & 0xFF, argument & 0xFF])


def switch_init_reports(led_mask: int) -> list[bytes]:
    """Report mode, IMU, vibration, then the player lamps.

    Official Pro and Joy-Con 1 need this after every open. Third-party pads
    that only copied the input report ignore the writes; that is not fatal.
    """

    return [
        switch_output(0, 0x03, 0x30),
        switch_output(1, 0x40, 0x01),
        switch_output(2, 0x48, 0x01),
        switch_output(3, 0x30, led_mask),
    ]
