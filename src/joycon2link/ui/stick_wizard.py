"""Per-controller stick calibration. The math is Qt-free so tests can run it.

Step 1 records a still center and the noise around that mean.
Step 2 records how far each stick travels in each direction.
Step 3 is a preview: the saved block overrides SPI and the learned idle center.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from joycon2link.input.switch_proto import StickCal, apply_stick_cal, radial_deadzone

IDLE_SPAN = 1400


@dataclass(frozen=True)
class IdleReading:
    center: tuple[float, float]
    noise_counts: float


def idle_summary(samples: list[tuple[int, int]]) -> IdleReading:
    if not samples:
        return IdleReading((0.0, 0.0), 0.0)
    cx = sum(sample[0] for sample in samples) / len(samples)
    cy = sum(sample[1] for sample in samples) / len(samples)
    noise = max(math.hypot(sample[0] - cx, sample[1] - cy) for sample in samples)
    return IdleReading((cx, cy), noise)


def suggest_deadzone(noise_counts: float, span: float = IDLE_SPAN) -> float:
    """A deadzone just above the measured jitter, never past 0.15."""

    if noise_counts <= 0 or span <= 0:
        return 0.08
    suggestion = (noise_counts / span) * 2.0
    return max(0.02, min(0.15, suggestion))


def profile_from_edges(
    center: tuple[float, float],
    samples: list[tuple[int, int]],
) -> StickCal:
    if not samples:
        cx, cy = int(center[0]), int(center[1])
        return StickCal(cx, cy, IDLE_SPAN, IDLE_SPAN, IDLE_SPAN, IDLE_SPAN)
    xs = [sample[0] for sample in samples]
    ys = [sample[1] for sample in samples]
    cx, cy = center
    above_x = max(200, int(round(max(xs) - cx)))
    below_x = max(200, int(round(cx - min(xs))))
    above_y = max(200, int(round(max(ys) - cy)))
    below_y = max(200, int(round(cy - min(ys))))
    return StickCal(int(round(cx)), int(round(cy)), above_x, above_y, below_x, below_y)


INVERT_KEYS = (
    "invert_left_x",
    "invert_left_y",
    "invert_right_x",
    "invert_right_y",
)


def preview_stick(
    raw: tuple[int, int],
    cal: StickCal,
    deadzone: float,
    *,
    invert_x: bool = False,
    invert_y: bool = False,
) -> tuple[float, float]:
    x, y = apply_stick_cal(raw[0], raw[1], cal)
    if invert_x:
        x = -x
    if invert_y:
        y = -y
    return radial_deadzone(x, y, deadzone, (x, y), hysteresis=0.0)


def entry_from_profiles(
    left: StickCal,
    right: StickCal,
    deadzone: float,
    invert: dict | None = None,
) -> dict:
    def pack(cal: StickCal) -> list[int]:
        return [cal.center_x, cal.center_y, cal.above_x, cal.above_y, cal.below_x, cal.below_y]

    flags = {key: False for key in INVERT_KEYS}
    if invert:
        for key in INVERT_KEYS:
            flags[key] = bool(invert.get(key))
    return {
        "left": pack(left),
        "right": pack(right),
        "deadzone": round(float(deadzone), 3),
        **flags,
    }


try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import (
        QCheckBox,
        QDialog,
        QDialogButtonBox,
        QDoubleSpinBox,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QVBoxLayout,
    )
except ImportError:  # pragma: no cover
    QDialog = object  # type: ignore


class StickCalWizard(QDialog):  # type: ignore[misc]
    """Three steps. Samples come from the live snapshot, not a second reader."""

    def __init__(self, hub, address: str, parent=None) -> None:
        super().__init__(parent)
        self.hub = hub
        self.address = address
        self.setWindowTitle("Calibrate sticks")
        self.resize(460, 280)
        self._step = 1
        self._idle_l: list[tuple[int, int]] = []
        self._idle_r: list[tuple[int, int]] = []
        self._edge_l: list[tuple[int, int]] = []
        self._edge_r: list[tuple[int, int]] = []
        self._ticks = 0
        self._left_cal: StickCal | None = None
        self._right_cal: StickCal | None = None
        self.text = QLabel("Leave both sticks untouched.")
        self.text.setWordWrap(True)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.deadzone = QDoubleSpinBox()
        self.deadzone.setRange(0.0, 0.40)
        self.deadzone.setSingleStep(0.01)
        self.deadzone.setDecimals(2)
        self.deadzone.setValue(0.08)
        self.deadzone.hide()
        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.hide()
        saved = {}
        for info_key, entry in getattr(hub.cfg, "stick_cals", {}).items():
            if info_key == address and isinstance(entry, dict):
                saved = entry
                break
        self.invert = {
            "invert_left_x": QCheckBox("Left invert X"),
            "invert_left_y": QCheckBox("Left invert Y"),
            "invert_right_x": QCheckBox("Right invert X"),
            "invert_right_y": QCheckBox("Right invert Y"),
        }
        for key, box in self.invert.items():
            box.setChecked(bool(saved.get(key)))
            box.hide()
        self.next_button = QPushButton("Next")
        self.next_button.clicked.connect(self._next)
        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self._save)
        self.save_button.hide()
        self.reset_button = QPushButton("Reset to factory")
        self.reset_button.clicked.connect(self._reset)
        buttons = QHBoxLayout()
        buttons.addWidget(self.next_button)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        close.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.text)
        layout.addWidget(self.detail)
        layout.addWidget(self.deadzone)
        for box in self.invert.values():
            layout.addWidget(box)
        layout.addWidget(self.preview)
        layout.addLayout(buttons)
        layout.addWidget(close)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)
        self._show_step()

    def _sample(self) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
        for info in self.hub.snapshot().controllers:
            if info.get("address") == self.address:
                raw = info.get("raw_sticks")
                if not raw:
                    return None, None
                return raw[0], raw[1]
        return None, None

    def _show_step(self) -> None:
        self._ticks = 0
        if self._step == 1:
            self.text.setText("Step 1 of 3. Leave both sticks centered for 2 seconds.")
            self.next_button.setEnabled(False)
        elif self._step == 2:
            self.text.setText("Step 2 of 3. Rotate each stick around its full edge, then click Next.")
            self.next_button.setEnabled(True)
            self.next_button.show()
        else:
            self.text.setText("Step 3 of 3. Check the live preview, then Save or Cancel.")
            self.next_button.hide()
            self.deadzone.show()
            for box in self.invert.values():
                box.show()
            self.preview.show()
            self.save_button.show()

    def _tick(self) -> None:
        left, right = self._sample()
        self._ticks += 1
        if self._step == 1:
            if left:
                self._idle_l.append(left)
            if right:
                self._idle_r.append(right)
            self.detail.setText(f"{min(self._ticks, 40) / 20:.1f} s")
            if self._ticks >= 40 and (self._idle_l or self._idle_r):
                self._finish_idle()
        elif self._step == 2:
            if left:
                self._edge_l.append(left)
            if right:
                self._edge_r.append(right)
        elif self._step == 3 and self._left_cal and self._right_cal:
            parts = []
            if left:
                shown = preview_stick(
                    left,
                    self._left_cal,
                    self.deadzone.value(),
                    invert_x=self.invert["invert_left_x"].isChecked(),
                    invert_y=self.invert["invert_left_y"].isChecked(),
                )
                parts.append(f"L raw {left[0]},{left[1]} → {shown[0]:+.2f},{shown[1]:+.2f}")
            if right:
                shown = preview_stick(
                    right,
                    self._right_cal,
                    self.deadzone.value(),
                    invert_x=self.invert["invert_right_x"].isChecked(),
                    invert_y=self.invert["invert_right_y"].isChecked(),
                )
                parts.append(f"R raw {right[0]},{right[1]} → {shown[0]:+.2f},{shown[1]:+.2f}")
            self.preview.setText("\n".join(parts) or "Waiting for a report.")

    def _finish_idle(self) -> None:
        reading = idle_summary(self._idle_l or self._idle_r)
        other = idle_summary(self._idle_r or self._idle_l)
        noise = max(reading.noise_counts, other.noise_counts)
        zone = suggest_deadzone(noise)
        self.deadzone.setValue(zone)
        self.detail.setText(
            f"Center L {reading.center[0]:.0f},{reading.center[1]:.0f}  "
            f"R {other.center[0]:.0f},{other.center[1]:.0f}\n"
            f"Noise {noise:.0f} counts. Suggested deadzone {zone:.2f}."
        )
        self._step = 2
        self._show_step()

    def _next(self) -> None:
        if self._step != 2:
            return
        left_center = idle_summary(self._idle_l).center if self._idle_l else (2048.0, 2048.0)
        right_center = idle_summary(self._idle_r).center if self._idle_r else left_center
        self._left_cal = profile_from_edges(left_center, self._edge_l or self._idle_l)
        self._right_cal = profile_from_edges(right_center, self._edge_r or self._idle_r)
        self._step = 3
        self._show_step()

    def _save(self) -> None:
        if self._left_cal is None or self._right_cal is None:
            return
        self.hub.save_stick_cal(
            self.address,
            entry_from_profiles(
                self._left_cal,
                self._right_cal,
                self.deadzone.value(),
                {key: box.isChecked() for key, box in self.invert.items()},
            ),
        )
        self.accept()

    def _reset(self) -> None:
        self.hub.clear_stick_cal(self.address)
        self.accept()
