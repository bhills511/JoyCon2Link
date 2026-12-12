import os
import threading

from joycon2link.config import AppConfig, load_config, save_config
from joycon2link.hub import Hub
from joycon2link.ui.autostart import startup_command
from joycon2link.ui.summary import battery_text, connection_summary


def test_settings_roundtrip(tmp_path):
    cfg = AppConfig()
    cfg.modes["aa:bb:cc:dd:ee:01"] = "sideways"
    cfg.recal_hold_s = 1.5
    cfg.recal_buttons = "both"
    cfg.recal_passthrough = True
    cfg.close_to_tray = False
    cfg.minimize_to_tray = False
    cfg.start_minimized = True
    cfg.start_with_windows = True
    cfg.stick_deadzone = 0.12
    cfg.dsu_port = 26761
    path = tmp_path / "joycon2link.toml"
    save_config(path, cfg)
    loaded = load_config(path)
    assert loaded.modes["aa:bb:cc:dd:ee:01"] == "sideways"
    assert loaded.recal_hold_s == 1.5
    assert loaded.recal_buttons == "both"
    assert loaded.recal_passthrough is True
    assert loaded.close_to_tray is False
    assert loaded.start_minimized is True
    assert loaded.start_with_windows is True
    assert loaded.stick_deadzone == 0.12
    assert loaded.dsu_port == 26761
    assert loaded.accel_map == ("-x", "-z", "+y")
    assert loaded.gyro_map == ("+x", "-z", "+y")
    assert loaded.stick_offset == 0x0A
    assert loaded.dongle_select == "auto"
    assert loaded.config_path == path


def test_shipped_toml_loads_tray_defaults():
    loaded = load_config()
    assert loaded.close_to_tray is False
    assert loaded.minimize_to_tray is True
    assert loaded.recal_hold_s == 2.0
    assert loaded.recal_buttons == "either"
    assert loaded.gyro_map == ("+x", "-z", "+y")


def test_connection_summary_and_battery():
    text = connection_summary(
        "2357:0604  UB500",
        (
            {
                "model": "right",
                "connected": True,
                "interval_ms": 7.5,
                "hz": 133.0,
            },
            {"model": "left", "connected": False, "detail": "reconnecting"},
        ),
    )
    assert "2357:0604" in text
    assert "R up 7.5 ms 133 Hz" in text
    assert "L reconnecting" in text
    assert connection_summary("dongle", ()) .endswith("no controllers")
    assert "charging" in battery_text(3700, 0x34)
    assert battery_text(None, None) == "—"


def test_startup_command_shapes():
    assert startup_command(r"C:\JoyCon2Link\JoyCon2Link.exe", frozen=True) == (
        r'"C:\JoyCon2Link\JoyCon2Link.exe" --minimized'
    )
    assert startup_command(r"C:\Python\python.exe", frozen=False).endswith(
        '-m joycon2link --minimized'
    )


def test_pair_and_mode_update_the_hub(tmp_path):
    cfg = AppConfig()
    cfg.config_path = tmp_path / "joycon2link.toml"
    hub = Hub(cfg)
    hub.request_pair()
    assert "SYNC" in hub.snapshot().notice
    hub.set_mode("AA:BB:CC:DD:EE:01", "sideways")
    assert cfg.modes["aa:bb:cc:dd:ee:01"] == "sideways"
    assert (tmp_path / "joycon2link.toml").is_file()
    assert load_config(cfg.config_path).modes["aa:bb:cc:dd:ee:01"] == "sideways"


def test_window_builds_tray_menu():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from joycon2link.ui.gui import MainWindow

    app = QApplication.instance() or QApplication([])
    hub = Hub(AppConfig())
    stop = threading.Event()
    window = MainWindow(hub, stop)
    window._fill_tray_menu()
    labels = [action.text() for action in window.tray.contextMenu().actions()]
    assert "Show" in labels or "Hide" in labels
    assert "Recalibrate" in labels
    assert "Quit" in labels
    assert any("no controllers" in label for label in labels)
    window.pair_button.click()
    assert "SYNC" in hub.snapshot().notice
    window.shutdown()
    assert stop.is_set()


def test_dual_joycons_share_one_card():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from joycon2link.protocol.ids import Model
    from joycon2link.ui.gui import MainWindow

    app = QApplication.instance() or QApplication([])
    hub = Hub(AppConfig())
    hub.attach("aa:bb:cc:dd:ee:01", Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)
    hub.attach("aa:bb:cc:dd:ee:02", Model.LEFT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)
    stop = threading.Event()
    window = MainWindow(hub, stop)
    window.resize(1100, 700)
    window.show()
    app.processEvents()
    window._sync_cards(hub.snapshot().controllers)
    app.processEvents()
    assert window.pair_card is not None
    assert window.pair_card.objectName() == "pairCard"
    assert "aa:bb:cc:dd:ee:01" not in window._cards
    assert "aa:bb:cc:dd:ee:02" not in window._cards
    window.shutdown()


def test_winrt_radio_initialises_an_apartment():
    """A watcher on a worker thread receives nothing without this call."""

    import pathlib

    source = pathlib.Path("src/joycon2link/ble/winrt_radio.py").read_text(encoding="utf-8")
    assert "init_apartment" in source


def test_button_labels_read_like_the_controller():
    from joycon2link.ui.button_labels import describe_buttons

    assert describe_buttons(["zl", "r", "plus", "up"]) == "R, ZL, +, Up"
    assert describe_buttons([]) == "—"
    assert describe_buttons(["stick_l"]) == "Left stick click"
