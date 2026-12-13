import sys
from joycon2link.app import run


def check():
    import bleak, hid, evdev, dbus_fast, usb1
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from PySide6.QtWidgets import QApplication
    from joycon2link.hub import Hub
    from joycon2link.config import AppConfig, firmware_dir
    from joycon2link.ui.gui import MainWindow, STYLESHEET
    from joycon2link.ui.wizard import SetupWizard
    from joycon2link.ble.bluez import identify
    from joycon2link.output.linux_pad import events
    from joycon2link.output.pad import PadState
    import threading
    app = QApplication([])
    app.setStyleSheet(STYLESHEET)
    hub = Hub(AppConfig())
    win = MainWindow(hub, threading.Event())
    assert not win.grab().isNull()
    assert not win.windowIcon().pixmap(32,32).isNull()
    from joycon2link.ui.linux_direct import CompanionDialog
    assert not CompanionDialog(win).grab().isNull()
    wizard = SetupWizard(hub)
    wizard._page = 3
    wizard._show()
    assert not wizard.download_direct.isHidden()
    assert wizard.install_lichii.isHidden()
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, lambda: app.activeModalWidget().reject())
    wizard._download_direct()
    assert firmware_dir()
    assert (3, 16, -1) in list(events(PadState(left=True)))
    print("Linux UI, BLE imports, pad events and firmware OK")


if __name__ == "__main__":
    if sys.argv[1:] == ["--linux-check"]:
        check()
    else:
        raise SystemExit(run())
