"""Headless UI checks. No Bluetooth, clipboard, network or driver setup."""
import os
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QCheckBox, QSystemTrayIcon
from joycon2link.config import AppConfig, load_config
from joycon2link.hub import Hub
from joycon2link.ble.dongles import ADAPTERS, UsbDev, UsbIface
from joycon2link.ui.gui import MainWindow, STYLESHEET
from joycon2link.ui.support import ReportingPage, draft_url
from joycon2link.ui.wizard import SetupWizard


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    instance.setStyle("Fusion")
    instance.setStyleSheet(STYLESHEET)
    return instance


def test_pages_and_checkmarks(app, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(MainWindow, "apply_layout_hotkey", lambda self: None)
    win = MainWindow(Hub(AppConfig()), threading.Event())
    assert "Preview" not in win.windowTitle()
    assert [win.tabs.tabText(i) for i in range(4)] == ["Controllers", "Settings", "Reporting", "Help"]
    for i in (2, 3, 1, 0):
        win.tabs.setCurrentIndex(i)
        win.grab()
    box = QCheckBox("Test")
    box.resize(140, 32)
    for enabled in (False, True):
        box.setEnabled(enabled)
        box.setChecked(False)
        off = box.grab().toImage()
        box.setChecked(True)
        on = box.grab().toImage()
        def pixel(img,x,y):
            ratio = img.devicePixelRatio()
            return img.pixelColor(round(x*ratio), round(y*ratio)).lightness()
        assert pixel(off,1,16) > pixel(off,10,16) + 50
        assert pixel(on,10,11) > pixel(off,10,11) + 50
        assert min(pixel(on,x,17) for x in range(5,13)) < 60
    win.deleteLater()


def test_issue_drafts(app):
    page = ReportingPage(Hub(AppConfig()))
    assert page.draft() is None
    page.details.setPlainText("A & B + #1\nmotion?")
    page.summary.setText("Test")
    for i in range(3):
        page.kind.setCurrentIndex(i)
        if i:
            page.adapter.clear()
            assert page.draft() is None
            page.adapter.setText("Demo 1234:5678")
        title, body = page.draft()
        url = urlsplit(draft_url(title, body))
        assert url.netloc == "github.com"
        assert parse_qs(url.query) == {"title": [title], "body": [body]}
        assert page.kind.currentText() in title


def test_dedicated_choices(app, monkeypatch, tmp_path):
    devs = [UsbDev(i, int(k[:4],16), int(k[5:],16), interfaces=(UsbIface(0,224,1,1),))
            for i,k in enumerate(ADAPTERS)]
    monkeypatch.setattr("joycon2link.ble.radio.enumerate_usb", lambda: devs)
    cfg = AppConfig(backend="bumble", config_path=tmp_path/"test.toml")
    wizard = SetupWizard(Hub(cfg))
    wizard._next()
    assert wizard.adapter.count() == 5
    for key in ADAPTERS:
        wizard.adapter.setCurrentIndex(wizard.adapter.findData(key))
        assert wizard.adapter.currentData() == key
        assert ("Unconfirmed" in wizard.adapter.currentText()) == (key != "2357:0604")
        wizard.speed.setCurrentIndex(1)
        wizard._save(complete=True)
        saved = load_config(cfg.config_path)
        assert saved.dongle_select == key
        assert saved.interval_ms == saved.dual_interval_ms == 7.5
    wizard.deleteLater()



def test_candidate_is_explicit_and_auto_stays_unchanged(app, monkeypatch):
    from joycon2link.ble.dongles import choose_dongle, DongleSelectionError
    asus = UsbDev(0, 0x0b05, 0x190e, interfaces=(UsbIface(0,224,1,1),))
    monkeypatch.setattr("joycon2link.ble.radio.enumerate_usb", lambda: [asus])
    cfg = AppConfig(backend="auto", dongle_select="auto")
    wizard = SetupWizard(Hub(cfg))
    assert wizard._selected() == "auto"
    assert wizard.adapter.currentData() == "0b05:190e"
    assert not wizard.adapter.model().item(0).isEnabled()
    with pytest.raises(DongleSelectionError):
        choose_dongle([asus])
    assert choose_dongle([asus], "0b05:190e").device == asus
    wizard.deleteLater()


def test_report_review_is_manual(app, monkeypatch):
    from joycon2link.ui.support import QDesktopServices
    requests = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: requests.append(url) or True)
    page = ReportingPage(Hub(AppConfig()))
    page.summary.setText("Wake")
    page.details.setPlainText("Motion & buttons #2 + delay")
    assert not requests
    page.open_draft()
    assert len(requests) == 1
    assert parse_qs(urlsplit(bytes(requests[0].toEncoded()).decode()).query)["body"] == [page.draft()[1]]
    page.details.setPlainText("x"*2000)
    page.open_draft()
    assert len(requests) == 1 and not page.blank_issue.isHidden()
    page.blank_issue.click()
    assert len(requests) == 2 and not requests[1].hasQuery()
