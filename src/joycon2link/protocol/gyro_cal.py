"""Runtime gyro bias, in the body frame, in degrees per second.

joycon2android's GyroCalibrator adopts the mean of a window that stays inside
about 2.4 °/s for 240 samples, and keeps doing that whenever the controller
is still. Observed idle bias on their hardware was under 1 °/s, which sits
inside that gate, so the window is taken on the uncorrected rate.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


@dataclass
class GyroCalibrator:
    window: int = 240
    threshold_dps: float = 2.4
    bias: tuple[float, float, float] = (0.0, 0.0, 0.0)
    ready: bool = False
    _samples: deque[tuple[float, float, float]] = field(default_factory=deque)

    def __post_init__(self) -> None:
        self._samples = deque(maxlen=self.window)

    def correct(self, raw_dps: tuple[float, float, float]) -> tuple[float, float, float]:
        if all(abs(axis) <= self.threshold_dps for axis in raw_dps):
            self._samples.append(raw_dps)
            if len(self._samples) >= self.window:
                n = len(self._samples)
                self.bias = (
                    sum(s[0] for s in self._samples) / n,
                    sum(s[1] for s in self._samples) / n,
                    sum(s[2] for s in self._samples) / n,
                )
                self.ready = True
        else:
            self._samples.clear()
        return (
            raw_dps[0] - self.bias[0],
            raw_dps[1] - self.bias[1],
            raw_dps[2] - self.bias[2],
        )
