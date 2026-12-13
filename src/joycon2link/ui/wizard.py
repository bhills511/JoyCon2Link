"""First-run wizard. Re-open it from the window or the tray.

It writes the radio backend and marks setup complete. It does not replace
drivers by itself.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
import subprocess
import zipfile

from joycon2link.config import bundle_root, save_config
from joycon2link.ble.dongles import ADAPTERS, TESTED_ID, adapter_label, KNOWN_GOOD_IDS
from joycon2link.hub import Hub
from joycon2link.setup.guide import (
    DISCLAIMER,
    HIDHIDE_URL,
    KNOWN_GOOD_TEXT,
    REVERT_STEPS,
    VIGEM_URL,
    ZADIG_STEPS,
    ZADIG_URL,
    firmware_report,
)

try:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import (
        QButtonGroup,
        QCheckBox,
        QComboBox,
        QDialog,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QMessageBox,
        QPushButton,
        QRadioButton,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:  # pragma: no cover
    raise ImportError("PySide6 is required for the setup wizard.") from exc


class SetupWizard(QDialog):
    def __init__(self, hub: Hub, parent=None, *, first_run: bool = False) -> None:
        super().__init__(parent)
        self.hub = hub
        self.first_run = first_run
        self.setWindowTitle("Set up JoyCon2Link")
        self.resize(760, 660)
        self._page = 0
        self._choice = hub.cfg.backend
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(12)
        self.steps = QLabel()
        self.steps.setObjectName("subtle")
        root.addWidget(self.steps)
        self.title = QLabel("Set up this PC")
        self.title.setObjectName("title")
        self.body = QTextEdit()
        self.body.setReadOnly(True)
        self.choices = QWidget()
        choice_col = QVBoxLayout(self.choices)
        self.group = QButtonGroup(self)
        from joycon2link.ble.radio import enumerate_usb
        from joycon2link.ble.winrt_radio import winrt_available

        try:
            adapters = {dev.id_text: dev for dev in enumerate_usb()
                        if dev.id_text in ADAPTERS and dev.hci_interfaces()}
        except Exception:
            adapters = {}
        winrt = winrt_available()
        for key, label, detail, available in (
            ("auto", "Auto (recommended)", "Try a supported dedicated adapter, then Windows Bluetooth.", True),
            ("winrt", "Windows Bluetooth (BLE)", "Use the receiver managed by Windows.", winrt),
            ("bumble", "Dedicated USB Bluetooth adapter",
             "Lower-latency option for compatible adapters. Requires WinUSB.",
             bool(adapters) or self._choice == "bumble"),
            ("hid", "USB grip and gamepads", "Use wired Joy-Con 2 input without Bluetooth scanning.", True),
        ):
            if sys.platform == "linux":
                if key == "winrt":
                    continue
                label, detail = {
                    "auto": ("System Bluetooth (BlueZ)", "Recommended for Steam Deck. Linux controls timing."),
                    "bumble": ("Dedicated USB adapter", "Experimental. Use only a spare, accessible USB radio."),
                    "hid": ("USB grip and gamepads", "No Joy-Con 2 Bluetooth scanning."),
                }[key]
            button = QRadioButton(f"{label}\n{detail}")
            button.setObjectName("connectionOption")
            button.setProperty("backend", key)
            button.setEnabled(available)
            self.group.addButton(button)
            choice_col.addWidget(button)
            if key == self._choice:
                button.setChecked(True)
        self.adapter = QComboBox()
        self.adapter.addItem("Choose a dedicated adapter automatically", "auto")
        for usb_id in ADAPTERS:
            present = usb_id in adapters
            suffix = "" if present else " (not detected)"
            self.adapter.addItem(adapter_label(usb_id) + suffix, usb_id)
            if not present and usb_id != hub.cfg.dongle_select.lower():
                self.adapter.model().item(self.adapter.count() - 1).setEnabled(False)
        self.speed = QComboBox()
        self.speed.addItem("Keep current timing", None)
        self.speed.addItem("Request 7.5 ms for one or two Joy-Cons", 7.5)
        self.speed.addItem("Request 30 ms for one or two Joy-Cons", 30.0)
        previous = hub.cfg.dongle_select.lower()
        if previous != "auto" and self.adapter.findData(previous) < 0:
            self.adapter.addItem(f"Saved adapter ({previous})", previous)
        auto_available = any(d.vidpid in KNOWN_GOOD_IDS for d in adapters.values())
        if adapters and not auto_available:
            self.adapter.model().item(0).setEnabled(False)
        if adapters and previous not in adapters and (
            (self._choice != "bumble" and previous != "auto") or (previous == "auto" and not auto_available)
        ):
            previous = next((k for k in ADAPTERS if k in adapters), "auto")
        self.adapter.setCurrentIndex(max(0, self.adapter.findData(previous)))
        choice_col.addWidget(self.adapter)
        choice_col.addWidget(self.speed)
        self.notice = QLabel()
        self.notice.setObjectName("warn")
        self.notice.setWordWrap(True)
        choice_col.addWidget(self.notice)
        self.adapter.currentIndexChanged.connect(self._update_adapter)
        self.group.buttonToggled.connect(lambda *_: self._update_adapter())
        self.bluetooth_settings = QPushButton("Open Windows Bluetooth settings")
        self.bluetooth_settings.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("ms-settings:bluetooth"))
        )
        self.direct = QCheckBox("Enable JoyCon2Link Direct output")
        self.direct.setChecked(hub.cfg.lichii_direct or hub.direct is not None)
        self.driver_setup = QPushButton("Set up dedicated adapter with Zadig")
        self.driver_setup.clicked.connect(self._driver_setup)
        self.check_lichii = QPushButton("Check existing Lichii")
        self.check_lichii.clicked.connect(self._check_lichii)
        self.download_direct = QPushButton("Install or update Lichii Direct…")
        self.download_direct.setObjectName("primary")
        self.download_direct.clicked.connect(self._download_direct)
        self.install_lichii = QPushButton("Install Lichii Direct from ZIP")
        self.install_lichii.clicked.connect(self._install_lichii)
        root.addWidget(self.title)
        root.addWidget(self.body, 1)
        root.addWidget(self.choices)
        root.addWidget(self.bluetooth_settings)
        root.addWidget(self.direct)
        for action in (self.driver_setup, self.download_direct, self.check_lichii, self.install_lichii):
            root.addWidget(action)
        row = QHBoxLayout()
        self.back = QPushButton("Back")
        self.next = QPushButton("Next")
        self.next.setObjectName("primary")
        skip = QPushButton("Skip for now")
        self.back.clicked.connect(self._back)
        self.next.clicked.connect(self._next)
        skip.clicked.connect(self._skip)
        row.addWidget(self.back)
        row.addStretch(1)
        row.addWidget(skip)
        row.addWidget(self.next)
        root.addLayout(row)
        self._show()

    def _update_adapter(self) -> None:
        dedicated = self._selected() == "bumble"
        self.adapter.setVisible(dedicated)
        self.speed.setVisible(dedicated)
        self.notice.setVisible(dedicated)
        if sys.platform == "linux":
            self.notice.setText("Requires libusb access and a free USB Bluetooth interface. 7.5 ms is unverified on Linux.")
            return
        self.notice.setText("WinUSB replaces Windows Bluetooth on this adapter. Use a spare."
                            if self.adapter.currentData() == TESTED_ID else
                            "Only UB500 (2357:0604) is confirmed at 7.5 ms. Use a spare adapter for WinUSB.")

    def _selected(self) -> str:
        button = self.group.checkedButton()
        if button is None:
            return self._choice
        return str(button.property("backend"))

    def _show(self) -> None:
        pages = self._pages()
        title, text, choices = pages[self._page]
        self.title.setText(title)
        self.steps.setText(("Welcome", "Connection", "Pairing", "Lichii")[self._page])
        self.body.setPlainText(text)
        self.choices.setVisible(choices)
        self.body.setMaximumHeight(78 if choices else 16777215)
        self._update_adapter()
        self.bluetooth_settings.setVisible(self._page == 2 and self._selected() in {"auto", "winrt", "hid"})
        self.direct.setVisible(self._page == 3)
        self.driver_setup.setVisible(self._page == 2 and self._selected() in {"auto", "bumble"})
        self.check_lichii.setVisible(self._page == 3)
        self.download_direct.setVisible(self._page == 3)
        self.install_lichii.setVisible(self._page == 3)
        if sys.platform == "linux":
            for widget in (self.install_lichii, self.check_lichii,
                           self.bluetooth_settings, self.driver_setup):
                widget.hide()
        self.back.setEnabled(self._page > 0)
        self.next.setText("Finish" if self._page == len(pages) - 1 else "Next")

    def _pages(self) -> list[tuple[str, str, bool]]:
        choice = self._selected()
        if sys.platform == "linux":
            return [
                ("Linux preview", "Start with system Bluetooth. No Windows drivers are required.", False),
                ("Connection", "Select a connection. Use BlueZ for built-in Bluetooth.", True),
                ("Pair controllers", "Turn Bluetooth on. Hold each Joy-Con's SYNC button until the lights move. "
                 "If a normal wake fails, use SYNC again. Dedicated adapter timing is experimental.", False),
                ("Choose output", "Enable Direct only with a patched Linux Lichii build. Otherwise use a Linux virtual "
                 "pad and DSU motion. Virtual gamepads require access to /dev/uinput. Restart after changing connection settings.", False),
            ]
        guide = _guide(choice)
        if choice == "bumble":
            guide = self.adapter.currentText() + "\n\n" + guide
        return [
            (
                "What you are setting up",
                "Connect your Joy-Cons, then choose how to send input and motion to Lichii.\n\n"
                + DISCLAIMER,
                False,
            ),
            ("Choose one Bluetooth connection",
             "Auto uses the best supported connection it can start. "
             "Select an option below to override it.", True),
            ("Pair your controllers", guide, False),
            (
                "Connect to Lichii",
                "For a Lichii build with JoyCon2Link Direct support, turn on Direct below and "
                "enable JoyCon2Link Direct in Lichii’s Controls → Advanced settings. Restart Lichii "
                "and select the Direct input device.\n\n"
                "For other builds, leave Direct off and use Emulator setup from the main window "
                "to configure the Xbox pad and DSU motion. If you use the Xbox pad, install ViGEmBus.\n\n"
                "Before opening a game, check that both controller cards respond to buttons and motion.",
                False,
            ),
        ]

    def _back(self) -> None:
        self._page = max(0, self._page - 1)
        self._show()

    def _driver_setup(self) -> None:
        if os.name != "nt":
            QMessageBox.information(self, "Dedicated adapter", "WinUSB setup requires Windows.")
            return
        target = str(self.adapter.currentData()) if self._selected() == "bumble" else "auto"
        hardware = "TP-Link UB500 (2357:0604) or RTL8761BU (0BDA:8771)" if target == "auto" else self.adapter.currentText()
        if QMessageBox.question(
            self, "Dedicated adapter",
            f"Use Zadig to select only the Bluetooth interface of {hardware}. "
            "Choose WinUSB. Devices using that adapter through Windows Bluetooth will disconnect.\n\n"
            "Select an official Zadig executable now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        selected, _ = QFileDialog.getOpenFileName(self, "Select official Zadig", str(Path.home() / "Downloads"),
                                                  "Windows executable (*.exe)")
        if not selected:
            QDesktopServices.openUrl(QUrl(ZADIG_URL))
            return
        try:
            result = subprocess.run(
                [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                 "-NoProfile", "-NonInteractive", "-Command",
                 "$s=Get-AuthenticodeSignature -LiteralPath $env:JC2L_ZADIG; "
                 "if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch "
                 "'(^|, )CN=Akeo Consulting(,|$)'){exit 1}"],
                env={**os.environ, "JC2L_ZADIG": selected},
                capture_output=True, timeout=20, check=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            del result
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(selected)):
                raise OSError("Windows did not launch Zadig.")
        except (OSError, subprocess.SubprocessError) as exc:
            QMessageBox.warning(self, "Zadig could not start", str(exc) + "\nUse the official Akeo download.")

    def _download_direct(self):
        if sys.platform == "linux":
            from .linux_direct import CompanionDialog
        else:
            from .companion import CompanionDialog
        dialog = CompanionDialog(self)
        dialog.exec()
        if dialog.completed:
            self.direct.setChecked(True)
        dialog.deleteLater()

    def _check_lichii(self) -> None:
        from joycon2link.setup.direct_install import supports_direct

        selected, _ = QFileDialog.getOpenFileName(self, "Select your Lichii executable", "",
                                                  "Windows executable (*.exe)")
        if not selected:
            return
        try:
            supported = supports_direct(Path(selected))
        except OSError as exc:
            QMessageBox.warning(self, "Could not check Lichii", str(exc))
            return
        if supported:
            self.direct.setChecked(True)
            QMessageBox.information(self, "Lichii Direct available",
                                    "Skip installation. Enable Direct in Lichii Controls → Advanced and restart Lichii.")
        else:
            QMessageBox.information(self, "Direct support not detected",
                                    "Install the companion Direct ZIP or keep using Manual / DSU.")

    def _install_lichii(self) -> None:
        from joycon2link.setup.direct_install import install_direct

        selected, _ = QFileDialog.getOpenFileName(self, "Select the trusted Lichii Direct ZIP", "",
                                                  "ZIP archive (*.zip)")
        if not selected:
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose a folder for the separate Lichii installation")
        if not parent:
            return
        try:
            executable = install_direct(Path(selected), Path(parent))
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            QMessageBox.warning(self, "Lichii installation failed", str(exc))
            return
        self.direct.setChecked(True)
        QMessageBox.information(
            self, "Lichii Direct installed",
            f"Open {executable}. Enable JoyCon2Link Direct in Controls → Advanced, then restart Lichii.",
        )

    def _next(self) -> None:
        pages = self._pages()
        if self._page < len(pages) - 1:
            self._choice = self._selected()
            self._page += 1
            self._show()
            return
        self._save(complete=True)
        self.accept()

    def _skip(self) -> None:
        self.hub.cfg.setup_complete = True
        save_config(self.hub.cfg.config_path or bundle_root() / "joycon2link.toml", self.hub.cfg)
        self.accept()

    def _save(self, *, complete: bool) -> None:
        cfg = self.hub.cfg
        cfg.backend = self._selected()
        if cfg.backend == "bumble":
            cfg.dongle_select = str(self.adapter.currentData())
            if self.speed.currentData() is not None:
                cfg.interval_ms = cfg.dual_interval_ms = self.speed.currentData()
        cfg.lichii_direct = self.direct.isChecked()
        cfg.setup_complete = complete
        if cfg.backend == "hid":
            cfg.hid_enable = True
        path = cfg.config_path
        if path is None:
            path = bundle_root() / "joycon2link.toml"
        save_config(path, cfg)
        if not self.first_run:
            self.hub.set_banner("Setup saved. Restart JoyCon2Link to apply the connection and Direct settings.")


def _guide(choice: str) -> str:
    ok, firmware = firmware_report(bundle_root() / "firmware")
    del ok
    if choice == "auto":
        return (
            "If Auto picks Windows Bluetooth, open Windows Bluetooth settings. Hold SYNC "
            "on one Joy-Con until its lights cycle, then add it. Repeat for the other.\n\n"
            "If Auto picks a dedicated adapter, use Pair in JoyCon2Link and hold SYNC on "
            "one controller at a time. The main window shows the active connection."
        )
    if choice == "winrt":
        return (
            "Open Windows Bluetooth settings. Hold SYNC on one Joy-Con until its LEDs cycle, "
            "select Add device, and choose the controller. Repeat for the other Joy-Con.\n\n"
            "Windows chooses the connection interval. A supported dedicated USB adapter "
            "can provide a faster link on Windows 10."
        )
    if choice == "hid":
        return (
            "Connect the grip with a USB data cable. Bluetooth scanning stays off. For other pads, "
            "start this program. DualShock 4, Pro controllers, and similar pads show up "
            "as their own Xbox pad.\n\n"
            "Optional: HidHide can hide the physical pad so a game does not see it twice. "
            + HIDHIDE_URL
            + "\n\n"
            + "ViGEmBus: "
            + VIGEM_URL
        )
    steps = "\n".join(f"{index}. {step}" for index, step in enumerate(ZADIG_STEPS, 1))
    revert = "\n".join(f"{index}. {step}" for index, step in enumerate(REVERT_STEPS, 1))
    return (
        KNOWN_GOOD_TEXT
        + "\n\nAfter WinUSB is installed, that dongle is not Windows Bluetooth anymore.\n\n"
        + steps
        + f"\n\nZadig: {ZADIG_URL}\n\nFirmware: {firmware}\n\n"
        + "Put the dongle back on Windows Bluetooth:\n"
        + revert
        + f"\n\nViGEmBus (once): {VIGEM_URL}\nOptional HidHide: {HIDHIDE_URL}"
    )


