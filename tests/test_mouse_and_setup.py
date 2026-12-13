import sys
import os
import threading

from joycon2link.ble.dongles import UsbDev, UsbIface
from joycon2link.ble.winrt_radio import (
    address_to_uint64,
    company_payload,
    format_bluetooth_address,
    winrt_available,
)
from joycon2link.config import AppConfig, load_config, save_config
from joycon2link.hub import Hub
from joycon2link.input.mouse_mode import MouseSwitch, PointerAccumulator, combo_held, scale_delta
from joycon2link.output.win_mouse import emulator_mouse_protocol
from joycon2link.protocol.ids import Model
from joycon2link.protocol.mouse import MouseTracker, parse_mouse
from joycon2link.protocol.report import Button, parse_input_report
from joycon2link.setup.guide import (
    DISCLAIMER,
    KNOWN_GOOD_TEXT,
    ZADIG_STEPS,
    classify_dongle,
    firmware_report,
)
from joycon2link.config import bundle_root


class _Sink:
    def __init__(self) -> None:
        self.events = []

    def move(self, dx, dy, *, target="cursor"):
        self.events.append(("move", dx, dy, target))

    def button(self, name, down):
        self.events.append(("button", name, down))

    def wheel(self, steps):
        self.events.append(("wheel", steps))


def _report(buttons=0, mouse=(0, 0, 0x10, 0x04), counter=1):
    data = bytearray(64)
    data[0:4] = counter.to_bytes(4, "little")
    data[4:8] = int(buttons).to_bytes(4, "little")
    data[0x10:0x12] = int(mouse[0]).to_bytes(2, "little")
    data[0x12:0x14] = int(mouse[1]).to_bytes(2, "little")
    data[0x14:0x16] = int(mouse[2]).to_bytes(2, "little")
    data[0x16:0x18] = int(mouse[3]).to_bytes(2, "little")
    return bytes(data)


def test_common_report_mouse_becomes_a_wrapped_delta():
    raw = _report(mouse=(1000, 2000, 0x0010, 0x0008))
    sample = parse_mouse(raw)
    assert sample is not None
    assert sample.x == 1000 and sample.y == 2000
    assert sample.lifted is False
    lifted = parse_mouse(_report(mouse=(1, 2, 0, 0x00FF)))
    assert lifted is not None and lifted.lifted
    parsed = parse_input_report(raw)
    assert parsed.mouse is not None and parsed.mouse.x == 1000
    tracker = MouseTracker()
    assert tracker.push(sample).dx == 0
    nxt = parse_mouse(_report(mouse=(1012, 1990, 0x10, 0x08)))
    delta = tracker.push(nxt)
    assert delta.dx == 12
    assert delta.dy == -10
    wrapped = tracker.push(parse_mouse(_report(mouse=(10, 1990, 0x10, 0x08))))
    assert wrapped.dx < 0


def test_mouse_scale_combo_and_lift_pause():
    assert scale_delta(10, 0, 2, 1) == (20, 0)
    fast = scale_delta(10, 0, 1, 2)
    assert fast[0] > 10
    assert combo_held({"SL_R", "SR_R"}, "sl+sr")
    assert not combo_held({"SL_R"}, "sl+sr")
    switch = MouseSwitch(hold_s=0.4)
    assert switch.update(0.0, True) is False
    assert switch.update(0.5, True) is True
    assert switch.active
    assert switch.update(0.6, True) is False
    pointer = PointerAccumulator(sensitivity=1, acceleration=1)
    assert pointer.feed(1.2, -0.2) == (1, 0)
    assert emulator_mouse_protocol() is None
    assert winrt_available() is (sys.platform == "win32")
    assert format_bluetooth_address(0x000062FFAA998877) == "62:ff:aa:99:88:77"
    assert address_to_uint64("62:ff:aa:99:88:77") == 0x62FFAA998877
    assert company_payload(0x0553, b"abc") == b"abc"
    assert company_payload(0x1111, b"abc") is None


def test_enabled_mouse_moves_and_a_lift_does_not():
    hub = Hub(AppConfig(mouse_suppress_clicks=True))
    sink = _Sink()
    hub.mouse_sink = sink
    address = "aa:bb:cc:dd:ee:01"
    hub.attach(address, Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)
    hub.set_mouse_enabled(address, True)
    hub.on_report(address, _report(0, (100, 100, 0x10, 0x04), 1), host_time=0)
    hub.on_report(address, _report(int(Button.A), (110, 100, 0x113d, 0x0080), 2), host_time=1)
    assert ("move", 10, 0, "cursor") in sink.events
    assert ("button", "left", True) in sink.events
    _gen, pad, _samples = hub.take_output()
    assert not pad.a
    sink.events.clear()
    hub.on_report(address, _report(0, (120, 100, 0x11ff, 0x0c0f), 3), host_time=2)
    assert sink.events == []


