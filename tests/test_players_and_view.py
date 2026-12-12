import os
import threading

from joycon2link.ble.address import canonical_key
from joycon2link.config import AppConfig, load_config, save_config
from joycon2link.hub import Hub
from joycon2link.input.hid_parse import parse_hid
from joycon2link.input.hid_watch import HidDevice, HidWatcher
from joycon2link.input.hidhide import hidhide_plan
from joycon2link.output.pad import PadState
from joycon2link.output.players import assign_seats, dual_motion_slots, next_layout
from joycon2link.output.vigem import VirtualPads
from joycon2link.protocol.ids import Model
from joycon2link.protocol.report import Button
from joycon2link.ui.hotkey import parse_hotkey
from joycon2link.ui.view_model import (
    DS4,
    DUALSENSE,
    GENERIC,
    JOYCON1_L,
    JOYCON2_L,
    JOYCON2_R,
    PRO,
    IDENTITY,
    drawing_kind,
    rotate_vec,
    step_attitude,
    view_state,
)


def _attach(hub, address, model):
    hub.attach(address, model, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)


def _report(buttons=0, accel=(0, 0, 4096)):
    data = bytearray(64)
    data[0:4] = (1).to_bytes(4, "little")
    data[4:8] = int(buttons).to_bytes(4, "little")
    for index, value in enumerate(accel):
        data[0x30 + 2 * index : 0x32 + 2 * index] = int(value).to_bytes(2, "little", signed=True)
    return bytes(data)


def test_seats_keep_player_numbers_when_one_side_is_missing():
    assert assign_seats("dual", left="L", right="R") == assign_seats("dual", left="L", right="R", dual_motion="right")
    assert assign_seats("dual", left="L", right="R")[0].slot == 0
    assert assign_seats("dual", left="L", right="R", dual_motion="left")[0].address == "L"
    left_first = assign_seats("l_p1", left="L", right="R")
    assert [(seat.player, seat.slot, seat.side) for seat in left_first] == [(1, 0, "left"), (2, 1, "right")]
    # A missing P1 is not filled by the other Joy-Con. L stays player 2.
    right_first = assign_seats("r_p1", left="L", right=None)
    assert [(seat.player, seat.slot) for seat in right_first] == [(2, 1)]
    right_first = assign_seats("r_p1", left="L", right="R")
    assert [(seat.player, seat.slot, seat.address) for seat in right_first] == [(1, 0, "R"), (2, 1, "L")]
    assert next_layout("dual") == "l_p1"
    assert next_layout("r_p1") == "dual"


def test_layout_orders_pads_and_slots_and_recreates_them(tmp_path):
    cfg = AppConfig()
    cfg.config_path = tmp_path / "joycon2link.toml"
    hub = Hub(cfg)
    right = "aa:bb:cc:dd:ee:01"
    left = "aa:bb:cc:dd:ee:02"
    _attach(hub, right, Model.RIGHT)
    _attach(hub, left, Model.LEFT)
    hub.set_player_layout("l_p1")
    assert load_config(cfg.config_path).player_layout == "l_p1"
    hub.on_report(left, _report(accel=(0, 0, 4096)), host_time=0.01)
    hub.on_report(right, _report(accel=(-4096, 0, 0)), host_time=0.02)
    combined, devices = hub.gamepad_targets()
    assert combined is None
    assert list(devices) == [canonical_key(left), canonical_key(right)]
    _gen, _pad, samples = hub.take_output()
    assert set(samples) == {0, 1}
    assert abs(samples[0].accel[1] + 1.0) < 0.05
    assert abs(samples[1].accel[2] - 1.0) < 0.05
    assert hub.take_layout_message() == "L = P1, R = P2"

    hub.set_player_layout("r_p1")
    hub.on_report(left, _report(accel=(0, 0, 4096)), host_time=0.03)
    hub.on_report(right, _report(accel=(-4096, 0, 0)), host_time=0.04)
    combined, devices = hub.gamepad_targets()
    assert combined is None
    assert list(devices) == [canonical_key(right), canonical_key(left)]
    _gen, _pad, samples = hub.take_output()
    assert abs(samples[0].accel[2] - 1.0) < 0.05
    assert abs(samples[1].accel[1] + 1.0) < 0.05
    assert hub.take_pad_reset() is True

    created: list[str] = []

    class Fake:
        def __init__(self, label: str) -> None:
            self.label = label
            self.removed = False
            created.append(label)

        def unplug(self) -> None:
            self.removed = True

        def press_button(self, _code) -> None:
            return None

        def release_button(self, _code) -> None:
            return None

        def left_joystick_float(self, _x, _y) -> None:
            return None

        def right_joystick_float(self, _x, _y) -> None:
            return None

        def left_trigger_float(self, _v) -> None:
            return None

        def right_trigger_float(self, _v) -> None:
            return None

        def update(self) -> None:
            return None

    pads = VirtualPads("xbox360", factory=lambda label: [("xbox360", Fake(label))])
    pads.sync(PadState(), {"p2": PadState()})
    pads.reset()
    assert pads._devices == {}
    pads.sync(None, {"p1": PadState(a=True), "p2": PadState()})
    assert created[-2:] == ["p1", "p2"]


