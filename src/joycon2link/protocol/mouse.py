"""Joy-Con 2 optical mouse fields on the common input report.

The common report (BLE notification of USB report 0x05, report id omitted)
carries 8 bytes at offset 0x10 when mouse reporting is enabled. ndeadly's
capture tool reads that block, on the common GATT handle, as four little-endian
uint16s: X, Y, surface quality, lift/distance. The high-frequency reports
(0x07 / 0x08) use a different layout and are not what this parser reads.

Those uint16 X/Y values are treated as a wrapping position. The delta is the
signed difference from the previous sample. Whether the controller sends a
true absolute position or a wrapping counter is not confirmed on hardware
here. On the common BLE report the distance word must be
compared intact. Right-hand captures showed flat readings near 0x0080,
swipes reaching 0x07b2, and a lifted plateau at 0x0c0f..0x0c10.
The cutoff is empirical for this report, not for high-frequency reports.
"""

from __future__ import annotations

from dataclasses import dataclass

LIFT_THRESHOLD = 0x0C00
MOUSE_OFFSET = 0x10


@dataclass(frozen=True)
class MouseSample:
    x: int
    y: int
    squal: int
    lod: int

    @property
    def lifted(self) -> bool:
        # Preserve the no-quality 0x00ff sentinel without mistaking valid
        # tracking samples whose low byte happens to be 0xff for a lift.
        return self.lod >= LIFT_THRESHOLD or (self.lod == 0x00FF and self.squal == 0)


@dataclass(frozen=True)
class MouseDelta:
    dx: int
    dy: int
    lifted: bool
    squal: int
    lod: int


def parse_mouse(data: bytes) -> MouseSample | None:
    if len(data) < MOUSE_OFFSET + 8:
        return None
    return MouseSample(
        x=int.from_bytes(data[MOUSE_OFFSET : MOUSE_OFFSET + 2], "little"),
        y=int.from_bytes(data[MOUSE_OFFSET + 2 : MOUSE_OFFSET + 4], "little"),
        squal=int.from_bytes(data[MOUSE_OFFSET + 4 : MOUSE_OFFSET + 6], "little"),
        lod=int.from_bytes(data[MOUSE_OFFSET + 6 : MOUSE_OFFSET + 8], "little"),
    )


def wrap_delta(previous: int, current: int) -> int:
    """Signed step on a uint16 counter."""

    delta = (current - previous) & 0xFFFF
    if delta >= 0x8000:
        delta -= 0x10000
    return delta


class MouseTracker:
    """Turn successive absolute samples into deltas. The first sample is zero."""

    def __init__(self) -> None:
        self._previous: MouseSample | None = None

    def push(self, sample: MouseSample | None) -> MouseDelta | None:
        if sample is None:
            return None
        if self._previous is None:
            self._previous = sample
            return MouseDelta(0, 0, sample.lifted, sample.squal, sample.lod)
        delta = MouseDelta(
            wrap_delta(self._previous.x, sample.x),
            wrap_delta(self._previous.y, sample.y),
            sample.lifted,
            sample.squal,
            sample.lod,
        )
        self._previous = sample
        return delta
