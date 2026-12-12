"""Host-side report timing.

The negotiated connection interval comes from the controller, not from this
window. This measures what actually arrived: rate, inter-arrival jitter, the
longest gap, and whether the packet counter is a +1 sequence (so gaps are
losses) or a millisecond clock.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class TimingStats:
    report_hz: float
    jitter_ms: float
    max_gap_ms: float
    samples: int
    counter_mode: str
    counter_dropped: int
    counter_step: float


@dataclass
class TimingWindow:
    horizon_s: float = 2.0
    _samples: deque[tuple[float, int]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self._samples = deque()

    def push(self, host_time: float, counter: int) -> None:
        self._samples.append((host_time, counter & 0xFFFFFFFF))
        while self._samples and host_time - self._samples[0][0] > self.horizon_s:
            self._samples.popleft()

    def stats(self) -> TimingStats:
        n = len(self._samples)
        if n < 2:
            return TimingStats(0.0, 0.0, 0.0, n, "unknown", 0, 0.0)
        dts = [
            self._samples[i][0] - self._samples[i - 1][0] for i in range(1, n)
        ]
        span = self._samples[-1][0] - self._samples[0][0]
        hz = (n - 1) / span if span > 0 else 0.0
        mean = sum(dts) / len(dts)
        variance = sum((dt - mean) ** 2 for dt in dts) / len(dts)
        steps = []
        dropped = 0
        for i in range(1, n):
            step = (self._samples[i][1] - self._samples[i - 1][1]) & 0xFFFFFFFF
            if step > 0x80000000:
                continue
            steps.append(step)
            if step > 1:
                dropped += step - 1
        median_step = 0.0
        if steps:
            ordered = sorted(steps)
            median_step = float(ordered[len(ordered) // 2])
        # A +1 report counter stays near 1. A millisecond clock steps by ~interval.
        mode = "step" if median_step <= 2 else "clock"
        if mode == "clock":
            dropped = 0
        return TimingStats(
            report_hz=hz,
            jitter_ms=(variance**0.5) * 1000.0,
            max_gap_ms=max(dts) * 1000.0,
            samples=n,
            counter_mode=mode,
            counter_dropped=dropped,
            counter_step=median_step,
        )