def test_dual_motion_slots_default_right_then_left_and_can_swap():
    assert dual_motion_slots(0, 1, "right") == {"right": 0, "left": 1}
    assert dual_motion_slots(0, 1, "left") == {"left": 0, "right": 1}


def test_pro_connect_and_disconnect_keeps_left_joycon_motion():
    hub = Hub(AppConfig())
    right = "aa:bb:cc:dd:ee:01"
    left = "aa:bb:cc:dd:ee:02"
    _attach(hub, right, Model.RIGHT)
    _attach(hub, left, Model.LEFT)
    hub.on_report(right, _report(accel=(0, 0, 4096)), host_time=0.0)
    hub.on_report(left, _report(accel=(0, -4096, 0)), host_time=0.01)
    _gen, _pad, samples = hub.take_output()
    assert set(samples) == {0, 1}
    from joycon2link.protocol.motion import MotionSample

    left_motion = samples[1].accel
    hub.on_hid_sample(
        "0e6f:0186:pro",
        model=Model.PRO,
        kind="generic",
        buttons=0,
        left=(0.0, 0.0),
        right=(0.0, 0.0),
        motion=MotionSample((0.0, -1.0, 0.0), 0.0, 0.0, 0.0),
        battery_mv=None,
        vendor=0x0E6F,
        product=0x0186,
        product_name="Lic Pro Controller",
        motion_available=True,
    )
    _gen, _pad, with_pro = hub.take_output()
    assert {0, 1, 2} <= set(with_pro)
    assert abs(with_pro[1].accel[2] - left_motion[2]) < 0.05
    assert len({sample.slot for sample in with_pro.values()}) == len(with_pro)
    hub.detach("0e6f:0186:pro", "gone")
    hub.on_report(left, _report(accel=(0, -4096, 0)), host_time=0.2)
    _gen, _pad, after = hub.take_output()
    assert set(after) == {0, 1}
    assert abs(after[1].accel[2] + 1.0) < 0.05


def test_dual_motion_source_is_configurable():
    hub = Hub(AppConfig())
    hub.cfg.dual_motion = "left"
    right = "aa:bb:cc:dd:ee:01"
    left = "aa:bb:cc:dd:ee:02"
    _attach(hub, right, Model.RIGHT)
    _attach(hub, left, Model.LEFT)
    hub.on_report(right, _report(accel=(0, 0, 4096)), host_time=0.0)
    hub.on_report(left, _report(int(Button.LEFT), accel=(0, -4096, 0)), host_time=0.01)
    _gen, pad, samples = hub.take_output()
    assert pad.left
    assert set(samples) == {0, 1}
    assert abs(samples[0].accel[2] + 1.0) < 0.05
    assert abs(samples[1].accel[1] + 1.0) < 0.05


def test_motion_slots_survive_each_hand_reconnecting_in_joined_and_split_modes():
    right = "aa:bb:cc:dd:ee:01"
    left = "aa:bb:cc:dd:ee:02"
    reports = {
        left: _report(int(Button.ZL), accel=(0, -4096, 0)),
        right: _report(int(Button.ZR), accel=(0, 0, 4096)),
    }
    for layout, left_slot in (("dual", 0), ("l_p1", 0), ("r_p1", 1)):
        hub = Hub(AppConfig())
        hub.cfg.dual_motion = "left"
        hub.set_player_layout(layout)
        _attach(hub, right, Model.RIGHT)
        hub.on_report(right, reports[right])
        assert set(hub.take_output()[2]) == {1 - left_slot}
        _attach(hub, left, Model.LEFT)
        hub.on_report(left, reports[left])
        _, _, before = hub.take_output()
        assert before[left_slot].accel != before[1 - left_slot].accel
        combined, devices = hub.gamepad_targets()
        assert (combined is not None, len(devices)) == (
            (True, 0) if layout == "dual" else (False, 2)
        )

        for address, model, slot in (
            (left, Model.LEFT, left_slot),
            (right, Model.RIGHT, 1 - left_slot),
        ):
            hub.detach(address, "link lost")
            hub.on_report(address, reports[address])  # Late notification.
            after = hub.take_output()[2]
            assert set(after) == {1 - slot}
            assert after[1 - slot].mac == before[1 - slot].mac
            assert after[1 - slot].accel == before[1 - slot].accel
            _attach(hub, address, model)
            assert hub.controllers[address].last_motion is None
            hub.on_report(address, reports[address])
            after = hub.take_output()[2]
            assert after[slot].mac == before[slot].mac
            assert after[slot].accel == before[slot].accel


