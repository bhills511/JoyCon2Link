"""Measure a wheel grip instead of guessing how the shell holds the Joy-Con.

Three poses - level, tilted fully left, tilted fully right - are enough to say
which motion axis steers and which way round it is. The result is written to
the same `[sideways]` keys the Settings rows edit, so the wizard and the manual
controls cannot disagree.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from joycon2link.output.wheel import WheelPose, derive

try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import (
        QDialog,
        QDialogButtonBox,
        QLabel,
        QPushButton,
        QVBoxLayout,
    )
except ImportError:  # pragma: no cover
    QDialog = object  # type: ignore

STEPS = (
    ("Hold the wheel level, facing the screen.", "Capture level"),
    ("Tilt the wheel fully to the left, as if turning hard left.", "Capture left"),
    ("Tilt the wheel fully to the right, as if turning hard right.", "Capture right"),
)


@dataclass
class Capture:
    poses: list[WheelPose]


class WheelSetupDialog(QDialog):  # type: ignore[misc]
    """Records three poses and saves the steering axis for one side."""

    def __init__(self, hub, address: str, side: str, parent=None) -> None:
        super().__init__(parent)
        self.hub = hub
        self.address = address
        self.side = side
        self.setWindowTitle("Set up wheel")
        self.resize(460, 260)
        self._poses: list[WheelPose] = []
        self._step = 0
        self.text = QLabel(STEPS[0][0])
        self.text.setWordWrap(True)
        self.live = QLabel("waiting for a report")
        self.live.setObjectName("subtle")
        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.capture = QPushButton(STEPS[0][1])
        self.capture.clicked.connect(self._record)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        layout = QVBoxLayout(self)
        for widget in (self.text, self.live, self.result, self.capture):
            layout.addWidget(widget)
        layout.addWidget(self.buttons)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    def _tick(self) -> None:
        pose = self.hub.wheel_pose(self.address)
        if pose is None:
            self.live.setText("waiting for a report")
            return
        x, y, z = pose.accel
        self.live.setText(f"accel  x {x:+.2f}   y {y:+.2f}   z {z:+.2f}")

    def _record(self) -> None:
        pose = self.hub.wheel_pose(self.address)
        if pose is None:
            self.result.setText("No motion from that controller yet. Press a button on it.")
            return
        self._poses.append(pose)
        self._step += 1
        if self._step < len(STEPS):
            self.text.setText(STEPS[self._step][0])
            self.capture.setText(STEPS[self._step][1])
            return
        reading = derive(self._poses[0], self._poses[1], self._poses[2])
        if reading is None:
            self.text.setText(
                "Those three poses looked identical. Tilt further left and right and try again."
            )
            self._poses.clear()
            self._step = 0
            self.capture.setText(STEPS[0][1])
            return
        self._reading = reading
        self.text.setText("Check it: move the wheel and watch the steering number.")
        self.capture.hide()
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(True)
        self.result.setText(
            f"steering axis {reading.axis}"
            f"{' (flipped)' if reading.invert else ''}, swing {reading.swing:.2f} g"
        )
        self._timer.timeout.disconnect(self._tick)
        self._timer.timeout.connect(self._preview)

    def _preview(self) -> None:
        pose = self.hub.wheel_pose(self.address)
        if pose is None:
            return
        index = {"pitch": 0, "yaw": 1, "roll": 2}[self._reading.axis]
        value = pose.accel[index] * (-1 if self._reading.invert else 1)
        bar = int(max(-20, min(20, value * 20)))
        left = "◀" * max(0, -bar)
        right = "▶" * max(0, bar)
        self.live.setText(f"steering {value:+.2f}  {left}{right}")

    def _save(self) -> None:
        cfg = self.hub.cfg
        setattr(cfg, f"steer_{self.side}", self._reading.axis)
        setattr(cfg, f"steer_invert_{self.side}", self._reading.invert)
        self.hub.note(
            f"wheel for {self.address}: steering axis {self._reading.axis}"
            f"{' flipped' if self._reading.invert else ''}"
        )
        self.hub.save_config_now()
        self.accept()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().closeEvent(event)


@dataclass
class RecordedGrip:
    """Kept for tests: the three poses and when they were taken."""

    poses: list[WheelPose]
    taken: float

    @classmethod
    def start(cls) -> "RecordedGrip":
        return cls(poses=[], taken=time.monotonic())
