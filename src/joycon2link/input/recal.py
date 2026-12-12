"""Hold Capture and/or C, count down, then re-estimate gyro bias.

The C button on a Joy-Con 2 (right) is the bit named CHAT in the common
report. That name is the public label for the bit; whether every firmware
build uses it for the C button has to be confirmed on the controller.

Past the hold threshold the trigger buttons are dropped from the game pad
unless passthrough is on. They still show in the window.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

Vec3 = tuple[float, float, float]


def clamp_hold(seconds: float) -> float:
    return min(5.0, max(0.5, float(seconds)))


def _trigger(which: str, capture: bool, c_down: bool) -> bool:
    if which == "capture":
        return capture
    if which == "c":
        return c_down
    if which == "both":
        return capture and c_down
    return capture or c_down


def _mean(samples: list[Vec3]) -> Vec3:
    count = len(samples)
    return (
        sum(item[0] for item in samples) / count,
        sum(item[1] for item in samples) / count,
        sum(item[2] for item in samples) / count,
    )


@dataclass
class RecalEvent:
    phase: str
    notice: str
    suppress_capture: bool
    suppress_c: bool
    announce: bool = False
    rumble: str | None = None
    blink: bool | None = None
    restore_leds: bool = False
    biases: dict[str, Vec3] | None = None
    aligns: dict[str, Vec3] | None = None


@dataclass
class RecalGesture:
    hold_s: float = 2.0
    which: str = "either"
    passthrough: bool = False
    countdown_s: float = 3.0
    sample_s: float = 1.0
    move_dps: float = 20.0
    move_g: float = 0.12
    min_samples: int = 10
    phase: str = "idle"
    _hold_started: float | None = None
    _phase_started: float = 0.0
    _announced_second: int = -1
    _blink_on: bool | None = None
    _targets: tuple[str, ...] = ()
    _gyro: dict[str, list[Vec3]] = field(default_factory=dict)
    _accel: dict[str, list[Vec3]] = field(default_factory=dict)
    _moved: bool = False
    _need_release: bool = False
    _pending_restore: bool = False

    def force_countdown(self, now: float) -> RecalEvent:
        """Tray / button entry. Skips the hold and starts the 3 s count."""

        self._enter_countdown(now)
        return self._event(now, False, False, rumble="tick")

    def update(
        self,
        now: float,
        capture: bool,
        c_down: bool,
        samples: dict[str, tuple[Vec3, Vec3]],
    ) -> RecalEvent:
        armed = _trigger(self.which, capture, c_down)
        rumble = None
        if self.phase == "idle":
            if self._need_release:
                if not armed:
                    self._need_release = False
                return self._event(now, capture, c_down)
            if armed:
                self.phase = "holding"
                self._hold_started = now
            return self._event(now, capture, c_down)
        if self.phase == "holding":
            if not armed:
                self.phase = "idle"
                self._hold_started = None
                return self._event(now, capture, c_down, notice="", announce=True)
            assert self._hold_started is not None
            if (now - self._hold_started) >= clamp_hold(self.hold_s):
                self._enter_countdown(now)
                rumble = "tick"
            return self._event(now, capture, c_down, rumble=rumble)
        if self.phase == "countdown":
            elapsed = now - self._phase_started
            second = int(elapsed)
            if second != self._announced_second and second > 0:
                self._announced_second = second
                rumble = "tick"
            if elapsed >= self.countdown_s:
                self._enter_sampling(now, samples)
            return self._event(now, capture, c_down, rumble=rumble)
        if self.phase == "sampling":
            self._collect(samples)
            if (now - self._phase_started) >= self.sample_s:
                return self._finish(now, capture, c_down)
            return self._event(now, capture, c_down)
        return self._event(now, capture, c_down)

    def _enter_countdown(self, now: float) -> None:
        self.phase = "countdown"
        self._phase_started = now
        self._announced_second = 0
        self._blink_on = None

    def _enter_sampling(self, now: float, samples: dict[str, tuple[Vec3, Vec3]]) -> None:
        self.phase = "sampling"
        self._phase_started = now
        self._blink_on = None
        self._pending_restore = True
        self._targets = tuple(samples)
        self._gyro = {key: [] for key in self._targets}
        self._accel = {key: [] for key in self._targets}
        self._moved = False
        self._collect(samples)

    def _collect(self, samples: dict[str, tuple[Vec3, Vec3]]) -> None:
        for key in self._targets:
            pair = samples.get(key)
            if pair is None:
                continue
            gyro, accel = pair
            self._gyro[key].append(gyro)
            self._accel[key].append(accel)
            if max(abs(axis) for axis in gyro) > self.move_dps:
                self._moved = True

    def _finish(self, now: float, capture: bool, c_down: bool) -> RecalEvent:
        self.phase = "idle"
        self._hold_started = None
        self._pending_restore = True
        self._need_release = _trigger(self.which, capture, c_down)
        if self._moved or not self._targets:
            return self._event(
                now,
                capture,
                c_down,
                rumble="reject",
                notice="Moved during calibration. Bias was not changed.",
            )
        biases: dict[str, Vec3] = {}
        aligns: dict[str, Vec3] = {}
        for key in self._targets:
            gyro_samples = self._gyro.get(key) or []
            accel_samples = self._accel.get(key) or []
            if len(gyro_samples) < self.min_samples or len(accel_samples) < self.min_samples:
                return self._event(
                    now,
                    capture,
                    c_down,
                    rumble="reject",
                    notice="Not enough still samples. Bias was not changed.",
                )
            accel_mean = _mean(accel_samples)
            magnitude = math.sqrt(sum(axis * axis for axis in accel_mean))
            if not 0.75 <= magnitude <= 1.25:
                return self._event(
                    now,
                    capture,
                    c_down,
                    rumble="reject",
                    notice="That was not a 1 g rest. Bias was not changed.",
                )
            for sample in accel_samples:
                drift = math.dist(sample, accel_mean)
                if drift > self.move_g:
                    return self._event(
                        now,
                        capture,
                        c_down,
                        rumble="reject",
                        notice="Moved during calibration. Bias was not changed.",
                    )
            biases[key] = _mean(gyro_samples)
            aligns[key] = accel_mean
        return self._event(
            now,
            capture,
            c_down,
            rumble="accept",
            notice="Gyro bias updated. This pose now reads flat.",
            biases=biases,
            aligns=aligns,
        )

    def _suppress(self, capture: bool, c_down: bool) -> tuple[bool, bool]:
        if self.passthrough or self.phase not in {"countdown", "sampling"}:
            # The hold phase emits the countdown transition in the same update
            # that crosses the threshold, and that update already set phase.
            return False, False
        if self.which == "capture":
            return True, False
        if self.which == "c":
            return False, True
        return True, True

    def _notice_for(self, now: float) -> str:
        if self.phase == "holding":
            return "Keep holding to recalibrate."
        if self.phase == "countdown":
            left = max(0, math.ceil(self.countdown_s - (now - self._phase_started)))
            return f"Recalibrate in {left}. Set the controllers down flat."
        if self.phase == "sampling":
            return "Hold still."
        return ""

    def _blink(self, now: float) -> bool | None:
        if self.phase != "countdown":
            return None
        on = int((now - self._phase_started) / 0.25) % 2 == 0
        if on == self._blink_on:
            return None
        self._blink_on = on
        return on

    def _event(
        self,
        now: float,
        capture: bool,
        c_down: bool,
        *,
        rumble: str | None = None,
        notice: str | None = None,
        biases: dict[str, Vec3] | None = None,
        aligns: dict[str, Vec3] | None = None,
        announce: bool | None = None,
    ) -> RecalEvent:
        suppress_capture, suppress_c = self._suppress(capture, c_down)
        text = self._notice_for(now) if notice is None else notice
        restore = self._pending_restore
        self._pending_restore = False
        if announce is None:
            announce = bool(text) or rumble is not None or self.phase != "idle"
        return RecalEvent(
            phase=self.phase,
            notice=text,
            suppress_capture=suppress_capture,
            suppress_c=suppress_c,
            announce=announce,
            rumble=rumble,
            blink=self._blink(now),
            restore_leds=restore,
            biases=biases,
            aligns=aligns,
        )