def test_modes_are_ignored_for_a_pro_pad():
    cfg = AppConfig()
    cfg.modes["054c:09cc:pad"] = "sideways"
    hub = Hub(cfg)
    hub.on_hid_sample(
        "054c:09cc:pad",
        model=Model.PRO,
        kind="ds4",
        buttons=int(Button.A),
        left=(0.2, 0.0),
        right=(0.0, 0.0),
        motion=None,
        battery_mv=None,
        path="hid-path",
        vendor=0x054C,
        product=0x09CC,
    )
    info = hub.snapshot().controllers[0]
    assert info["mode"] == "dual"
    assert info["source"] == "hid"
    hub.set_mode("054c:09cc:pad", "sideways")
    assert "054c:09cc:pad" not in {key.split("/")[0] for key in hub.cfg.modes if hub.cfg.modes[key] == "sideways" and "054c" in key} or hub.snapshot().controllers[0]["mode"] == "dual"
    assert hub.snapshot().controllers[0]["mode"] == "dual"


def test_drawing_and_input_mapping():
    assert drawing_kind({"model": "left", "source": "ble"}) == JOYCON2_L
    assert drawing_kind({"model": "right", "source": "hid", "kind": "joycon", "product": 0x2007}) == "joycon1-r"
    assert drawing_kind({"model": "left", "source": "hid", "product": 0x2006}) == JOYCON1_L
    assert drawing_kind({"model": "right", "source": "ble"}) == JOYCON2_R
    assert drawing_kind({"kind": "ds4", "model": "pro", "product": 0x05C4}) == DS4
    assert drawing_kind({"kind": "ds4", "model": "pro", "product": 0x0CE6}) == DUALSENSE
    assert drawing_kind({"kind": "generic", "model": "pro", "vendor": 0x0E6F, "product": 0x0186}) == PRO
    assert drawing_kind({"model": "gamecube"}) == GENERIC
    assert drawing_kind({}) == GENERIC

    state = view_state(
        {
            "buttons_down": ("A", "ZL"),
            "left_stick": (0.0, 0.0),
            "right_stick": (0.5, -0.2),
            "triggers": (0.25, 0.0),
            "touches": ((0.5, 0.25),),
            "deadzone": 0.15,
        }
    )
    assert "A" in state.pressed
    assert state.trigger_l == 1.0
    assert state.trigger_r == 0.0
    assert state.left.in_deadzone
    assert not state.right.in_deadzone
    assert state.right.x == 0.5
    assert state.touches == ((0.5, 0.25),)
    analog = view_state({"triggers": (0.4, 0.8), "deadzone": 0.1})
    assert analog.trigger_l == 0.4 and analog.trigger_r == 0.8

    quat = IDENTITY
    for _ in range(20):
        quat = step_attitude(quat, (0.0, 0.0, 90.0), None, 0.05)
    turned = rotate_vec(quat, (0.0, -1.0, 0.0))
    assert abs(turned[1]) < 0.25
    assert abs(abs(turned[0]) - 1.0) < 0.25
    flat = IDENTITY
    for _ in range(5):
        flat = step_attitude(flat, (0.0, 0.0, 0.0), (0.0, -1.0, 0.0), 0.02)
    assert abs(flat[0] - 1.0) < 0.05


def test_every_control_sits_inside_its_silhouette():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication

    from joycon2link.ui.pad_art import _DESIGN, control_anchors, outline_for

    QApplication.instance() or QApplication([])
    for kind, (width, height) in _DESIGN.items():
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillPath(outline_for(kind), QColor("white"))
        painter.end()
        for name, (x, y) in control_anchors(kind).items():
            color = image.pixelColor(int(round(x)), int(round(y)))
            assert color.alpha() > 40, f"{kind} {name} at {x:.0f},{y:.0f} is outside the outline"