def test_a_held_wheel_button_is_one_notch_not_one_per_report():
    """A held ZL used to emit a wheel step on every report at 133 Hz."""

    from joycon2link.input.mouse_mode import DEFAULT_CLICK_MAP, ClickState

    clicks = ClickState()
    mapping = DEFAULT_CLICK_MAP["left"]
    notches = []
    for _ in range(133):
        _changed, wheel = clicks.edges({"ZL"}, mapping)
        if wheel:
            notches.append(wheel)
    assert notches == [-1], notches
    _changed, wheel = clicks.edges(set(), mapping)
    assert wheel == 0
    _changed, wheel = clicks.edges({"ZL"}, mapping)
    assert wheel == -1, "a fresh press is a fresh notch"


def test_configured_mouse_shortcut_restores_game_buttons_and_releases_click(tmp_path):
    now = 0.0
    path = tmp_path / "joycon2link.toml"
    save_config(path, AppConfig(mouse_combo="l+minus", mouse_hold_s=0.8))
    cfg = load_config(path)
    hub = Hub(cfg)
    hub.clock = lambda: now
    sink = _Sink()
    hub.mouse_sink = sink
    address = "aa:bb:cc:dd:ee:02"
    hub.attach(
        address, Model.LEFT, interval_ms=7.5, latency=0, supervision_ms=2000,
        dle_tx_octets=251, mtu=247,
    )
    hub.drain_feedback(address)
    combo = Button.L | Button.MINUS
    hub.on_report(address, _report(combo))
    now = 0.5
    hub.on_report(address, _report(combo))
    assert not cfg.mouse_enabled.get(address)
    now = 0.9
    hub.on_report(address, _report(combo | Button.LEFT))
    assert load_config(path).mouse_enabled[address]
    assert ("rumble", "mouse_toggle") in hub.drain_feedback(address)
    assert ("button", "right", True) in sink.events
    assert not hub.take_output()[1].left

    hub.on_report(address, _report(Button.LEFT))
    now = 1.0
    hub.on_report(address, _report(combo | Button.LEFT))
    cfg.mouse_feedback = False
    now = 1.9
    hub.on_report(address, _report(combo | Button.LEFT | Button.UP))
    assert not load_config(path).mouse_enabled[address]
    assert ("rumble", "mouse_toggle") not in hub.drain_feedback(address)
    assert ("button", "right", False) in sink.events
    pad = hub.take_output()[1]
    assert pad.left and pad.up


def test_setup_copy_names_the_8761_and_rejects_automating_zadig():
    assert "Nintendo" in DISCLAIMER and "not affiliated" in DISCLAIMER
    assert "2357 0604" in " ".join(ZADIG_STEPS)
    assert "8821" in KNOWN_GOOD_TEXT
    assert "Replace Driver" not in "automate"
    hci = UsbIface(0, 0xE0, 0x01, 0x01)
    good = UsbDev(0, 0x2357, 0x0604, "TP-Link", "UB500", (hci,))
    bad = UsbDev(1, 0x2357, 0x013C, "TP-Link", "T2UB", (hci,))
    assert "known-good" in classify_dongle(good)
    assert "did not work" in classify_dongle(bad)
    ok, text = firmware_report(bundle_root() / "firmware")
    assert ok and "rtl8761bu" in text


def test_wizard_dialog_builds():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from joycon2link.ui.wizard import SetupWizard

    app = QApplication.instance() or QApplication([])
    hub = Hub(AppConfig())
    dialog = SetupWizard(hub)
    dialog.show()
    app.processEvents()
    assert "not affiliated" in dialog.body.toPlainText()
    dialog.next.click()
    app.processEvents()
    assert dialog.choices.isVisible()
    dialog.close()


def test_common_report_contact_uses_full_distance_word():
    for distance in (0x0082, 0x0091, 0x00ff, 0x02ac, 0x038a, 0x0494, 0x07b2):
        assert not parse_mouse(_report(mouse=(1, 2, 0x113d, distance))).lifted
    for distance in (0x0c0f, 0x0c10, 0x0c40, 0xffff):
        assert parse_mouse(_report(mouse=(1, 2, 0x11ff, distance))).lifted
