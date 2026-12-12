"""Learn a Joy-Con stick centre and scale it to -1..1.

joycon2android measured rests near 2000-2100 and full travel near ±1250 counts
from centre, not the 12-bit midpoint. The centre freezes on the first still
window so a stick held at the gate is not learned as neutral. Spans start at
the smallest travel they measured and only grow. The outer tenth of the radius
is treated as full tilt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


def _clamp(value: float, limit: float = 1.0) -> float:
    return max(-limit, min(limit, value))


@dataclass
class StickCalibrator:
    seed_span: float = 1180.0
    deadzone: float = 0.06
    rim: float = 0.10
    still_samples: int = 30
    still_spread: float = 80.0
    center: tuple[float, float] | None = None
    span_pos: list[float] = field(default_factory=list)
    span_neg: list[float] = field(default_factory=list)
    _window: list[tuple[int, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.span_pos:
            self.span_pos = [self.seed_span, self.seed_span]
        if not self.span_neg:
            self.span_neg = [self.seed_span, self.seed_span]

    def apply(self, x: int, y: int) -> tuple[float, float]:
        if self.center is None:
            self._window.append((x, y))
            if len(self._window) > self.still_samples:
                self._window = self._window[-self.still_samples :]
            if len(self._window) >= self.still_samples and self._is_still(self._window):
                xs = [s[0] for s in self._window]
                ys = [s[1] for s in self._window]
                self.center = (sum(xs) / len(xs), sum(ys) / len(ys))
        cx, cy = self.center if self.center is not None else (2048.0, 2048.0)
        dx = x - cx
        dy = y - cy
        if dx > self.span_pos[0]:
            self.span_pos[0] = dx
        elif -dx > self.span_neg[0]:
            self.span_neg[0] = -dx
        if dy > self.span_pos[1]:
            self.span_pos[1] = dy
        elif -dy > self.span_neg[1]:
            self.span_neg[1] = -dy
        nx = dx / self.span_pos[0] if dx >= 0 else dx / self.span_neg[0]
        ny = dy / self.span_pos[1] if dy >= 0 else dy / self.span_neg[1]
        if self.rim < 1:
            nx /= 1.0 - self.rim
            ny /= 1.0 - self.rim
        radius = math.hypot(nx, ny)
        if radius > 1.0:
            nx /= radius
            ny /= radius
        if math.hypot(nx, ny) < self.deadzone:
            return 0.0, 0.0
        return _clamp(nx), _clamp(ny)

    @staticmethod
    def _is_still(samples: list[tuple[int, int]]) -> bool:
        xs = [s[0] for s in samples]
        ys = [s[1] for s in samples]
        return (max(xs) - min(xs)) < 80 and (max(ys) - min(ys)) < 80


def stick_byte(value: float) -> int:
    """Map -1..1 (+up / +right) to a cemuhook byte. 128 is neutral."""

    scaled = int(round((value + 1.0) * 127.5))
    return max(0, min(255, scaled))