def test_descriptor_parser_and_pdp_is_not_a_switch_report():
    descriptor = bytes(
        [
            0x05, 0x01, 0x09, 0x04, 0xA1, 0x01, 0x85, 0x01,
            0x09, 0x30, 0x09, 0x31, 0x15, 0x00, 0x26, 0xFF, 0x00,
            0x75, 0x08, 0x95, 0x02, 0x81, 0x02,
            0x05, 0x09, 0x19, 0x01, 0x29, 0x01, 0x15, 0x00, 0x25, 0x01,
            0x75, 0x01, 0x95, 0x01, 0x81, 0x02,
            0x75, 0x07, 0x95, 0x01, 0x81, 0x03,
            0xC0,
        ]
    )
    sample = parse_hid(bytes([0x01, 0xFF, 0x00, 0x01]), 0x0E6F, 0x0186, descriptor=descriptor)
    assert sample is not None and sample.kind == "generic"
    assert sample.left_stick[0] > 0.9
    assert sample.left_stick[1] > 0.9
    assert Button.A in Button(sample.buttons)
    heuristic = parse_hid(bytes([0x01, 200, 100, 128, 128, 0x11, 0]), 0x0E6F, 0x0186)
    assert heuristic is not None and heuristic.kind == "generic"
    assert heuristic.left_stick[0] > 0.4
    assert Button.A in Button(heuristic.buttons)
    shaped = bytes([0x30, 0, 0, 0x08, 0, 0, 0x80, 0x08, 0x00, 0x80, 0x08, 0x00])
    nintendo = parse_hid(shaped, 0x057E, 0x2009)
    pdp = parse_hid(shaped, 0x0E6F, 0x0186)
    assert nintendo is not None and Button.A in Button(nintendo.buttons)
    assert pdp is None or pdp.kind == "generic"
    assert pdp is None or pdp.left_stick != nintendo.left_stick or Button.A not in Button(pdp.buttons)


def test_hidhide_plan_capture_and_blocking_read(tmp_path):
    plan = hidhide_plan(r"C:\JoyCon2Link\JoyCon2Link.exe", r"\\?\hid#vid_0e6f", hide=True)
    assert plan[0] == ["--app-reg", r"C:\JoyCon2Link\JoyCon2Link.exe"]
    assert plan[1][0] == "--dev-hide"
    assert plan[2] == ["--cloak-on"]
    assert hidhide_plan("joy", "path", hide=False) == [["--dev-unhide", "path"]]
    assert parse_hotkey("") is None
    assert parse_hotkey("ctrl+alt+j") == (0x0001 | 0x0002, ord("J"))
    assert parse_hotkey("off") is None

    hub = Hub(AppConfig())
    hub.cfg.config_path = tmp_path / "joycon2link.toml"
    path = hub.start_hid_capture("0e6f:0186:aa", 30)
    hub.record_hid_bytes("0e6f:0186:aa", bytes.fromhex("0130ff"))
    text = open(path, encoding="utf-8").read()
    assert "id=0x01" in text and "0130ff" in text

    class Handle:
        def read(self, size, timeout=None):
            self.args = (size, timeout)
            return [0x01, 0x10]

        def set_nonblocking(self, _enabled):
            raise AssertionError("blocking read should not flip the handle")

    watcher = HidWatcher(hub.cfg, hub)
    assert watcher.read_report(Handle()) == bytes([0x01, 0x10])
    pdp = HidDevice("pdp-path", 0x0E6F, 0x0186, "mac", "Lic Pro Controller")
    watcher.poll_once([pdp], lambda _path: bytes([0x01, 180, 90, 128, 128, 0]))
    assert watcher.writes == []
    assert hub.controllers[pdp.ident].source == "hid"


def test_viewer_hides_mode_on_other_pads_and_pauses_offscreen():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from joycon2link.ui.gui import MainWindow

    app = QApplication.instance() or QApplication([])
    hub = Hub(AppConfig())
    _attach(hub, "aa:bb:cc:dd:ee:02", Model.LEFT)
    _attach(hub, "aa:bb:cc:dd:ee:01", Model.RIGHT)
    stop = threading.Event()
    window = MainWindow(hub, stop)
    window.resize(1100, 700)
    window.show()
    app.processEvents()
    window._sync_cards(hub.snapshot().controllers)
    app.processEvents()
    assert window.pair_card is not None
    assert window.pair_card.layout_buttons["l_p1"].text().startswith("L = P1")
    window.pair_card.layout_buttons["r_p1"].click()
    app.processEvents()
    assert hub.cfg.player_layout == "r_p1"
    assert window._frame_timer.isActive()
    window.hide()
    app.processEvents()
    assert not window._frame_timer.isActive()

    hub.on_hid_sample(
        "0e6f:0186:pad",
        model=Model.PRO,
        kind="generic",
        buttons=0,
        left=(0.0, 0.0),
        right=(0.0, 0.0),
        motion=None,
        battery_mv=None,
        path="pdp-path",
        vendor=0x0E6F,
        product=0x0186,
    )
    window.show()
    app.processEvents()
    window._sync_cards(hub.snapshot().controllers)
    app.processEvents()
    card = window._cards["0e6f:0186:pad"]
    assert card.mode_wrap.isHidden()
    assert card.hid_wrap.isVisible()
    window.shutdown()
