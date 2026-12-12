import threading
from unittest.mock import Mock

from joycon2link.ble.radio import connect_budget
from joycon2link.config import AppConfig, load_config, save_config
from joycon2link.hub import Hub
from joycon2link.output.lichii_direct import LichiiDirect
from joycon2link.protocol.ids import Model


def test_direct_leases_filter_source_and_expire(monkeypatch):
    sock = Mock()
    monkeypatch.setattr("joycon2link.output.lichii_direct.socket.socket", lambda *_: sock)
    clock = [1.0]
    monkeypatch.setattr("joycon2link.output.lichii_direct.time.monotonic", lambda: clock[0])
    origin = ("127.0.0.1", 26771)
    sock.recvfrom.side_effect = [
        (b"J2LQ\x01\x02", origin), (b"J2LQ\x01\x01", ("127.0.0.1", 32000)),
        (b"J2LQ\x01\x04", origin), BlockingIOError(), BlockingIOError()]
    direct = LichiiDirect()
    assert direct.requested(1) and not direct.requested(0)
    clock[0] += 0.3
    assert not direct.requested(1)


def test_automatic_mode_is_temporary_and_haptics_are_edge_triggered():
    hub = Hub(AppConfig(mouse_target="game", mouse_feedback=True))
    hub.direct = Mock()
    hub.mouse_sink = Mock()
    hub.attach("right", Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=None,
               dle_tx_octets=None, mtu=None)
    hub.drain_feedback("right")
    hub.direct.requested.return_value = True
    for t in (1, 2):
        hub._drive_mouse("right", None, t)
    assert hub._mouse_active(hub.controllers["right"])
    assert hub.drain_feedback("right") == [("rumble", "mouse_toggle")]
    assert not hub.cfg.mouse_enabled
    hub.direct.requested.return_value = False
    hub._drive_mouse("right", None, 3)
    assert not hub._mouse_active(hub.controllers["right"])
    assert hub.drain_feedback("right") == [("rumble", "mouse_toggle")]
    hub.direct.requested.return_value = True
    for policy in ("manual", "off"):
        hub.cfg.mouse_policy = policy
        hub._drive_mouse("right", None, 4)
        assert not hub._mouse_active(hub.controllers["right"])
    assert not hub.mouse_sink.mock_calls


def test_shortcut_round_trip(tmp_path):
    path = tmp_path / "settings.toml"
    cfg = AppConfig(mouse_policy="manual", direct_actions={"mouse": True}, grip_shortcut=False)
    save_config(path, cfg)
    hub = Hub(load_config(path))
    assert not hub.local_shortcuts_enabled("grip")
    hub.direct = Mock()
    assert hub.local_shortcuts_enabled("mouse")
    assert not hub.local_shortcuts_enabled("recal")
    assert not hub.local_shortcuts_enabled("layout")
    assert hub.cfg.mouse_policy == "manual"
    assert not hub.cfg.direct_virtual


def test_shared_adapter_turns_are_bounded():
    assert connect_budget(0, 2) < connect_budget(0, 1)
    assert connect_budget(1, 2) <= 3


def test_embedded_settings(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication
    from joycon2link.ui.gui import MainWindow
    app = QApplication.instance() or QApplication([])
    hub = Hub(AppConfig(config_path=tmp_path / "settings.toml"))
    hub.direct = Mock()
    window = MainWindow(hub, threading.Event())
    window._open_settings()
    page = window.settings_layout.itemAt(0).widget()
    assert not page.isWindow() and not page.pages.isTabEnabled(3)
    assert page.pages.count() == 5
    page.actions["mouse"][1].setChecked(True)
    monkeypatch.setattr("joycon2link.ui.gui.apply_start_with_windows", lambda *_: "")
    monkeypatch.setattr("joycon2link.ui.console_window.set_console_visible", lambda *_: "")
    page._save()
    assert window.tabs.currentIndex() == 0 and hub.local_shortcuts_enabled("mouse")
    window.shutdown()


def test_layout_feedback_only_targets_live_hands():
    from joycon2link.app import LayoutFeedback
    hub = Hub(AppConfig())
    hub.attach("right", Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=None,
               dle_tx_octets=None, mtu=None)
    hub.drain_feedback("right")
    listener = LayoutFeedback(hub)
    listener.datagram_received(b"J2LF\x01\x01", ("127.0.0.1", 1234))
    assert hub.drain_feedback("right") == [
        ("led", 15), ("rumble", "mouse_toggle"), ("led", 3)]
