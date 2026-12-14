"""Translate the Joy-Con 2 controller-specific USB reports (0x07 L, 0x08 R).

Over USB a hand that has not been initialised by a host streams Nintendo's
default report, 0x07 (left) or 0x08 (right), not the common 0x05 report that
the rest of JoyCon2Link decodes. Layout (ndeadly/switch2_controller_research,
hid_reports.md, offsets after the report id):

    0x0 counter (8 bit)   0x1 power info   0x2 buttons (2 bytes)
    0x4 unknown           0x5 stick (3 bytes, packed 12 bit)
    0x8 unknown           0x9 relative mouse (5 bytes)
    right only: 0xE NFC state; then motion length and an unpacked-format motion block

The motion block is documented as an unknown packed format, so it is not
decoded. A translated report has buttons, one stick and power state; accel and
gyro read zero, so motion needs the common 0x05 stream.
"""

from __future__ import annotations

from joycon2link.protocol.ids import Model
from joycon2link.protocol.report import Button

REPORT_ID = {Model.LEFT: 0x07, Model.RIGHT: 0x08}
COMMON_LEN = 63

# (byte index, mask) -> Button, from the per-hand button tables.
_LEFT = {
    (0, 0x80): Button.STICK_L, (0, 0x40): Button.MINUS, (0, 0x20): Button.ZL,
    (0, 0x10): Button.L, (0, 0x08): Button.UP, (0, 0x04): Button.LEFT,
    (0, 0x02): Button.RIGHT, (0, 0x01): Button.DOWN,
    (1, 0x80): Button.SL_L, (1, 0x40): Button.SR_L, (1, 0x01): Button.CAPTURE,
}
_RIGHT = {
    (0, 0x80): Button.STICK_R, (0, 0x40): Button.PLUS, (0, 0x20): Button.ZR,
    (0, 0x10): Button.R, (0, 0x08): Button.X, (0, 0x04): Button.Y,
    (0, 0x02): Button.A, (0, 0x01): Button.B,
    (1, 0x80): Button.SL_R, (1, 0x40): Button.SR_R, (1, 0x10): Button.CHAT,
    (1, 0x01): Button.HOME,
}
BUTTON_MAP = {Model.LEFT: _LEFT, Model.RIGHT: _RIGHT}


class SpecificReport:
    """Per-hand state: the report carries an 8-bit counter, the common one 32."""

    def __init__(self, model: Model) -> None:
        if model not in REPORT_ID:
            raise ValueError("only Joy-Con 2 hands have specific reports")
        self.model = model
        self._last: int | None = None
        self._total = 0

    def counter(self, value: int) -> int:
        if self._last is not None:
            self._total += (value - self._last) & 0xFF
        self._last = value
        return self._total

    def translate(self, packet) -> bytes | None:
        """Return a 63-byte common-layout payload, or None for another report."""

        if len(packet) < 9 or packet[0] != REPORT_ID[self.model]:
            return None
        body = bytes(packet[1:])
        out = bytearray(COMMON_LEN)
        out[0:4] = self.counter(body[0]).to_bytes(4, "little")
        buttons = 0
        for (index, mask), flag in BUTTON_MAP[self.model].items():
            if body[2 + index] & mask:
                buttons |= int(flag)
        out[4:8] = buttons.to_bytes(4, "little")
        # Rail bits (offset 7, 0xC0) stay clear: a hand reporting over USB is seated.
        stick = body[5:8]
        at = 0x0A if self.model is Model.LEFT else 0x0D
        out[at:at + 3] = stick
        power = body[1]
        level = (power >> 2) & 0x0F
        millivolts = 3300 + 100 * min(level, 9)
        out[0x1F:0x21] = millivolts.to_bytes(2, "little")
        out[0x21] = 0x34 if power & 0x02 else (0x20 if power & 0x01 else 0x00)
        return bytes(out)
