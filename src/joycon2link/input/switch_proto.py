"""Nintendo Switch HID protocol, recognized by the report, not the USB vendor.

The PDP "Lic Pro Controller" (0e6f:0186) sends 0x3F idle reports and 0x21
subcommand replies, and its descriptor lists the same report ids as a Switch
Pro. The 0x3F stick words move a little while the pad sits still. Without a
center and a deadzone that noise becomes a virtual stick deflection.

0x30 is the full report (buttons, 12-bit sticks, IMU). 0x3F is the fallback
when the mode switch does not stick. SPI stick calibration is the 9-byte
factory block at 0x603D / 0x6046, replaced by the user block when its magic
is present. Scales are the public ones and are not re-measured here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

FACTORY_LEFT = 0x603D
FACTORY_RIGHT = 0x6046
USER_LEFT_MAGIC = 0x8010
USER_RIGHT_MAGIC = 0x801B
USER_MAGIC = b"\xB2\xA1"


@dataclass(frozen=True)
class StickCal:
    center_x: int
    center_y: int
    above_x: int
    above_y: int
    below_x: int
    below_y: int


def default_cal() -> StickCal:
    """12-bit midpoint and a typical travel, used until SPI data arrives."""

    return StickCal(2048, 2048, 1600, 1600, 1600, 1600)


def descriptor_is_switch(data: bytes) -> bool:
    """True when the descriptor declares both the full report and the simple one."""

    if not data:
        return False
    blob = data.lower() if False else data
    return b"\x85\x30" in blob and b"\x85\x3f" in blob


def is_switch_report(data: bytes) -> bool:
    if not data:
        return False
    return data[0] in (0x21, 0x30, 0x31, 0x32, 0x33, 0x3F)


def cal_is_plausible(cal: StickCal) -> bool:
    """Reject 0xFFFF fills and centers that are not a 12-bit resting stick."""

    for center in (cal.center_x, cal.center_y):
        if not 400 <= center <= 3600:
            return False
    for span in (cal.above_x, cal.above_y, cal.below_x, cal.below_y):
        if not 200 <= span <= 2800:
            return False
    return True


def decode_stick_cal(raw: bytes) -> StickCal | None:
    """Nine bytes: above-center, center, below-center, each a pair of 12-bit values."""

    if len(raw) < 9 or raw[:9] == bytes(9) or raw[:9] == b"\xff" * 9:
        return None
    above_x = raw[0] | ((raw[1] & 0x0F) << 8)
    above_y = (raw[1] >> 4) | (raw[2] << 4)
    center_x = raw[3] | ((raw[4] & 0x0F) << 8)
    center_y = (raw[4] >> 4) | (raw[5] << 4)
    below_x = raw[6] | ((raw[7] & 0x0F) << 8)
    below_y = (raw[7] >> 4) | (raw[8] << 4)
    parsed = StickCal(center_x, center_y, above_x, above_y, below_x, below_y)
    if not cal_is_plausible(parsed):
        return None
    return parsed


def apply_stick_cal(x: int, y: int, cal: StickCal) -> tuple[float, float]:
    """Map a raw 12-bit stick through calibration.

    Switch 0x30 / 0x3F sticks increase Y upward. XInput thumb Y and the DSU
    stick byte use the same sign, so this must not negate Y. A pad that is
    wired the other way uses the per-stick invert flags, not this function.
    """

    def axis(value: int, center: int, above: int, below: int) -> float:
        if value >= center:
            scaled = (value - center) / above
        else:
            scaled = (value - center) / below
        return max(-1.0, min(1.0, scaled))

    return axis(x, cal.center_x, cal.above_x, cal.below_x), axis(y, cal.center_y, cal.above_y, cal.below_y)


def unpack12(data: bytes, offset: int) -> tuple[int, int]:
    if len(data) < offset + 3:
        return 0, 0
    x = data[offset] | ((data[offset + 1] & 0x0F) << 8)
    y = (data[offset + 1] >> 4) | (data[offset + 2] << 4)
    return x, y


def radial_deadzone(
    x: float,
    y: float,
    deadzone: float,
    previous: tuple[float, float],
    *,
    hysteresis: float = 0.03,
) -> tuple[float, float]:
    """Drop idle noise, then ignore changes smaller than `hysteresis`.

    Inside the deadzone the stick is exactly neutral, which is what keeps a
    resting pad from walking a cursor in Steam.
    """

    zone = max(0.0, min(0.45, float(deadzone)))
    mag = math.hypot(x, y)
    if mag <= zone or mag < 1e-6:
        return (0.0, 0.0)
    if zone < 0.999:
        scale = (mag - zone) / ((1.0 - zone) * mag)
        x *= scale
        y *= scale
    x = max(-1.0, min(1.0, x))
    y = max(-1.0, min(1.0, y))
    if math.hypot(x - previous[0], y - previous[1]) < hysteresis:
        return previous
    return (x, y)


def output_report(counter: int, subcommand: int, argument: bytes = b"") -> bytes:
    body = bytearray(11 + len(argument))
    body[0] = 0x01
    body[1] = counter & 0xFF
    body[10] = subcommand & 0xFF
    body[11:] = argument
    return bytes(body)


def switch_setup_reports() -> list[bytes]:
    """Full input mode, IMU, vibration, then both stick-calibration reads."""

    return [
        output_report(0, 0x03, bytes([0x30])),
        output_report(1, 0x40, bytes([0x01])),
        # Sensitivity after enable. Some clones stay at zero IMU until 0x41.
        output_report(2, 0x41, bytes([0x03, 0x00, 0x00, 0x01])),
        output_report(3, 0x48, bytes([0x01])),
        output_report(4, 0x10, FACTORY_LEFT.to_bytes(4, "little") + bytes([0x12])),
        output_report(5, 0x10, (0x6080).to_bytes(4, "little") + bytes([0x12])),
        output_report(6, 0x10, USER_LEFT_MAGIC.to_bytes(4, "little") + bytes([0x1A])),
    ]


def parse_spi_reply(data: bytes) -> tuple[int, bytes] | None:
    """Pull (address, payload) out of an 0x21 reply to subcommand 0x10."""

    if len(data) < 21 or data[0] != 0x21 or data[14] != 0x10:
        return None
    if data[13] not in (0x80, 0x90):
        return None
    address = int.from_bytes(data[15:19], "little")
    length = data[19]
    payload = bytes(data[20 : 20 + length])
    if len(payload) < length:
        return None
    return address, payload


def cals_from_spi(chunks: dict[int, bytes]) -> tuple[StickCal, StickCal]:
    """Prefer a valid user block, otherwise the factory block, otherwise defaults.

    One read at 0x603D (18 bytes) holds both factory sticks. One read at
    0x8010 holds the left magic, the left stick, the right magic, and the right stick.
    """

    user = chunks.get(USER_LEFT_MAGIC, b"")
    factory = chunks.get(FACTORY_LEFT, b"")
    left = right = None
    if len(user) >= 11 and user[:2] == USER_MAGIC:
        left = decode_stick_cal(user[2:11])
    if len(user) >= 22 and user[11:13] == USER_MAGIC:
        right = decode_stick_cal(user[13:22])
    if left is None and len(factory) >= 9:
        left = decode_stick_cal(factory[:9])
    if right is None and len(factory) >= 18:
        right = decode_stick_cal(factory[9:18])
    alternate = chunks.get(0x6080, b"")
    if left is None and len(alternate) >= 9:
        left = decode_stick_cal(alternate[:9])
    if right is None and len(alternate) >= 18:
        right = decode_stick_cal(alternate[9:18])
    return left or default_cal(), right or default_cal()


@dataclass
class StickGate:
    """Per-pad center, deadzone, and the one-time idle-noise measurement."""

    deadzone: float = 0.08
    left_cal: StickCal | None = None
    right_cal: StickCal | None = None
    simple_left: tuple[int, int] | None = None
    simple_right: tuple[int, int] | None = None
    previous_left: tuple[float, float] = (0.0, 0.0)
    previous_right: tuple[float, float] = (0.0, 0.0)
    idle_peak: float = 0.0
    idle_count: int = 0
    noise_logged: bool = False
    spi: dict[int, bytes] | None = None
    saved_left: StickCal | None = None
    saved_right: StickCal | None = None
    learned_left: tuple[int, int] | None = None
    learned_right: tuple[int, int] | None = None
    spi_trusted: bool = False
    no_motion: bool = False
    imu_nonzero: bool = False
    imu_zero_run: int = 0
    _idle_norm: list[tuple[float, float, float, float]] | None = None

    def __post_init__(self) -> None:
        if self.spi is None:
            self.spi = {}
        if self._idle_norm is None:
            self._idle_norm = []

    def load_saved(self, saved: dict | None) -> None:
        if not saved:
            self.saved_left = None
            self.saved_right = None
            return
        self.saved_left = _cal_from_seq(saved.get("left"))
        self.saved_right = _cal_from_seq(saved.get("right"))
        if saved.get("deadzone") is not None:
            self.deadzone = float(saved["deadzone"])

    def absorb_reply(self, data: bytes) -> str | None:
        parsed = parse_spi_reply(data)
        if parsed is None:
            return None
        address, payload = parsed
        if not payload or payload == b"\xff" * len(payload) or payload == bytes(len(payload)):
            return f"SPI 0x{address:04x} rejected (empty or 0xFFFF)"
        assert self.spi is not None
        self.spi[address] = payload
        left, right = cals_from_spi(self.spi)
        if cal_is_plausible(left) and cal_is_plausible(right) and left != default_cal():
            self.left_cal, self.right_cal = left, right
            self.spi_trusted = True
            return (
                f"SPI stick calibration accepted L {left.center_x},{left.center_y} "
                f"R {right.center_x},{right.center_y}"
            )
        return f"SPI 0x{address:04x} rejected (implausible stick calibration)"

    def note_imu(self, data: bytes) -> None:
        if not data or data[0] not in (0x30, 0x31, 0x32, 0x33) or len(data) < 49:
            return
        if any(data[13:49]):
            self.imu_nonzero = True
            self.no_motion = False
            self.imu_zero_run = 0
            return
        self.imu_zero_run += 1
        if self.imu_zero_run >= 30 and not self.imu_nonzero:
            self.no_motion = True

    def filter_pair(
        self,
        left: tuple[float, float],
        right: tuple[float, float],
        *,
        buttons_down: bool,
    ) -> tuple[tuple[float, float], tuple[float, float], str | None]:
        note = None
        if not buttons_down and not self.noise_logged:
            assert self._idle_norm is not None
            self._idle_norm.append((left[0], left[1], right[0], right[1]))
            if len(self._idle_norm) >= 20:
                note = self._finish_noise()
        self.previous_left = radial_deadzone(left[0], left[1], self.deadzone, self.previous_left)
        self.previous_right = radial_deadzone(right[0], right[1], self.deadzone, self.previous_right)
        return self.previous_left, self.previous_right, note

    def _finish_noise(self) -> str:
        assert self._idle_norm is not None
        points = self._idle_norm
        self.noise_logged = True
        self.idle_peak = max(_spread(points, 0, 1), _spread(points, 2, 3))
        note = (
            f"idle stick noise {self.idle_peak:.3f} from the idle mean "
            f"(deadzone {self.deadzone:.2f})"
        )
        if self.idle_peak > 0.15:
            return note + "; not raising the deadzone (that looks like a calibration error)"
        if self.idle_peak > self.deadzone:
            self.deadzone = min(0.15, self.idle_peak * 1.25)
            note += f"; deadzone raised to {self.deadzone:.2f}"
            self.previous_left = (0.0, 0.0)
            self.previous_right = (0.0, 0.0)
        return note

    def full_sticks(self, data: bytes) -> tuple[tuple[float, float], tuple[float, float]]:
        """12-bit sticks at bytes 6-8 and 9-11. Report id is byte 0."""

        raw_l = unpack12(data, 6)
        raw_r = unpack12(data, 9)
        if self.learned_left is None:
            self.learned_left = raw_l
            self.learned_right = raw_r
        left_cal = self.saved_left or (self.left_cal if self.spi_trusted else None) or _idle_cal(self.learned_left)
        right_cal = self.saved_right or (self.right_cal if self.spi_trusted else None) or _idle_cal(self.learned_right or raw_r)
        return apply_stick_cal(*raw_l, left_cal), apply_stick_cal(*raw_r, right_cal)

    def raw_full(self, data: bytes) -> tuple[tuple[int, int], tuple[int, int]]:
        return unpack12(data, 6), unpack12(data, 9)

    def simple_sticks(self, data: bytes) -> tuple[tuple[float, float], tuple[float, float]]:
        """0x3F sticks are 12-bit at byte 4. The first still sample is the center."""

        raw_l = unpack12(data, 4)
        raw_r = unpack12(data, 7)
        if self.simple_left is None:
            self.simple_left = raw_l
            self.simple_right = raw_r
        assert self.simple_right is not None and self.simple_left is not None
        left = _from_center(raw_l, self.simple_left)
        right = _from_center(raw_r, self.simple_right)
        return left, right


def _idle_cal(center: tuple[int, int]) -> StickCal:
    return StickCal(center[0], center[1], 1400, 1400, 1400, 1400)


def _cal_from_seq(value) -> StickCal | None:
    if not isinstance(value, (list, tuple)) or len(value) != 6:
        return None
    parsed = StickCal(*(int(part) for part in value))
    return parsed if cal_is_plausible(parsed) else None


def _spread(points: list[tuple[float, float, float, float]], ix: int, iy: int) -> float:
    count = len(points) or 1
    mean_x = sum(point[ix] for point in points) / count
    mean_y = sum(point[iy] for point in points) / count
    return max(math.hypot(point[ix] - mean_x, point[iy] - mean_y) for point in points)


def _from_center(raw: tuple[int, int], center: tuple[int, int]) -> tuple[float, float]:
    # Full 12-bit travel. A one-nibble idle jitter (~256 counts) stays inside
    # the default 8% deadzone; a real push still leaves center.
    span = 4096.0
    x = max(-1.0, min(1.0, (raw[0] - center[0]) / span))
    y = max(-1.0, min(1.0, (raw[1] - center[1]) / span))
    return x, y
