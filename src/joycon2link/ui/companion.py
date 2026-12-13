"""Interactive setup for the optional community receiver."""
from pathlib import Path

from PySide6.QtCore import QSettings, QThread, Signal, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
)

from joycon2link.setup import companion as api


class Download(QThread):
    status = Signal(str)
    ready = Signal(str)

    def __init__(self, parent, shared, current):
        super().__init__(parent)
        self.shared = shared
        self.current = current

    def run(self):
        try:
            try:
                release = api.latest()
            except Exception:
                if self.current:
                    self.status.emit("Update check unavailable. Your installed version is unchanged.")
                    return
                self.status.emit("Using the verified 0.2.4 release.")
                release = api.BUNDLED
            if self.current and api.version_key(self.current) >= api.version_key(release.version):
                self.status.emit("No newer compatible version found.")
                return
            self.status.emit(f"Downloading Lichii Direct {release.version}…")
            exe = api.install(api.managed_root(), release, self.shared, self.status.emit)
            self.ready.emit(str(exe))
        except Exception as exc:
            self.status.emit(f"Could not install Direct. {exc}\nYou can also install from ZIP in Connection setup.")


class CompanionDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Install or update Lichii Direct")
        self.resize(600, 380)
        self.worker = None
        self.completed = False
        self.settings = QSettings("JoyCon2Link", "JoyCon2Link")
        box = QVBoxLayout(self)
        box.setSpacing(12)
        def note(message):
            label = QLabel(message)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            box.addWidget(label)
            return label
        note("Download the compatible Windows community build from GitHub. Your original Lichii stays in place. Close Lichii before using shared saves.")
        note("User folder for the new version")
        self.users = QComboBox()
        self.users.addItem("Separate Direct saves and settings (recommended)", "")
        box.addWidget(self.users)
        for user in api.detect_users(self.settings.value("lichii_config", ""),
                                     self.settings.value("direct_executable", "")):
            self.add_user(user)
        self.browse = QPushButton("Find another Lichii executable…")
        self.browse.clicked.connect(self.find_original)
        box.addWidget(self.browse)
        note("Shared folders let both builds change the same saves and settings. Back them up first. Never run both builds on shared data at once.")
        self.action = QPushButton()
        self.action.setObjectName("primary")
        self.action.clicked.connect(self.start)
        box.addWidget(self.action)
        self.message = note("")
        note("Installed versions • open a previous folder to roll back")
        row = QHBoxLayout()
        self.versions = QComboBox()
        row.addWidget(self.versions, 1)
        self.show_folder = QPushButton("Open folder")
        self.show_folder.clicked.connect(self.open_folder)
        row.addWidget(self.show_folder)
        self.remove = QPushButton("Remove Direct…")
        self.remove.clicked.connect(self.remove_selected)
        row.addWidget(self.remove)
        box.addLayout(row)
        self.done_button = QPushButton("Done")
        self.done_button.clicked.connect(self.accept)
        box.addWidget(self.done_button)
        self.refresh()

    def add_user(self, folder):
        if self.users.findData(str(folder)) < 0:
            self.users.addItem(f"Share {folder}", str(folder))
        self.users.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.users.setMinimumContentsLength(25)

    def find_original(self):
        path, _ = QFileDialog.getOpenFileName(self, "Locate Lichii", "", "Windows executable (*.exe)")
        if not path:
            return
        self.settings.setValue("direct_executable", path)
        try:
            direct = api.supports_direct(Path(path))
            users = api.detect_users(selected_exe=path)
            for folder in users:
                self.add_user(folder)
            self.message.setText(("Direct already supported. You may skip installation." if direct
                                  else "Direct support not detected.") +
                                 (" Choose a user folder above to share it." if users else " No existing user folder found."))
        except OSError as exc:
            self.message.setText(str(exc))

    def refresh(self):
        self.versions.clear()
        for path in api.installed(api.managed_root()):
            self.versions.addItem(path.name, str(path))
        self.show_folder.setEnabled(bool(self.versions.count()))
        self.remove.setEnabled(bool(self.versions.count()) and not (self.worker and self.worker.isRunning()))
        self.action.setText("Check and install compatible update" if self.versions.count()
                            else "Download and install Lichii Direct")
        if self.versions.count():
            folder = (Path(self.versions.currentData()) / "user").resolve()
            if folder != (api.managed_root() / "data").resolve():
                self.add_user(folder)
                self.users.setCurrentIndex(self.users.findData(str(folder)))
        if not self.completed:
            self.message.setText(f"Install location: {api.managed_root()}")

    def remove_selected(self):
        version = self.versions.currentText()
        if not version or (self.worker and self.worker.isRunning()):
            return
        answer = QMessageBox.question(
            self, "Remove Lichii Direct?",
            f"Close Lichii first. Move Direct {version} into a backup folder? "
            "Your original Lichii, settings and saves will stay in place. "
            "This keeps the program files on disk for recovery.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            backup = api.remove_managed(api.managed_root(), version)
        except (OSError, ValueError) as exc:
            self.message.setText(f"Removal failed. {exc}")
            return
        self.completed = False
        self.refresh()
        self.message.setText(f"Direct {version} removed. To undo, rename {backup} back to {version}. "
                             "For stock Lichii, turn off Direct in JC2L and restart.")

    def open_folder(self):
        path = self.versions.currentData()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def start(self):
        self.message.setText("Checking GitHub for compatible releases…")
        self.remove.setEnabled(False)
        self.worker = Download(self, self.users.currentData(), self.versions.itemText(0))
        self.worker.status.connect(self.message.setText)
        self.worker.ready.connect(self.success)
        self.worker.finished.connect(self.finished_download)
        for w in (self.action, self.done_button, self.users, self.browse):
            w.setEnabled(False)
        self.worker.start()

    def success(self, path):
        self.completed = True
        self.refresh()
        self.message.setText(f"Installed {path}\nOpen the folder and run lichii.exe. Enable Direct in JC2L and in Lichii under Controls → Advanced, then restart Lichii.")

    def finished_download(self):
        self.remove.setEnabled(bool(self.versions.count()))
        for w in (self.action, self.done_button, self.users, self.browse):
            w.setEnabled(True)

    def reject(self):
        if not self.worker or not self.worker.isRunning():
            super().reject()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            event.ignore()
        else:
            super().closeEvent(event)
