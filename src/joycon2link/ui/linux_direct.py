from pathlib import Path
import sys

PINNED = ""
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton, QMessageBox, QFileDialog
from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from joycon2link.setup.linux_direct import managed_root, install, remove, NAME


class CompanionDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Manage Lichii Direct for Linux")
        self.resize(480, 320)
        self.root = managed_root()
        self.completed = False
        self.bundled = Path(sys.executable).parent / "Direct" / NAME
        box = QVBoxLayout(self)
        note = QLabel("Download the Direct artifact from GitHub and extract it. Choose the AppImage inside upstream, next to SHA256SUMS. Only use files from the official JC2L repository. The checksum checks for corruption, not publisher identity.")
        if self.bundled.is_file() and PINNED:
            note.setText("Install the included Linux Direct AppImage separately. Your original emulator stays in place. Requires glibc 2.39 or newer.")
        note.setWordWrap(True)
        box.addWidget(note)
        def button(label, action):
            b = QPushButton(label)
            b.clicked.connect(action)
            box.addWidget(b)
            return b
        button("Get Linux Direct on GitHub", lambda: QDesktopServices.openUrl(QUrl(
            "https://github.com/zcozns-maker/JoyCon2Link/actions/runs/49172335797")))
        self.add = button("Install from AppImage", self.choose)
        if self.bundled.is_file() and PINNED:
            self.add.setText("Install included Lichii Direct")
        self.folder = button("Open install folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.root))))
        self.retire = button("Remove Direct", self.drop)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.status)
        button("Done", self.accept)
        self.refresh()

    def refresh(self):
        installed = (self.root / NAME).is_file()
        self.folder.setEnabled(self.root.is_dir())
        self.retire.setEnabled(installed)
        self.add.setEnabled(not installed)

    def choose(self):
        if self.bundled.is_file() and PINNED:
            path = self.bundled
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Select the extracted Direct AppImage", "", NAME)
        if path:
            try:
                install(self.root, Path(path), expected=PINNED)
                self.completed = True
                self.status.setText("Installed. Open the folder and run the AppImage. Enable Direct in both apps.")
            except (OSError, ValueError) as exc:
                self.status.setText(str(exc))
            self.refresh()

    def drop(self):
        if QMessageBox.question(self, "Remove Direct?", "Close Lichii first. Move the managed AppImage to a backup? Saves and settings stay in place.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            backup = remove(self.root)
            self.completed = False
            self.status.setText(f"Backup saved as {backup.name}. To undo, rename it to {NAME}. Turn off Direct for stock Lichii.")
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
        self.refresh()
