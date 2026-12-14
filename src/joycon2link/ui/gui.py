"""Desktop window and system tray.

The radio thread owns the controllers. This module only reads snapshots and
writes settings back through the hub. `--console` never imports it.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from joycon2link import __version__
from joycon2link.config import save_config
from joycon2link.hub import Hub
from joycon2link.input.mouse_mode import normalize_mouse_combo
from joycon2link.protocol.motion import parse_axis
from joycon2link.ui.autostart import apply_start_with_windows
from joycon2link.ui.pad_art import MotionBox, PadCanvas, PadSlot
from joycon2link.ui.summary import battery_text, connection_summary

try:
    from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
    from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
    from PySide6.QtWidgets import (
        QApplication,
        QButtonGroup,
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSlider,
        QSizePolicy,
        QSpinBox,
        QSplitter,
        QSystemTrayIcon,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "PySide6 is required for the window. Install it with "
        'pip install -e ".[gui]" or run with --console.'
    ) from exc


STYLESHEET = """
QWidget {
    background: #101114;
    color: #e8eaed;
    font-family: "Segoe UI", "Helvetica Neue", sans-serif;
    font-size: 13px;
}
QLabel, QCheckBox, QRadioButton { background: transparent; }
QMainWindow { background: #101114; }
QScrollArea { border: none; background: #101114; }
QScrollArea > QWidget > QWidget { background: #101114; }
QTabWidget::pane { border: none; }
QTabBar::tab { color: #bbc4d2; background: #1a1e26; padding: 10px 18px;
              border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 3px; }
QTabBar::tab:selected { background: #323947; color: white; border-bottom: 2px solid #fe6486; }
QTabBar::tab:disabled { color: #747c8a; }
QFrame#card {
    background: #181b22;
    border: 1px solid #2c313c;
    border-radius: 14px;
}
QFrame#banner {
    background: #243044;
    border: 1px solid #3d5278;
    border-radius: 10px;
}
QLabel#title { font-size: 22px; font-weight: 650; letter-spacing: 0.2px; }
QLabel#subtle { color: #8b93a7; }
QLabel#live { color: #7ee0c6; font-family: "Cascadia Mono", Consolas, monospace; }
QLabel#warn { color: #e6c07b; font-family: "Cascadia Mono", Consolas, monospace; }
QLabel#bad { color: #ff7b72; font-family: "Cascadia Mono", Consolas, monospace; }
QLabel#mutedmono { color: #8b93a7; font-family: "Cascadia Mono", Consolas, monospace; }
QLabel#pill {
    background: #222733;
    border-radius: 9px;
    padding: 4px 10px;
    color: #c5d0e0;
}
QPushButton {
    background: #222733;
    border: 1px solid #343b4d;
    border-radius: 8px;
    padding: 7px 14px;
}
QPushButton:hover { background: #2a3142; }
QPushButton:checked { background: #71364e; border-color: #bb6584; }
QPushButton#primary { background: #a74766; border: 1px solid #d77394; color: #fff6fa; }
QPushButton#primary:hover { background: #bb5274; }
QFrame#pairCard { background: #181b22; border: 1px solid #2c313c; border-radius: 14px; }
QLabel#batteryStatus { color: #a9ddc9; padding: 4px 8px; background: #222733; border-radius: 7px; }
QRadioButton#connectionOption { padding: 12px; border: 1px solid #343b4d; border-radius: 10px; }
QRadioButton#connectionOption:checked { background: #382330; border: 1px solid #d77394; }
QPlainTextEdit, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #12141a;
    border: 1px solid #2c313c;
    border-radius: 8px;
    padding: 4px 8px;
    selection-background-color: #a74766;
}
QComboBox { padding-right: 30px; }
QComboBox::drop-down { width: 26px; border: none; }
QComboBox::down-arrow { image: url("@down@"); width: 14px; height: 10px; }
QSlider::groove:horizontal { height: 4px; background: #2c313c; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 16px; height: 16px; margin: -6px 0; background: #7ee0c6; border-radius: 8px;
}
QCheckBox { spacing: 8px; padding: 2px 0; }
QRadioButton { spacing: 10px; }
QCheckBox::indicator, QRadioButton::indicator, QMenu::indicator:non-exclusive, QMenu::indicator:exclusive {
    width: 16px; height: 16px; border: 2px solid #c3cbda; border-radius: 3px; background: #12141a;
}
QCheckBox::indicator:hover, QRadioButton::indicator:hover,
QCheckBox::indicator:focus, QRadioButton::indicator:focus { border-color: #fe83a1; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked, QMenu::indicator:checked {
    background: #7ee0c6; border-color: #7ee0c6; image: url("@tick@");
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { border-color: #80899b; }
QCheckBox::indicator:disabled:checked, QRadioButton::indicator:disabled:checked { background: #879eab; }
QCheckBox:disabled, QRadioButton:disabled { color: #949cad; }
QDialog { background: #14171d; }
""".replace("@down@", Path(__file__).with_name("down.svg").resolve().as_posix()).replace("@tick@", Path(__file__).with_name("tick.svg").resolve().as_posix())


def _app_icon() -> QIcon:
    return QIcon(str(Path(__file__).with_name("joycon2link.svg")))


class StickPad(QWidget):
    """Small crosshair. +x is right, +y is up, matching the calibrator."""

    def __init__(self, size: int = 72) -> None:
        super().__init__()
        self._x = 0.0
        self._y = 0.0
        self.setFixedSize(size, size)

    def set_stick(self, x: float, y: float) -> None:
        self._x = max(-1.0, min(1.0, x))
        self._y = max(-1.0, min(1.0, y))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#12141a"))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 12, 12)
        painter.setPen(QColor("#2c313c"))
        center = self.rect().center()
        painter.drawLine(12, center.y(), self.width() - 12, center.y())
        painter.drawLine(center.x(), 12, center.x(), self.height() - 12)
        radius = 6
        px = center.x() + self._x * (self.width() / 2 - 16)
        py = center.y() - self._y * (self.height() / 2 - 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#7ee0c6"))
        painter.drawEllipse(int(px - radius), int(py - radius), radius * 2, radius * 2)
        painter.end()


class ControllerCard(QFrame):
    def __init__(self, hub: Hub, on_mode) -> None:
        super().__init__()
        self.hub = hub
        self._on_mode = on_mode
        self.address = ""
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.title = QLabel("Joy-Con")
        self.title.setObjectName("title")
        self.title.setStyleSheet("font-size: 16px; font-weight: 650;")
        self.state = QLabel("down")
        self.state.setObjectName("pill")
        header.addWidget(self.title)
        header.addStretch(1)
        self.link_button = QPushButton("Disconnect")
        self.link_button.clicked.connect(lambda: hub.release_link(self.address))
        header.addWidget(self.link_button)
        header.addWidget(self.state)
        layout.addLayout(header)

        self.address_label = QLabel("")
        self.address_label.setObjectName("subtle")
        layout.addWidget(self.address_label)

        stats = QHBoxLayout()
        self.interval = QLabel("interval —")
        self.rate = QLabel("0 Hz")
        self.battery = QLabel("—")
        self.battery.setObjectName("batteryStatus")
        for label in (self.interval, self.rate, self.battery):
            label.setObjectName("live")
            stats.addWidget(label)
        stats.addStretch(1)
        layout.addLayout(stats)

        self.detail = QLabel("")
        self.detail.setObjectName("mutedmono")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

        self.mode_wrap = QWidget()
        mode_row = QHBoxLayout(self.mode_wrap)
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.addWidget(QLabel("Mode"))
        self.mode = QComboBox()
        self.mode.addItem("Dual (pair)", "dual")
        self.mode.addItem("Sideways / split", "sideways")
        self.mode.addItem("Single / upright", "single")
        self.mode.currentIndexChanged.connect(self._mode_changed)
        mode_row.addWidget(self.mode, 1)
        self.mouse_box = QCheckBox("Mouse mode")
        self.mouse_box.toggled.connect(self._mouse_toggled)
        mode_row.addWidget(self.mouse_box)
        layout.addWidget(self.mode_wrap)

        self.canvas = PadCanvas()
        self.pad_slot = PadSlot(self.canvas)
        self.motion_box = MotionBox()
        body = QHBoxLayout()
        body.setSpacing(16)
        body.addStretch(1)
        body.addWidget(self.pad_slot, 4)
        body.addWidget(self.motion_box, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addStretch(1)
        layout.addLayout(body, 1)
        for widget in (self.title, self.address_label, self.interval, self.rate, self.battery):
            widget.setMinimumHeight(widget.fontMetrics().height() + 8)
        self.detail.setMinimumHeight(self.detail.fontMetrics().height() * 2 + 8)

        raw_row = QHBoxLayout()
        self.raw_toggle = QCheckBox("Show raw gyro and accel")
        self.raw_toggle.toggled.connect(self._raw_toggled)
        raw_row.addWidget(self.raw_toggle)
        self.recenter = QPushButton("Recenter")
        self.recenter.clicked.connect(self._recenter)
        raw_row.addWidget(self.recenter)
        self.calibrate = QPushButton("Calibrate sticks")
        self.calibrate.clicked.connect(self._calibrate)
        raw_row.addWidget(self.calibrate)
        raw_row.addStretch(1)
        layout.addLayout(raw_row)
        self.raw_label = QLabel("")
        self.raw_label.setObjectName("mutedmono")
        self.raw_label.setWordWrap(True)
        self.raw_label.hide()
        layout.addWidget(self.raw_label)

        self.hid_wrap = QWidget()
        hid_col = QVBoxLayout(self.hid_wrap)
        hid_col.setContentsMargins(0, 0, 0, 0)
        self.cloak_box = QCheckBox("Hide original from games (HidHide)")
        self.cloak_box.setMinimumHeight(28)
        self.cloak_box.toggled.connect(self._cloak_toggled)
        hid_col.addWidget(self.cloak_box)
        dead_row = QHBoxLayout()
        dead_row.addWidget(QLabel("Stick deadzone"))
        self.deadzone_box = QDoubleSpinBox()
        self.deadzone_box.setRange(0.0, 0.40)
        self.deadzone_box.setSingleStep(0.01)
        self.deadzone_box.setDecimals(2)
        self.deadzone_box.setValue(0.08)
        self.deadzone_box.valueChanged.connect(self._deadzone_changed)
        dead_row.addWidget(self.deadzone_box)
        hid_col.addLayout(dead_row)
        self.capture = QPushButton("Capture raw reports (30 s)")
        self.capture.clicked.connect(self._capture)
        hid_col.addWidget(self.capture)
        self.hid_note = QLabel("")
        self.hid_note.setWordWrap(True)
        self.hid_note.setObjectName("subtle")
        hid_col.addWidget(self.hid_note)
        self.hid_wrap.hide()
        layout.addWidget(self.hid_wrap)
        self._raw_info: dict = {}

    def _mode_changed(self) -> None:
        if not self.address:
            return
        self._on_mode(self.address, self.mode.currentData())

    def _mouse_toggled(self, checked: bool) -> None:
        if not self.address:
            return
        self.hub.set_mouse_enabled(self.address, checked)

    def _raw_toggled(self, checked: bool) -> None:
        self.raw_label.setVisible(checked)
        if checked:
            self.raw_label.setText(_raw_text(self._raw_info))

    def _recenter(self) -> None:
        self.canvas.reset_attitude()
        if self.address:
            self.hub.request_recal()

    def _calibrate(self) -> None:
        if not self.address:
            return
        from joycon2link.ui.stick_wizard import StickCalWizard

        StickCalWizard(self.hub, self.address, self).exec()

    def _capture(self) -> None:
        if self.address:
            self.hub.start_hid_capture(self.address, 30)

    def _cloak_toggled(self, checked: bool) -> None:
        if not self.address:
            return
        message = self.hub.set_hid_cloak(self.address, checked)
        self.hid_note.setText(message)
        if checked and _hidhide_missing(message):
            self.cloak_box.blockSignals(True)
            self.cloak_box.setChecked(False)
            self.cloak_box.blockSignals(False)

    def set_viewer_active(self, active: bool) -> None:
        self.canvas.set_active(active)

    def _deadzone_changed(self, value: float) -> None:
        if self.address:
            self.hub.set_hid_deadzone(self.address, float(value))

    def tick(self, now: float) -> None:
        self.canvas.tick(now)
        self.motion_box.set_quat(self.canvas.quat)

    def show_info(self, info: dict) -> None:
        self.link_button.setVisible(bool(info.get("pc_link")))
        self.link_button.setText("Disconnecting..." if info.get("link_paused") else "Disconnect")
        self.link_button.setEnabled(not info.get("link_paused"))
        self.link_button.setToolTip("Clear this session. Press a button or SYNC to reconnect.")
        self.address = str(info.get("address") or "")
        label = str(info.get("label") or "Controller")
        self.title.setText(label)
        connected = bool(info.get("connected"))
        state = (info.get("grip_connection") or "connected") if connected else str(info.get("detail") or "down")
        self.state.setText(state)
        color = "#7ee0c6" if connected else "#8b93a7"
        if connected and float(info.get("hz") or 0) < 40:
            color = "#e6c07b"
        self.state.setStyleSheet(
            f"color: {color}; background: #222733; border-radius: 9px; padding: 4px 10px;"
        )
        self.address_label.setText(self.address)
        interval = info.get("interval_ms")
        iv = f"{interval:.2f} ms" if isinstance(interval, (int, float)) else "—"
        hz = float(info.get("hz") or 0.0)
        jitter = float(info.get("jitter_ms") or 0.0)
        self.interval.setText(f"interval {iv}")
        self.rate.setText(f"{hz:5.1f} Hz   jitter {jitter:.2f} ms")
        rate_name = "live" if hz >= 80 or not connected else "warn" if hz >= 40 else "bad"
        self.rate.setObjectName(rate_name)
        self.rate.style().unpolish(self.rate)
        self.rate.style().polish(self.rate)
        self.battery.setText(battery_text(info.get("battery_mv"), info.get("charging_state")))
        gyro = "gyro locked" if info.get("gyro_ready") else "gyro learning"
        extra = info.get("detail") or ""
        note = info.get("sideways_note") or ""
        if note:
            extra = f"{note}   {extra}"
        if info.get("motion_available") is False:
            extra = "no motion   " + extra
        elif info.get("dsu_slot") is not None:
            extra = f"DSU slot {info['dsu_slot']}   {extra}"
        self.detail.setText(
            f"{gyro}   gap {float(info.get('max_gap_ms') or 0):.1f} ms   "
            f"DLE {info.get('dle_tx_octets')}   {extra}"
        )
        self._raw_info = info
        self.canvas.set_sample(info)
        if self.raw_label.isVisible():
            self.raw_label.setText(_raw_text(info))
        joycon = info.get("model") in {"left", "right"}
        self.mode_wrap.setVisible(joycon)
        desired = info.get("mode") or "dual"
        if self.mode.currentData() != desired and not self.mode.view().isVisible():
            self.mode.blockSignals(True)
            index = max(0, self.mode.findData(desired))
            self.mode.setCurrentIndex(index)
            self.mode.blockSignals(False)
        self.mouse_box.setEnabled(info.get("mouse_available", True))
        mode = "Mouse · Auto" if info.get("mouse_auto") else "Mouse mode"
        if info.get("mouse_enabled") and info.get("mouse"):
            mode += " · Lifted" if info["mouse"][2] else " · Surface"
        elif info.get("mouse_auto"):
            mode += " · Off"
        self.mouse_box.setText(mode)
        mouse_on = bool(info.get("mouse_enabled"))
        if self.mouse_box.isChecked() != mouse_on:
            self.mouse_box.blockSignals(True)
            self.mouse_box.setChecked(mouse_on)
            self.mouse_box.blockSignals(False)
        mouse = info.get("mouse")
        if mouse and self.raw_label.isVisible():
            lifted = " lifted" if mouse[2] else ""
            self.raw_label.setText(self.raw_label.text() + f"\nMouse  {mouse[0]:+d},{mouse[1]:+d}{lifted}")
        hid = info.get("source") == "hid"
        self.hid_wrap.setVisible(hid)
        if hid:
            from joycon2link.input.hidhide import hidhide_status

            cloak = bool(info.get("hid_cloak"))
            if self.cloak_box.isChecked() != cloak and not self.cloak_box.hasFocus():
                self.cloak_box.blockSignals(True)
                self.cloak_box.setChecked(cloak)
                self.cloak_box.blockSignals(False)
            if not self.hid_note.text():
                status = hidhide_status()
                if _hidhide_missing(status):
                    self.hid_note.setText(status)
            zone = float(info.get("deadzone") if info.get("deadzone") is not None else 0.08)
            if abs(self.deadzone_box.value() - zone) > 0.001 and not self.deadzone_box.hasFocus():
                self.deadzone_box.blockSignals(True)
                self.deadzone_box.setValue(zone)
                self.deadzone_box.blockSignals(False)


class _Half(QWidget):
    """One side of a dual-mode pair. The shared row lives on the parent card."""

    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        self.title = QLabel("Joy-Con")
        self.title.setStyleSheet("font-size: 15px; font-weight: 650;")
        self.state = QLabel("down")
        head = QHBoxLayout()
        head.addWidget(self.title)
        head.addStretch(1)
        self.link_button = QPushButton("Disconnect")
        self.link_button.clicked.connect(lambda: hub.release_link(self._address))
        head.addWidget(self.link_button)
        self.mouse_box = QCheckBox("Mouse mode")
        self.mouse_box.setToolTip("Send this hand's motion as a desktop mouse")
        self.mouse_box.toggled.connect(self._mouse_toggled)
        head.addWidget(self.mouse_box)
        head.addWidget(self.state)
        layout.addLayout(head)
        self.stats = QLabel("—")
        self.stats.setObjectName("live")
        self.stats.setWordWrap(True)
        self.stats.setMinimumHeight(40)
        self.title.setMinimumHeight(24)
        layout.addWidget(self.stats)
        self.battery = QLabel("🔋\n—")
        self.battery.setObjectName("batteryStatus")
        self.battery.setAccessibleName("Battery level")
        self.battery.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas = PadCanvas(compact=True)
        self.pad_slot = PadSlot(self.canvas)
        self.motion_box = MotionBox()
        body = QHBoxLayout()
        body.setSpacing(16)
        body.addStretch(1)
        body.addWidget(self.pad_slot, 3)
        body.addWidget(self.battery, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addWidget(self.motion_box, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addStretch(1)
        layout.addLayout(body, 1)
        self.raw_toggle = QCheckBox("Show raw gyro and accel")
        self.raw_toggle.toggled.connect(self._raw_toggled)
        layout.addWidget(self.raw_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        self.calibrate = QPushButton("Calibrate sticks")
        self.calibrate.clicked.connect(self._calibrate)
        layout.addWidget(self.calibrate, alignment=Qt.AlignmentFlag.AlignLeft)
        self._address = ""
        self.raw_label = QLabel("")
        self.raw_label.setObjectName("mutedmono")
        self.raw_label.setWordWrap(True)
        self.raw_label.hide()
        layout.addWidget(self.raw_label)
        self._raw_info: dict = {}

    def _mouse_toggled(self, checked: bool) -> None:
        if self._address:
            self.hub.set_mouse_enabled(self._address, checked)

    def _raw_toggled(self, checked: bool) -> None:
        self.raw_label.setVisible(checked)
        if checked:
            self.raw_label.setText(_raw_text(self._raw_info))

    def _calibrate(self) -> None:
        if not self._address:
            return
        from joycon2link.ui.stick_wizard import StickCalWizard

        parent = self.parent()
        hub = getattr(parent, "hub", None)
        if hub is None:
            return
        StickCalWizard(hub, self._address, self).exec()

    def show_info(self, info: dict) -> None:
        self.link_button.setVisible(bool(info.get("pc_link")))
        self.link_button.setText("Disconnecting..." if info.get("link_paused") else "Disconnect")
        self.link_button.setEnabled(not info.get("link_paused"))
        self.link_button.setToolTip("Clear this session. Press a button or SYNC to reconnect.")
        self._address = str(info.get("address") or "")
        self.mouse_box.blockSignals(True)
        self.mouse_box.setEnabled(info.get("mouse_available", True))
        mode = "Mouse · Auto" if info.get("mouse_auto") else "Mouse mode"
        if info.get("mouse_enabled") and info.get("mouse"):
            mode += " · Lifted" if info["mouse"][2] else " · Surface"
        elif info.get("mouse_auto"):
            mode += " · Off"
        self.mouse_box.setText(mode)
        self.mouse_box.setChecked(bool(info.get("mouse_enabled")))
        self.mouse_box.blockSignals(False)
        self.mouse_box.setVisible(bool(self._address))
        self.title.setText(str(info.get("label") or "Joy-Con"))
        connected = bool(info.get("connected"))
        self.state.setText((info.get("grip_connection") or "connected") if connected else str(info.get("detail") or "down"))
        interval = info.get("interval_ms")
        iv = f"{interval:.2f} ms" if isinstance(interval, (int, float)) else "—"
        from joycon2link.ui.summary import battery_text

        slot = f" · DSU slot {info['dsu_slot']}" if info.get("dsu_slot") is not None else ""
        self.stats.setText(f"{iv}   {float(info.get('hz') or 0):.0f} Hz{slot}")
        battery = battery_text(info.get("battery_mv"), info.get("charging_state"))
        level = battery.split(" · ")[0]
        self.battery.setText(f"🔋\n{level.capitalize() if level != '-' else '—'}")
        self.battery.setToolTip(battery)
        self._raw_info = info
        self.canvas.set_sample(info)
        if self.raw_label.isVisible():
            self.raw_label.setText(_raw_text(info))


class PairCard(QFrame):
    """Left and right Joy-Cons in dual mode, side by side, one control row."""

    def __init__(self, hub: Hub, on_mode) -> None:
        super().__init__()
        self.hub = hub
        self._on_mode = on_mode
        self.setObjectName("pairCard")
        self.left_address = ""
        self.right_address = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        from joycon2link.output.players import LAYOUTS, LAYOUT_LABELS

        self.manual_presets = QWidget()
        presets = QHBoxLayout(self.manual_presets)
        presets.setContentsMargins(0, 0, 0, 0)
        self._layout_group = QButtonGroup(self)
        self._layout_group.setExclusive(True)
        self.layout_buttons: dict[str, QPushButton] = {}
        for key in LAYOUTS:
            button = QPushButton(LAYOUT_LABELS[key])
            button.setCheckable(True)
            button.setObjectName(f"layout-{key}")
            button.clicked.connect(lambda _checked=False, name=key: self._apply_layout(name))
            self._layout_group.addButton(button)
            self.layout_buttons[key] = button
            presets.addWidget(button)
        layout.addWidget(self.manual_presets)
        self.direct_layout = QLabel("Join and split in Lichii")
        self.direct_layout.setObjectName("subtle")
        layout.addWidget(self.direct_layout)
        halves = QHBoxLayout()
        self.left = _Half(hub)
        self.right = _Half(hub)
        halves.addWidget(self.left, 1)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        line.setStyleSheet("color: #2c313c;")
        halves.addWidget(line)
        halves.addWidget(self.right, 1)
        layout.addLayout(halves, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("L"))
        self.left_mode = QComboBox()
        self.right_mode = QComboBox()
        for box in (self.left_mode, self.right_mode):
            box.addItem("Dual", "dual")
            box.addItem("Sideways", "sideways")
            box.addItem("Single", "single")
        self.left_mode.currentIndexChanged.connect(lambda: self._mode(self.left_address, self.left_mode))
        row.addWidget(self.left_mode)
        row.addWidget(QLabel("R"))
        self.right_mode.currentIndexChanged.connect(lambda: self._mode(self.right_address, self.right_mode))
        row.addWidget(self.right_mode)
        recal = QPushButton("Recalibrate")
        recal.clicked.connect(self._recalibrate)
        row.addWidget(recal)
        self.leds = QLabel("LEDs  player 1 on both")
        self.leds.setObjectName("subtle")
        row.addWidget(self.leds)
        row.addStretch(1)
        layout.addLayout(row)

    def _recalibrate(self) -> None:
        self.left.canvas.reset_attitude()
        self.right.canvas.reset_attitude()
        self.hub.request_recal()

    def set_viewer_active(self, active: bool) -> None:
        self.left.canvas.set_active(active)
        self.right.canvas.set_active(active)

    def tick(self, now: float) -> None:
        self.left.canvas.tick(now)
        self.right.canvas.tick(now)
        self.left.motion_box.set_quat(self.left.canvas.quat)
        self.right.motion_box.set_quat(self.right.canvas.quat)

    def _mode(self, address: str, box: QComboBox) -> None:
        if address:
            self._on_mode(address, box.currentData())

    def _apply_layout(self, name: str) -> None:
        self.hub.set_player_layout(name)

    def show_pair(self, left: dict, right: dict) -> None:
        self.manual_presets.setVisible(self.hub.direct is None)
        self.direct_layout.setVisible(self.hub.direct is not None)
        self.left_address = str(left.get("address") or "")
        self.right_address = str(right.get("address") or "")
        self.left.show_info(left)
        self.right.show_info(right)
        chosen = self.hub.cfg.player_layout
        for key, button in self.layout_buttons.items():
            button.blockSignals(True)
            button.setChecked(key == chosen)
            button.blockSignals(False)
        self._set_mode(self.left_mode, left.get("mode") or "dual")
        self._set_mode(self.right_mode, right.get("mode") or "dual")

    @staticmethod
    def _set_mode(box: QComboBox, mode: str) -> None:
        if box.currentData() == mode or box.view().isVisible():
            return
        box.blockSignals(True)
        box.setCurrentIndex(max(0, box.findData(mode)))
        box.blockSignals(False)


class SettingsPage(QWidget):
    def __init__(self, hub: Hub, parent=None) -> None:
        super().__init__(parent)
        self.hub = hub
        self.owner = parent
        self.pages = QTabWidget()
        self.forms = {}
        for section in ("General", "Shortcuts", "Mouse", "Manual", "Dongle"):
            contents = QWidget()
            layout = QFormLayout(contents)
            layout.setContentsMargins(20, 18, 20, 18)
            layout.setSpacing(12)
            layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(contents)
            self.pages.addTab(scroll, section)
            self.forms[section] = layout
        self.pages.setTabEnabled(3, hub.direct is None)
        self.pages.setTabEnabled(4, hub.cfg.backend == "bumble" or
                                 (hub.cfg.backend == "auto" and getattr(hub, "dedicated", False)))
        cfg = hub.cfg
        form = self.forms["General"]
        self.virtual_mode = QComboBox()
        for label, value in (("Only while Steam is running (avoids double input in Lichii)", "auto"),
                             ("Always", "on"), ("Never", "off")):
            self.virtual_mode.addItem(label, value)
        self.virtual_mode.setCurrentIndex(max(0, self.virtual_mode.findData(cfg.virtual_with_direct)))
        self.virtual_mode.setToolTip(
            "With Lichii Direct on, Lichii already gets the Joy-Cons. The virtual Xbox pad is for Steam "
            "and other apps; in Lichii bind player 1 to Lichii Direct. Restart required."
        )
        form.addRow("Xbox pad with Lichii Direct", self.virtual_mode)
        self.focus_handoff = QCheckBox("Hand off by focused window (Lichii vs. Steam and other apps)")
        self.focus_handoff.setChecked(cfg.focus_handoff)
        self.focus_handoff.setToolTip(
            "With Lichii Direct on: while Lichii is in front it gets the Joy-Cons through Lichii Direct and "
            "the Xbox pad only sends Guide (tap Home for the Steam overlay; tap Home again to go back, hold "
            "Home to go back without Guide; Capture+Home is HOME in Lichii). Any other window gets the full "
            "Xbox pad and Lichii Direct goes idle. Restart required."
        )
        form.addRow("", self.focus_handoff)
        self.hide_joycons = QCheckBox("Hide Joy-Cons from other apps (Steam-friendly)")
        self.hide_joycons.setChecked(cfg.hide_joycons)
        self.hide_joycons.setToolTip(
            "Uses HidHide so Steam and other apps only see JoyCon2Link's virtual Xbox pad. "
            "Steam Input can stay on. Undone when JoyCon2Link exits."
        )
        self.hide_status = QLabel(self._hide_text())
        self.hide_status.setWordWrap(True)
        self.hide_setup = QPushButton("Set up hiding (asks for admin once)")
        self.hide_setup.clicked.connect(self._setup_hiding)
        self.hide_setup.setVisible("setup needed" in self.hide_status.text())
        form.addRow("Steam", _row(self.hide_joycons, self.hide_setup))
        form.addRow("", self.hide_status)
        from PySide6.QtCore import QTimer as _QTimer

        self._hide_timer = _QTimer(self)
        self._hide_timer.timeout.connect(self._refresh_hide)
        self._hide_timer.start(1000)
        short = self.forms["Shortcuts"]
        manual = self.forms["Manual"]
        mouse = self.forms["Mouse"]
        self.actions = {}
        for action, label in (("mouse", "Mouse mode"), ("grip", "Switch grip profile"),
                              ("recal", "Recalibrate motion"), ("layout", "Cycle player layout")):
            local = QCheckBox("Manual")
            direct = QCheckBox("Lichii Direct")
            local.setChecked(getattr(cfg, action + "_shortcut"))
            direct.setChecked(cfg.direct_actions.get(action, cfg.direct_local_shortcuts))
            self.actions[action] = (local, direct)
            short.addRow(label, _row(local, direct))
        note = QLabel("Unchecked shortcuts leave the buttons available to other apps. "
                      "If both holds use SL + SR, Direct prioritizes mouse and Manual prioritizes grip. "
                      "Configure Direct Join/Split in Lichii’s hotkey settings.")
        note.setWordWrap(True)
        short.addRow(note)
        self.mouse_policy = QComboBox()
        for label, value in (("Automatic when requested by Lichii", "automatic"),
                             ("Manual only", "manual"), ("Off", "off")):
            self.mouse_policy.addItem(label, value)
        self.mouse_policy.setCurrentIndex(self.mouse_policy.findData(cfg.mouse_policy))
        self.mouse_target = QComboBox()
        self.mouse_target.addItem("Game", "game")
        self.mouse_target.addItem("Windows cursor", "cursor")
        self.mouse_target.setCurrentIndex(self.mouse_target.findData(cfg.mouse_target))
        mouse.addRow("Mode", self.mouse_policy)
        mouse.addRow("Target", self.mouse_target)
        info = QLabel("Automatic activates only with Direct and Game selected. "
                      "A card or shortcut can override a request until the game releases it.")
        info.setWordWrap(True)
        mouse.addRow(info)

        self.accel = [QLineEdit(part) for part in cfg.accel_map]
        self.gyro = [QLineEdit(part) for part in cfg.gyro_map]
        accel_row = QHBoxLayout()
        gyro_row = QHBoxLayout()
        for box in self.accel:
            accel_row.addWidget(box)
        for box in self.gyro:
            gyro_row.addWidget(box)
        manual.addRow("Accel map", _wrap(accel_row))
        manual.addRow("Gyro map", _wrap(gyro_row))

        self.deadzone = QDoubleSpinBox()
        self.deadzone.setRange(0.0, 0.40)
        self.deadzone.setSingleStep(0.01)
        self.deadzone.setDecimals(2)
        self.deadzone.setValue(cfg.stick_deadzone)
        form.addRow("Stick deadzone", self.deadzone)

        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(cfg.dsu_port)
        manual.addRow("DSU port", self.port)
        self.idle_sleep = QSpinBox()
        self.idle_disconnect = QSpinBox()
        for field, value, label in (
            (self.idle_sleep, cfg.idle_sleep_minutes, "Sleep (drop Bluetooth link)"),
            (self.idle_disconnect, cfg.idle_disconnect_minutes, "Disconnect (clear session)"),
        ):
            field.setRange(0, 1440)
            field.setSpecialValueText("Never")
            field.setSuffix(" min")
            field.setValue(value)
            field.setToolTip("Minutes since last input. Sleep releases Bluetooth and keeps the card. "
                             "Disconnect clears the session like the card button. Both allow wake or SYNC.")
            form.addRow(label, field)

        self.hold = QSlider(Qt.Orientation.Horizontal)
        self.hold.setRange(5, 50)
        self.hold.setValue(int(round(cfg.recal_hold_s * 10)))
        self.hold_label = QLabel(self._hold_text())
        self.hold.valueChanged.connect(lambda _v: self.hold_label.setText(self._hold_text()))
        hold_row = QHBoxLayout()
        hold_row.addWidget(self.hold, 1)
        hold_row.addWidget(self.hold_label)
        short.addRow("Recalibrate hold", _wrap(hold_row))

        self.which = QComboBox()
        for label, value in (
            ("Capture, C, or either", "either"),
            ("Capture (left) only", "capture"),
            ("C (right) only", "c"),
            ("Capture and C together", "both"),
        ):
            self.which.addItem(label, value)
        index = max(0, self.which.findData(cfg.recal_buttons))
        self.which.setCurrentIndex(index)
        short.addRow("Recalibrate buttons", self.which)

        self.passthrough = QCheckBox("Keep sending Capture / C to the game after the hold")
        self.passthrough.setChecked(cfg.recal_passthrough)
        short.addRow("", self.passthrough)

        self.usb_grip = QCheckBox("Prefer USB when the Joy-Con 2 grip is plugged in")
        self.usb_grip.setChecked(cfg.usb_grip)
        self.usb_grip.setToolTip("Uses each wired hand as soon as it sends input. Unplug to allow Bluetooth again.")
        self.usb_search = QCheckBox("Search wirelessly when USB grip is unplugged")
        self.usb_search.setChecked(cfg.usb_unplug_search)
        self.usb_search.setToolTip(
            "When a hand leaves the USB grip, scan and connect over Bluetooth right away. "
            "Bonded hands wake on their own a few seconds after USB power is lost."
        )
        self.close_tray = QCheckBox("Close button hides to the tray")
        self.close_tray.setChecked(cfg.close_to_tray)
        self.min_tray = QCheckBox("Minimize hides to the tray")
        self.min_tray.setChecked(cfg.minimize_to_tray)
        self.start_min = QCheckBox("Start minimized to the tray")
        self.start_min.setChecked(cfg.start_minimized)
        self.start_win = QCheckBox("Start with Windows")
        self.start_win.setChecked(cfg.start_with_windows)
        self.show_console = QCheckBox("Show a console window for the live log")
        self.show_console.setChecked(cfg.show_console)
        self.dual_motion = QComboBox()
        self.dual_motion.addItem("Right Joy-Con", "right")
        self.dual_motion.addItem("Left Joy-Con", "left")
        self.dual_motion.setCurrentIndex(0 if cfg.dual_motion != "left" else 1)
        manual.addRow("Motion 1 (slot 0)", self.dual_motion)
        self.claim_pairing = QCheckBox("Pairs were taken over by this PC (Joy-Con 2 wakes here)")
        self.claim_pairing.setChecked(bool(cfg.claim_pairing))
        self.claim_pairing.setToolTip(
            "Writes this PC's address, and the long-term key that goes with it, into the "
            "controller's single bond slot, the way a console does. A controller left bonded "
            "to a console needs SYNC on that console to go back."
        )
        self.forms["Dongle"].addRow("Take over pairing", self.claim_pairing)
        self.sideways_l = QComboBox()
        self.sideways_r = QComboBox()
        for box, value in ((self.sideways_l, cfg.sideways_l), (self.sideways_r, cfg.sideways_r)):
            box.addItem("Console grip", "auto")
            box.addItem("Turn 90° clockwise", "cw")
            box.addItem("Turn 90° counter-clockwise", "ccw")
            index = box.findData(str(value))
            box.setCurrentIndex(index if index >= 0 else 0)
            box.setToolTip(
                "Extra quarter turn for a Joy-Con held sideways. Watch the card: its detail "
                "line says which way the stick is being sent while you tilt it."
            )
        manual.addRow("Left Joy-Con sideways", self.sideways_l)
        manual.addRow("Right Joy-Con sideways", self.sideways_r)
        self.steer_l = QComboBox()
        self.steer_r = QComboBox()
        self.steer_invert_l = QCheckBox("Flip steering")
        self.steer_invert_r = QCheckBox("Flip steering")
        for box, value in ((self.steer_l, cfg.steer_l), (self.steer_r, cfg.steer_r)):
            for name in ("roll", "pitch", "yaw"):
                box.addItem(name.capitalize(), name)
            index = box.findData(str(value))
            box.setCurrentIndex(index if index >= 0 else 0)
            box.setToolTip(
                "Which motion axis steers in a wheel game. Try each on a kart: the wheel "
                "should turn the way you tilt it, and pushing it forward should not steer."
            )
        self.steer_invert_l.setChecked(bool(cfg.steer_invert_l))
        self.steer_invert_r.setChecked(bool(cfg.steer_invert_r))
        self.measure_wheel = QPushButton("Measure…")
        self.measure_wheel.setToolTip(
            "Hold the wheel level, then tilt it fully left, then fully right. The axis "
            "that moves is the one that steers."
        )
        self.measure_wheel.clicked.connect(self._measure_wheel)
        manual.addRow("Left wheel steering", _row(self.steer_l, self.steer_invert_l))
        manual.addRow("Right wheel steering", _row(self.steer_r, self.steer_invert_r))
        manual.addRow("", self.measure_wheel)
        self.mode_hold = QDoubleSpinBox()
        self.mode_hold.setRange(0.4, 4.0)
        self.mode_hold.setSingleStep(0.1)
        self.mode_hold.setDecimals(1)
        self.mode_hold.setValue(float(cfg.mode_hold_s))
        self.mode_hold.setSuffix(" s")
        self.mode_hold.setToolTip(
            "How long SL+SR must be held on one Joy-Con before the grip switches "
            "between one combined pad and the saved game profile. "
            "JoyCon2Link cannot read the SYNC button, so this is the closest thing."
        )
        self.mode_buttons = QComboBox()
        for label, value in (("SL+SR", "sl+sr"), ("Capture / C", "capture"), ("Stick click", "stick")):
            self.mode_buttons.addItem(label, value)
        index = self.mode_buttons.findData(str(cfg.mode_hold_buttons))
        self.mode_buttons.setCurrentIndex(index if index >= 0 else 0)
        short.addRow("Switch grip hold", _row(self.mode_hold, self.mode_buttons))
        self.mouse_combo = QLineEdit(cfg.mouse_combo.upper().replace("+", " + "))
        self.mouse_combo.setToolTip(
            "Use Joy-Con button names such as SL + SR, L + UP, or STICK_L. "
            "Hold all listed buttons on the same Joy-Con."
        )
        self.mouse_hold = QDoubleSpinBox()
        self.mouse_hold.setRange(0.1, 10.0)
        self.mouse_hold.setSingleStep(0.1)
        self.mouse_hold.setDecimals(1)
        self.mouse_hold.setSuffix(" s")
        self.mouse_hold.setValue(cfg.mouse_hold_s)
        def update_mouse_fields(*_):
            enabled = any(box.isChecked() for box in self.actions["mouse"])
            self.mouse_combo.setEnabled(enabled)
            self.mouse_hold.setEnabled(enabled)
        for box in self.actions["mouse"]:
            box.toggled.connect(update_mouse_fields)
        update_mouse_fields()
        self.mouse_feedback = QCheckBox("Vibrate briefly when mouse mode changes")
        self.mouse_feedback.setChecked(cfg.mouse_feedback)
        self.mouse_suppress_clicks = QCheckBox("Keep mouse buttons from reaching games")
        self.mouse_suppress_clicks.setChecked(cfg.mouse_suppress_clicks)
        short.addRow("Mouse shortcut hold", _row(self.mouse_combo, self.mouse_hold))
        mouse.addRow("", self.mouse_feedback)
        mouse.addRow("", self.mouse_suppress_clicks)
        self.save_profile = QPushButton("Save current grip as kart")
        self.save_profile.setToolTip(
            "Stores the current layout, sideways turns and steering axes under [profiles.kart]."
        )
        self.save_profile.clicked.connect(self._save_profile)
        manual.addRow("", self.save_profile)
        self.hotkey = QLineEdit(cfg.layout_hotkey)
        self.hotkey.setPlaceholderText("off — example ctrl+alt+j")
        short.addRow("Layout hotkey", self.hotkey)
        flags = QVBoxLayout()
        usb_box = QVBoxLayout()
        usb_box.addWidget(self.usb_grip)
        usb_box.addWidget(self.usb_search)
        form.addRow("USB grip", _wrap(usb_box))
        for box in (self.close_tray, self.min_tray, self.start_min, self.start_win, self.show_console):
            flags.addWidget(box)
        form.addRow("Tray", _wrap(flags))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.owner._close_settings)
        root = QVBoxLayout(self)
        hint = QLabel(
            "Axis maps use entries like -x, +y, z. Flat on a Joy-Con 2 reads y=-1. "
            "The DSU port is used the next time the program starts."
        )
        hint.setWordWrap(True)
        hint.setObjectName("subtle")
        manual.addRow(hint)
        root.addWidget(self.pages, 1)
        root.addWidget(buttons)

    def _hide_text(self) -> str:
        cloak = getattr(self.hub, "cloak", None)
        text = "Joy-Con hiding: " + (cloak.status if cloak is not None else "starts with the controller session")
        if cloak is not None and getattr(cloak, "update_needed", False):
            text += ". USB commands: setup needed (helper update) - click Set up hiding once more, asks for admin once"
        bulk = getattr(self.hub, "usb_cmd_status", None) or {}
        if bulk:
            text += ". USB grip commands: " + ", ".join(f"{side} {state or '...'}" for side, state in sorted(bulk.items()))
        return text

    def _refresh_hide(self) -> None:
        text = self._hide_text()
        if self.hide_status.text() != text:
            self.hide_status.setText(text)
        self.hide_setup.setVisible("setup needed" in text)

    def _setup_hiding(self) -> None:
        cloak = getattr(self.hub, "cloak", None)
        if cloak is None:
            return
        self.hide_setup.setEnabled(False)
        message = cloak.install()
        self.hide_setup.setEnabled(True)
        self.hide_status.setText("Joy-Con hiding: " + message)
        if message.startswith("Hiding is set up"):
            cloak.set_enabled(self.hide_joycons.isChecked())

    def _save_profile(self) -> None:
        self.hub.save_profile("kart")
        self.save_profile.setText("Saved as kart")
        self.save_profile.setEnabled(False)

    def _measure_wheel(self) -> None:
        from joycon2link.ui.wheel_wizard import WheelSetupDialog

        target = None
        for info in self.hub.snapshot().controllers:
            if info.get("mode") == "sideways" and info.get("model") in {"left", "right"}:
                target = info
                break
        if target is None:
            QMessageBox.information(
                self,
                "Set up wheel",
                "Put one Joy-Con in Sideways mode first, then run this again.",
            )
            return
        side = "l" if target["model"] == "left" else "r"
        dialog = WheelSetupDialog(self.hub, str(target["address"]), side, self)
        if dialog.exec():
            box = self.steer_l if side == "l" else self.steer_r
            index = box.findData(getattr(self.hub.cfg, f"steer_{side}"))
            if index >= 0:
                box.setCurrentIndex(index)
            flip = self.steer_invert_l if side == "l" else self.steer_invert_r
            flip.setChecked(bool(getattr(self.hub.cfg, f"steer_invert_{side}")))

    def _hold_text(self) -> str:
        return f"{self.hold.value() / 10:.1f} s"

    def _save(self) -> None:
        try:
            accel = tuple(box.text().strip() for box in self.accel)
            gyro = tuple(box.text().strip() for box in self.gyro)
            if len(accel) != 3 or len(gyro) != 3:
                raise ValueError("each map needs three axes")
            for spec in accel + gyro:
                parse_axis(spec)
        except ValueError as exc:
            QMessageBox.warning(self, "Settings", f"Axis map: {exc}")
            return
        cfg = self.hub.cfg
        mouse_combo = cfg.mouse_combo
        if any(box.isChecked() for box in self.actions["mouse"]):
            try:
                mouse_combo = normalize_mouse_combo(self.mouse_combo.text())
            except ValueError as exc:
                QMessageBox.warning(self, "Mouse shortcut", str(exc))
                self.mouse_combo.setFocus()
                return
        dsu_changed = int(self.port.value()) != cfg.dsu_port
        cfg.accel_map = accel  # type: ignore[assignment]
        cfg.gyro_map = gyro  # type: ignore[assignment]
        cfg.stick_deadzone = float(self.deadzone.value())
        cfg.dsu_port = int(self.port.value())
        cfg.idle_sleep_minutes = self.idle_sleep.value()
        cfg.idle_disconnect_minutes = self.idle_disconnect.value()
        cfg.recal_hold_s = self.hold.value() / 10.0
        cfg.recal_buttons = str(self.which.currentData())
        cfg.recal_passthrough = self.passthrough.isChecked()
        cfg.usb_grip = self.usb_grip.isChecked()
        cfg.usb_unplug_search = self.usb_search.isChecked()
        cfg.close_to_tray = self.close_tray.isChecked()
        cfg.minimize_to_tray = self.min_tray.isChecked()
        cfg.start_minimized = self.start_min.isChecked()
        cfg.start_with_windows = self.start_win.isChecked()
        cfg.show_console = self.show_console.isChecked()
        cfg.dual_motion = str(self.dual_motion.currentData())
        cfg.claim_pairing = self.claim_pairing.isChecked()
        cfg.sideways_l = str(self.sideways_l.currentData())
        cfg.sideways_r = str(self.sideways_r.currentData())
        cfg.steer_l = str(self.steer_l.currentData())
        cfg.steer_r = str(self.steer_r.currentData())
        cfg.steer_invert_l = self.steer_invert_l.isChecked()
        cfg.steer_invert_r = self.steer_invert_r.isChecked()
        cfg.mode_hold_s = float(self.mode_hold.value())
        cfg.mode_hold_buttons = str(self.mode_buttons.currentData())
        for action, (local, direct) in self.actions.items():
            setattr(cfg, action + "_shortcut", local.isChecked())
            cfg.direct_actions[action] = direct.isChecked()
        cfg.direct_local_shortcuts = all(cfg.direct_actions.values())
        cfg.virtual_with_direct = str(self.virtual_mode.currentData())
        cfg.direct_virtual = cfg.virtual_with_direct == "on"
        cfg.focus_handoff = self.focus_handoff.isChecked()
        hide = self.hide_joycons.isChecked()
        if hide != cfg.hide_joycons:
            cloak = getattr(self.hub, "cloak", None)
            if cloak is not None:
                cloak.set_enabled(hide)
            cfg.hide_joycons = hide
        self.hub.release_mouse_buttons()
        cfg.mouse_policy = self.mouse_policy.currentData()
        cfg.mouse_target = self.mouse_target.currentData()
        cfg.mouse_combo = mouse_combo
        cfg.mouse_hold_s = self.mouse_hold.value()
        cfg.mouse_feedback = self.mouse_feedback.isChecked()
        cfg.mouse_suppress_clicks = self.mouse_suppress_clicks.isChecked()
        cfg.layout_hotkey = self.hotkey.text().strip()
        path = cfg.config_path
        if path is None:
            from joycon2link.config import bundle_root

            path = bundle_root() / "joycon2link.toml"
        save_config(path, cfg)
        message = apply_start_with_windows(cfg.start_with_windows, sys.executable)
        from joycon2link.ui.console_window import set_console_visible

        message = f"{message} {set_console_visible(cfg.show_console)}"
        self.hub.note(message)
        self.hub.apply_runtime(cfg, dsu_endpoint_changed=dsu_changed)
        self.owner.apply_layout_hotkey()
        self.owner._close_settings()


def _wrap(layout) -> QWidget:
    widget = QWidget()
    widget.setLayout(layout)
    return widget


def _row(*widgets) -> QWidget:
    box = QHBoxLayout()
    for widget in widgets:
        box.addWidget(widget)
    box.addStretch(1)
    return _wrap(box)


class MainWindow(QMainWindow):
    def __init__(self, hub: Hub, stop_event) -> None:
        super().__init__()
        self.hub = hub
        self.stop_event = stop_event
        self._quitting = False
        self._cards: dict[str, ControllerCard] = {}
        self.setWindowTitle(f"JoyCon2Link {__version__}")
        self.setWindowIcon(_app_icon())
        self.resize(1100, 720)
        self.setMinimumSize(900, 600)

        root = QWidget()
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(root, "Controllers")
        self.settings_host = QWidget()
        self.settings_layout = QVBoxLayout(self.settings_host)
        self.tabs.addTab(self.settings_host, "Settings")
        from joycon2link.ui.support import ReportingPage, HelpPage
        self.tabs.addTab(ReportingPage(hub), "Reporting")
        self.tabs.addTab(HelpPage(self._open_setup), "Help")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.setCentralWidget(self.tabs)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 16, 18, 12)
        outer.setSpacing(10)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        title = QLabel(f"JoyCon2Link {__version__}")
        title.setObjectName("title")
        subtitle = QLabel(
            "Independent project, not affiliated with Nintendo. "
            "Joy-Con is named only to identify the hardware."
        )
        subtitle.setObjectName("subtle")
        subtitle.setWordWrap(True)
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        outer.addLayout(header)
        buttons = QHBoxLayout()
        self.pair_button = QPushButton("Pair controller")
        self.pair_button.setObjectName("primary")
        self.pair_button.clicked.connect(self.hub.request_pair)
        setup_button = QPushButton("Connection setup")
        setup_button.clicked.connect(self._open_setup)
        recal_button = QPushButton("Recalibrate")
        recal_button.clicked.connect(self.hub.request_recal)
        buttons.addWidget(self.pair_button)
        buttons.addWidget(setup_button)
        buttons.addWidget(recal_button)
        emulator_button = QPushButton("Emulator setup")
        emulator_button.clicked.connect(self._open_emulator_help)
        buttons.addWidget(emulator_button)
        buttons.addStretch(1)
        outer.addLayout(buttons)

        meta = QFrame()
        meta.setObjectName("card")
        meta_layout = QVBoxLayout(meta)
        meta_layout.setContentsMargins(14, 10, 14, 10)
        self.dongle = QLabel("Opening dongle…")
        self.dongle.setObjectName("live")
        self.dongle.setWordWrap(True)
        self.dsu = QLabel("DSU")
        self.dsu.setObjectName("mutedmono")
        self.dsu.setWordWrap(True)
        meta_layout.addWidget(self.dongle)
        meta_layout.addWidget(self.dsu)
        outer.addWidget(meta)

        self.banner = QFrame()
        self.banner.setObjectName("banner")
        banner_layout = QHBoxLayout(self.banner)
        self.banner_label = QLabel("")
        self.banner_label.setWordWrap(True)
        banner_layout.addWidget(self.banner_label)
        self.banner.hide()
        outer.addWidget(self.banner)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.addStretch(1)
        self.card_host = QWidget()
        self.card_host.setMaximumWidth(1100)
        self.card_host.setMinimumWidth(560)
        self.card_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.card_layout = QGridLayout(self.card_host)
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(10)
        holder_layout.addWidget(self.card_host, 10)
        holder_layout.addStretch(1)
        self.scroll.setWidget(holder)
        self.pair_card: PairCard | None = None
        self._layout_key: tuple | None = None

        self.log_toggle = QCheckBox("Show event log")
        self.log_toggle.setChecked(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(72)
        self.log.setFont(QFont("Cascadia Mono", 10))
        log_page = QWidget()
        log_layout = QVBoxLayout(log_page)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addWidget(self.log_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        log_layout.addWidget(self.log)
        self.log_toggle.toggled.connect(self._toggle_log)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(self.scroll)
        self.splitter.addWidget(log_page)
        self.splitter.setStretchFactor(0, 5)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([480, 140])
        outer.addWidget(self.splitter, 1)

        self._build_tray()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(1000)
        self._frame_timer = QTimer(self)
        self._frame_timer.setInterval(16)
        self._frame_timer.timeout.connect(self._frame_tick)
        self._layout_shortcut: QShortcut | None = None
        self.apply_layout_hotkey()
        self._refresh()

    def _toggle_log(self, checked: bool) -> None:
        self.log.setVisible(checked)

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("JoyCon2Link")
        menu = QMenu(self)
        self.tray.setContextMenu(menu)
        menu.aboutToShow.connect(self._fill_tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self._fill_tray_menu()

    def _fill_tray_menu(self) -> None:
        menu = self.tray.contextMenu()
        menu.clear()
        visible = self.isVisible() and not self.isMinimized()
        toggle = QAction("Hide" if visible else "Show", self)
        toggle.triggered.connect(self._toggle_visible)
        menu.addAction(toggle)
        snap = self.hub.snapshot()
        summary = QAction(connection_summary(snap.dongle, snap.controllers), self)
        summary.setEnabled(False)
        menu.addAction(summary)
        menu.addSeparator()
        recal = QAction("Recalibrate", self)
        recal.triggered.connect(self.hub.request_recal)
        menu.addAction(recal)
        profile = self.hub.cfg.active_profile
        switch = QAction(
            f"Switch to one combined pad" if profile else "Switch to game profile (kart)",
            self,
        )
        switch.triggered.connect(self.hub.toggle_game_mode)
        if not profile and "kart" not in self.hub.cfg.profiles:
            switch.setEnabled(False)
        menu.addAction(switch)
        from joycon2link.output.players import LAYOUTS, LAYOUT_LABELS

        for key in LAYOUTS:
            action = QAction(LAYOUT_LABELS[key], self)
            action.setCheckable(True)
            action.setChecked(self.hub.cfg.player_layout == key)
            action.triggered.connect(lambda _checked=False, name=key: self.hub.set_player_layout(name))
            menu.addAction(action)
        emulator = QAction("Emulator setup", self)
        emulator.triggered.connect(self._open_emulator_help)
        menu.addAction(emulator)
        setup = QAction("Setup wizard", self)
        setup.triggered.connect(self._open_setup)
        menu.addAction(setup)
        mouse = QAction(
            "Mouse to cursor" if self.hub.cfg.mouse_target == "cursor" else "Mouse to focused game",
            self,
        )
        mouse.triggered.connect(self._toggle_mouse_target)
        menu.addAction(mouse)
        log_action = QAction("Open log file", self)
        log_action.triggered.connect(self._open_log)
        menu.addAction(log_action)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self.shutdown)
        menu.addAction(quit_action)

    def _tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._toggle_visible()

    def _toggle_visible(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_can_hide(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def apply_layout_hotkey(self) -> None:
        if self._layout_shortcut is not None:
            self._layout_shortcut.setEnabled(False)
            self._layout_shortcut.deleteLater()
            self._layout_shortcut = None
        from joycon2link.ui.hotkey import register_win_hotkey, unregister_win_hotkey

        unregister_win_hotkey(int(self.winId() or 0))
        spec = self.hub.cfg.layout_hotkey.strip()
        if not spec or not self.hub.local_shortcuts_enabled():
            return
        if sys.platform == "win32":
            note = register_win_hotkey(int(self.winId() or 0), spec)
            if note:
                self.hub.note(note)
            return
        sequence = QKeySequence(spec)
        if sequence.isEmpty():
            self.hub.note(f"Layout hotkey {spec!r} was not recognized.")
            return
        self._layout_shortcut = QShortcut(sequence, self)
        self._layout_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._layout_shortcut.activated.connect(self.hub.cycle_player_layout)

    def _open_emulator_help(self) -> None:
        EmulatorHelp(self.hub, self).exec()

    def _open_settings(self) -> None:
        self.tabs.setCurrentIndex(1)

    def _tab_changed(self, index):
        if index == 1 and not self.settings_layout.count():
            self.settings_layout.addWidget(SettingsPage(self.hub, self))

    def _close_settings(self):
        self.tabs.setCurrentIndex(0)
        item = self.settings_layout.takeAt(0)
        if item:
            item.widget().deleteLater()

    def _open_setup(self) -> None:
        from joycon2link.ui.wizard import SetupWizard

        SetupWizard(self.hub, self).exec()

    def _toggle_mouse_target(self) -> None:
        cfg = self.hub.cfg
        self.hub.release_mouse_buttons()
        cfg.mouse_target = "game" if cfg.mouse_target == "cursor" else "cursor"
        path = cfg.config_path
        if path is not None:

            save_config(path, cfg)
        label = "the Windows cursor" if cfg.mouse_target == "cursor" else "the focused game"
        self.hub.set_banner(f"Mouse target is {label}.")
        self.hub.note(self.hub.snapshot().notice)

    def _refresh(self) -> None:
        if self.stop_event.is_set() and not self._quitting:
            self.shutdown()
            return
        self.hub.poll_recal()
        snap = self.hub.snapshot()
        self.dongle.setText(snap.dongle or "Detecting Bluetooth")
        output = "Lichii Direct enabled" if self.hub.direct is not None else "Manual / DSU"
        self.dsu.setText(f"{output}  ·  {snap.dsu or 'DSU'}")
        if snap.notice:
            self.banner_label.setText(snap.notice)
            self.banner.show()
        else:
            self.banner.hide()
        self._sync_cards(snap.controllers)
        text = "\n".join(snap.log)
        if self.log.toPlainText() != text:
            at_end = self.log.verticalScrollBar().value() >= self.log.verticalScrollBar().maximum() - 4
            self.log.setPlainText(text)
            if at_end:
                self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        self.tray.setToolTip(connection_summary(snap.dongle, snap.controllers)[:120])
        message = self.hub.take_layout_message()
        if message:
            self.tray.showMessage(
                "JoyCon2Link",
                message,
                QSystemTrayIcon.MessageIcon.Information,
                2000,
            )

    def _frame_tick(self) -> None:
        if not self._viewer_visible():
            self._frame_timer.stop()
            return
        now = time.monotonic()
        if self.pair_card is not None:
            self.pair_card.tick(now)
        for card in self._cards.values():
            card.tick(now)

    def _viewer_visible(self) -> bool:
        return self.isVisible() and not self.isMinimized()

    def _apply_visibility(self) -> None:
        shown = self._viewer_visible()
        self._timer.setInterval(120 if shown else 1000)
        if shown:
            if not self._frame_timer.isActive():
                self._frame_timer.start()
        else:
            self._frame_timer.stop()
        for card in self._cards.values():
            card.set_viewer_active(shown)
        if self.pair_card is not None:
            self.pair_card.set_viewer_active(shown)

    def _open_log(self) -> None:
        from joycon2link.config import bundle_root
        from joycon2link.ui.console_window import open_log_file

        path = bundle_root() / self.hub.cfg.log_path
        try:
            open_log_file(path)
        except Exception as exc:
            self.hub.note(f"could not open the log: {exc}")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_key = None
        self._place_cards()

    def _sync_cards(self, controllers: tuple[dict, ...]) -> None:
        rows = list(controllers) or [
            {
                "label": "No controller yet",
                "address": "",
                "model": "",
                "connected": False,
                "interval_ms": None,
                "hz": 0.0,
                "jitter_ms": 0.0,
                "max_gap_ms": 0.0,
                "gyro_ready": False,
                "left_stick": (0.0, 0.0),
                "right_stick": (0.0, 0.0),
                "detail": "Hold SYNC on a Joy-Con, or turn on a pad Windows already knows.",
                "battery_mv": None,
                "charging_state": None,
                "mode": "dual",
                "buttons_down": (),
                "motion": None,
                "dle_tx_octets": None,
            }
        ]
        left = next(
            (
                info
                for info in rows
                if info.get("connected")
                and info.get("model") == "left"
                and info.get("mode") not in {"sideways", "single"}
            ),
            None,
        )
        right = next(
            (
                info
                for info in rows
                if info.get("connected")
                and info.get("model") == "right"
                and info.get("mode") not in {"sideways", "single"}
            ),
            None,
        )
        paired = {str(left.get("address")), str(right.get("address"))} if left and right else set()
        if left and right:
            if self.pair_card is None:
                self.pair_card = PairCard(self.hub, self._set_mode)
            self.pair_card.show_pair(left, right)
        elif self.pair_card is not None:
            self.pair_card.deleteLater()
            self.pair_card = None
            self._layout_key = None
        seen: set[str] = set()
        order: list[str] = []
        for info in rows:
            key = str(info.get("address") or "") or "__empty__"
            if key in paired:
                continue
            seen.add(key)
            order.append(key)
            card = self._cards.get(key)
            if card is None:
                card = ControllerCard(self.hub, self._set_mode)
                self._cards[key] = card
                self._layout_key = None
            card.show_info(info)
            if key == "__empty__":
                card.mode.setEnabled(False)
        for key in list(self._cards):
            if key not in seen:
                self._cards.pop(key).deleteLater()
                self._layout_key = None
        self._order = order
        self._place_cards()
        self._fit_cards()
        shown = self._viewer_visible()
        for card in self._cards.values():
            card.set_viewer_active(shown)
        if self.pair_card is not None:
            self.pair_card.set_viewer_active(shown)

    def _fit_cards(self) -> None:
        """Keep the card column at its layout height so the scroll area scrolls
        instead of stacking the drawing on top of the controls."""

        needed = self.card_layout.totalMinimumSize().height() + 12
        self.card_host.setMinimumHeight(needed)
        holder = self.scroll.widget()
        if holder is not None:
            holder.setMinimumHeight(needed)

    def _place_cards(self) -> None:
        width = max(self.card_host.width(), self.width() - 40)
        cols = max(1, width // 480)
        key = (cols, bool(self.pair_card), tuple(getattr(self, "_order", ())))
        if key == self._layout_key:
            return
        self._layout_key = key
        while self.card_layout.count():
            self.card_layout.takeAt(0)
        row = 0
        if self.pair_card is not None:
            self.card_layout.addWidget(self.pair_card, 0, 0, 1, cols)
            row = 1
        order = getattr(self, "_order", [])
        for index, name in enumerate(order):
            card = self._cards.get(name)
            if card is None:
                continue
            self.card_layout.addWidget(card, row + index // cols, index % cols)

    def _set_mode(self, address: str, mode: str) -> None:
        if not address:
            return
        self.hub.set_mode(address, mode)

    def nativeEvent(self, eventType, message):  # noqa: N802
        if sys.platform == "win32" and eventType == b"windows_generic_MSG":
            try:
                import ctypes
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x0312 and int(msg.wParam) == 1:
                    self.hub.cycle_player_layout()
                    return True, 0
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_visibility()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._apply_visibility()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._apply_visibility()
        if (
            event.type() == QEvent.Type.WindowStateChange
            and self.isMinimized()
            and self.hub.cfg.minimize_to_tray
            and self._tray_can_hide()
            and not self._quitting
        ):
            QTimer.singleShot(0, self._hide_minimized)

    def _hide_minimized(self) -> None:
        self.hide()
        self.setWindowState(Qt.WindowState.WindowNoState)

    def closeEvent(self, event) -> None:  # noqa: N802
        if (
            not self._quitting
            and self.hub.cfg.close_to_tray
            and self._tray_can_hide()
        ):
            event.ignore()
            self.hide()
            self.tray.showMessage(
                "JoyCon2Link",
                "Still running. Right-click the tray icon to quit.",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )
            return
        self.shutdown()
        event.accept()

    def shutdown(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._timer.stop()
        self._frame_timer.stop()
        self.stop_event.set()
        self.tray.hide()
        QApplication.quit()


class EmulatorHelp(QDialog):
    def __init__(self, hub: Hub, parent=None) -> None:
        super().__init__(parent)
        self.hub = hub
        self.settings = QSettings("JoyCon2Link", "JoyCon2Link")
        self.setWindowTitle("Emulator setup")
        direct_setup = QPushButton("Install or update Lichii Direct…")
        direct_setup.setObjectName("primary")
        direct_setup.clicked.connect(self._direct_setup)
        self.resize(520, 360)
        cfg = hub.cfg
        host = f"{cfg.dsu_host}:{cfg.dsu_port}"
        motion = "left Joy-Con" if cfg.dual_motion == "left" else "right Joy-Con"
        text = QLabel(
            "Close Lichii before applying. JoyCon2Link installs profiles for Dual, Sideways, "
            "and Upright, then sets up P1 and P2 for your current grip. It backs up Lichii's "
            "settings before changing the active bindings.\n\n"
            f"Manual setup for other emulators uses virtual pad 1 or 2 and DSU {host}. "
            f"In Dual mode, the {motion} uses the first motion slot."
        )
        text.setWordWrap(True)
        self.lichii_path = QLineEdit(str(self.settings.value("lichii_config", "")))
        self.lichii_path.setPlaceholderText("Lichii's qt-config.ini")
        self.lichii_path.setAccessibleName("Lichii config path")
        browse = QPushButton("Browse")
        browse.clicked.connect(self._browse_lichii)
        apply = QPushButton("Apply current grip to Lichii")
        apply.clicked.connect(self._apply_lichii)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.insertWidget(0, direct_setup)
        layout.addWidget(_row(self.lichii_path, browse))
        layout.addWidget(apply)
        layout.addWidget(buttons)

    def _direct_setup(self):
        from .companion import CompanionDialog
        dialog = CompanionDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _browse_lichii(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Lichii configuration", self.lichii_path.text(), "Lichii config (qt-config.ini)"
        )
        if path:
            self.lichii_path.setText(path)

    def _apply_lichii(self) -> None:
        from joycon2link.setup.lichii import install_mappings

        if not self.lichii_path.text().strip():
            self._browse_lichii()
        text = self.lichii_path.text().strip()
        if not text:
            return
        path = Path(text)
        try:
            backup = install_mappings(path, self.hub.cfg, self.hub.profile_snapshot())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Lichii setup", str(exc))
            return
        self.settings.setValue("lichii_config", str(path))
        message = "Lichii profiles are installed and the current grip is mapped."
        if backup is not None:
            message += f"\n\nBackup saved as {backup.name}."
        QMessageBox.information(self, "Lichii setup", message)


def _raw_text(info: dict) -> str:
    motion = info.get("motion") or {}
    accel = motion.get("accel") or info.get("raw_accel") or (0.0, 0.0, 0.0)
    gyro = info.get("raw_gyro") or (
        motion.get("pitch") or 0.0,
        motion.get("yaw") or 0.0,
        motion.get("roll") or 0.0,
    )
    ax, ay, az = accel
    lines = [
        f"Accel  {ax:+.3f}  {ay:+.3f}  {az:+.3f} g",
        f"Gyro   p {gyro[0]:+.2f}   y {gyro[1]:+.2f}   r {gyro[2]:+.2f} °/s",
    ]
    raw = info.get("raw_sticks")
    if raw and raw[0] and raw[1]:
        lx, ly = info.get("left_stick") or (0.0, 0.0)
        rx, ry = info.get("right_stick") or (0.0, 0.0)
        lines.append(
            f"L raw {raw[0][0]},{raw[0][1]} → {lx:+.2f},{ly:+.2f}   "
            f"R raw {raw[1][0]},{raw[1][1]} → {rx:+.2f},{ry:+.2f}"
        )
    if info.get("motion_available") is False:
        lines.append("Motion  none (IMU stayed at zero)")
    return "\n".join(lines)


def _hidhide_missing(message: str) -> bool:
    text = message.lower()
    return "not installed" in text or "does not cloak" in text or "windows driver" in text


def run_gui(hub: Hub, stop_event, *, start_worker=None, start_minimized: bool = False,
            skip_setup: bool = False) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(_app_icon())
    app.setStyleSheet(STYLESHEET)
    window = MainWindow(hub, stop_event)
    needs_setup = not skip_setup and not hub.cfg.setup_complete
    if needs_setup:
        hub.set_banner("Open Connection setup to choose a Bluetooth connection or enable Lichii Direct.")
    # Cyclic destruction of Qt wrappers must not run on a HID worker.
    import gc
    automatic = gc.isenabled()
    collector = QTimer(app)
    ticks = 0

    def collect_on_gui():
        nonlocal ticks
        ticks += 1
        if ticks % 60 == 0:
            gc.collect(2)
        elif gc.get_count()[0] >= gc.get_threshold()[0]:
            gc.collect(1 if ticks % 5 == 0 else 0)

    if automatic:
        gc.disable()
        collector.timeout.connect(collect_on_gui)
        collector.start(1000)
    try:
        if start_worker is not None:
            start_worker()
            window.apply_layout_hotkey()
        if (start_minimized or hub.cfg.start_minimized) and not needs_setup:
            window.hide()
        else:
            window.show()
        app.exec()

    finally:
        collector.stop()
        if automatic:
            gc.collect()
            gc.enable()
