"""Joy-Con 2 optical mouse fields on the common input report.

The common report (BLE notification of USB report 0x05, report id omitted)
carries 8 bytes at offset 0x10 when mouse reporting is enabled. ndeadly's
capture tool reads that block, on the common GATT handle, as four little-endian
uint16s: X, Y, surface quality, lift/distance. The high-frequency reports
(0x07 / 0x08) use a different layout and are not what this parser reads.

Those uint16 X/Y values are treated as a wrapping position. The delta is the
signed difference from the previous sample. Whether the controller sends a
true absolute position or a wrapping counter is not confirmed on hardware
here. Lift uses the low byte of the distance word and the joy2-protocol
on-surface threshold (below 0x40). That threshold was published for a
different report's quality byte, so a lifted common-report Joy-Con may not
match it.
"""

from __future__ import annotations

from dataclasses import dataclass

# joy2-protocol DEFAULT_MOUSE_LIFT_THRESHOLD. On-surface is below this.
LIFT_THRESHOLD = 0x40
MOUSE_OFFSET = 0x10


@dataclass(frozen=True)
class MouseSample:
    x: int
    y: int
    squal: int
    lod: int

    @property
    def lifted(self) -> bool:
        if self.lod == 0xFFFF:
            return True
        return (self.lod & 0xFF) >= LIFT_THRESHOLD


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
