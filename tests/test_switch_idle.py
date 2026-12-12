from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.input.switch_proto import (
    StickCal,
    StickGate,
    apply_stick_cal,
    cals_from_spi,
    decode_stick_cal,
    radial_deadzone,
)
from joycon2link.protocol.ids import Model


def _attach(hub, address, model):
    hub.attach(address, model, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)


PDP_30 = [
    bytes.fromhex("309380000000d3577e4f2883000000000000000000000000"),
    bytes.fromhex("309680000000d4377e4f4883000000000000000000000000"),
    bytes.fromhex("309980000000d3377e4e3883000000000000000000000000"),
]


def test_pdp_30_reports_are_centered_and_idle_is_neutral():
    from joycon2link.input.switch_proto import StickGate, unpack12

    assert unpack12(PDP_30[0], 6) == (0x7D3, 0x7E5)
    assert unpack12(PDP_30[0], 9) == (0x84F, 0x832)
    gate = StickGate(deadzone=0.08)
    outputs = []
    for report in PDP_30:
        left, right = gate.full_sticks(report)
        left, right, _note = gate.filter_pair(left, right, buttons_down=False)
        outputs.append((left, right))
    for left, right in outputs:
        assert abs(left[0]) < 0.02 and abs(left[1]) < 0.02
        assert abs(right[0]) < 0.02 and abs(right[1]) < 0.02
    assert gate.learned_left == (0x7D3, 0x7E5)
    assert gate.spi_trusted is False


def test_ffff_spi_is_rejected_and_does_not_move_the_center():
    from joycon2link.input.switch_proto import FACTORY_LEFT, StickGate

    gate = StickGate()
    reply = bytearray(44)
    reply[0] = 0x21
    reply[13] = 0x90
    reply[14] = 0x10
    reply[15:19] = FACTORY_LEFT.to_bytes(4, "little")
    reply[19] = 18
    reply[20:38] = b"\xff" * 18
    message = gate.absorb_reply(bytes(reply))
    assert message is not None and "rejected" in message
    assert gate.spi_trusted is False
    assert gate.left_cal is None
    left, right = gate.full_sticks(PDP_30[0])
    assert abs(left[0]) < 0.02 and abs(right[0]) < 0.02


def test_wizard_math_uses_the_idle_mean_and_caps_the_deadzone():
    from joycon2link.ui.stick_wizard import (
        entry_from_profiles,
        idle_summary,
        preview_stick,
        profile_from_edges,
        suggest_deadzone,
    )

    samples = [(2003, 2021), (2004, 2020), (2002, 2023), (2003, 2021)]
    reading = idle_summary(samples)
    assert abs(reading.center[0] - 2003) < 1
    assert abs(reading.center[1] - 2021) < 2
    assert reading.noise_counts < 5
    assert suggest_deadzone(reading.noise_counts) <= 0.15
    assert suggest_deadzone(5000) == 0.15
    edges = [(2003 - 1300, 2021), (2003 + 1500, 2021), (2003, 2021 - 1200), (2003, 2021 + 1100)]
    cal = profile_from_edges(reading.center, edges)
    assert cal.above_x >= 1400
    assert cal.below_y >= 1100
    preview = preview_stick((2003, 2021), cal, suggest_deadzone(reading.noise_counts))
    assert abs(preview[0]) < 0.02 and abs(preview[1]) < 0.02
    saved = entry_from_profiles(cal, cal, 0.08)
    assert saved["left"][0] == cal.center_x
    assert saved["deadzone"] == 0.08


def test_center_and_deadzone_hold_an_idle_3f_stick():
    first = bytes.fromhex("3f000008507fbf8c60839f800090103d")
    second = bytes.fromhex("3f000008507faf8c60838f8000901020")
    gate = StickGate(deadzone=0.08)
    first_sticks = gate.simple_sticks(first)
    second_sticks = gate.simple_sticks(second)
    assert first_sticks == ((0.0, 0.0), (0.0, 0.0))
    left, right, _note = gate.filter_pair(*second_sticks, buttons_down=False)
    assert left == (0.0, 0.0)
    assert right == (0.0, 0.0)


def test_switch_stick_up_is_positive_thumb_y():
    cal = decode_stick_cal(bytes([0x40, 0x06, 0x40, 0x00, 0x08, 0x80, 0x40, 0x06, 0x40]))
    assert cal is not None
    _x, y = apply_stick_cal(cal.center_x, cal.center_y + 900, cal)
    assert y > 0.4
    gate = StickGate()
    report = bytearray(49)
    report[0] = 0x30
    # Learned center is the first sample. Push Y up on the second.
    idle = bytearray(report)
    _pack12(idle, 6, cal.center_x, cal.center_y)
    _pack12(idle, 9, cal.center_x, cal.center_y)
    gate.full_sticks(bytes(idle))
    pushed = bytearray(report)
    _pack12(pushed, 6, cal.center_x, cal.center_y + 900)
    _pack12(pushed, 9, cal.center_x, cal.center_y + 900)
    left, right = gate.full_sticks(bytes(pushed))
    assert left[1] > 0.4 and right[1] > 0.4


def _pack12(data: bytearray, offset: int, x: int, y: int) -> None:
    data[offset] = x & 0xFF
    data[offset + 1] = ((x >> 8) & 0x0F) | ((y & 0x0F) << 4)
    data[offset + 2] = (y >> 4) & 0xFF


def test_full_report_uses_calibration_and_deadzone():
    cal = decode_stick_cal(bytes([0x40, 0x06, 0x40, 0x00, 0x08, 0x80, 0x40, 0x06, 0x40]))
    assert cal is not None
    assert cal.center_x == 0x800
    neutral = apply_stick_cal(cal.center_x, cal.center_y, cal)
    assert neutral == (0.0, 0.0)
    nudged = apply_stick_cal(cal.center_x + 40, cal.center_y, cal)
    held = radial_deadzone(nudged[0], nudged[1], 0.08, (0.0, 0.0))
    assert held == (0.0, 0.0)
    pushed = apply_stick_cal(cal.center_x + 1200, cal.center_y, cal)
    moved = radial_deadzone(pushed[0], pushed[1], 0.08, (0.0, 0.0))
    assert moved[0] > 0.4
    chunks = {0x603D: bytes([0x40, 0x06, 0x40, 0x00, 0x08, 0x80, 0x40, 0x06, 0x40]) * 2}
    left, right = cals_from_spi(chunks)
    assert isinstance(left, StickCal) and left.center_x == 0x800
    assert right.center_x == 0x800


def test_no_virtual_pad_until_a_controller_sends_input_and_slots_are_unique():
    hub = Hub(AppConfig())
    hub.dsu_endpoint = "127.0.0.1:26760"
    right = "aa:bb:cc:dd:ee:01"
    _attach(hub, right, Model.RIGHT)
    combined, devices = hub.gamepad_targets()
    assert combined is None
    assert devices == {}
    data = bytearray(64)
    data[0:4] = (1).to_bytes(4, "little")
    hub.on_report(right, bytes(data), host_time=0.0)
    combined, devices = hub.gamepad_targets()
    assert combined is not None
    assert devices == {}
    assert hub.pad_reasons()["combined"].startswith("P1")
    hub.on_hid_sample(
        "0e6f:0186:30317d80ab45",
        model=Model.PRO,
        kind="generic",
        buttons=0,
        left=(0.0, 0.0),
        right=(0.0, 0.0),
        motion=None,
        battery_mv=None,
        path="pdp",
        vendor=0x0E6F,
        product=0x0186,
        product_name="Lic Pro Controller",
    )
    _combined, devices = hub.gamepad_targets()
    assert list(devices) == ["0e6f:0186:30317d80ab45"]
    slots = {row["label"]: row["dsu_slot"] for row in hub.snapshot().controllers if row["dsu_slot"] is not None}
    assert slots["Lic Pro Controller"] == 1
    assert "P1 slot 0" in hub.snapshot().dsu
    assert "Lic Pro Controller slot 1" in hub.snapshot().dsu
    assert "pro slot 0" not in hub.snapshot().dsu
    hub.on_hid_sample(
        "0e6f:0186:30317d80ab45",
        model=Model.PRO,
        kind="generic",
        buttons=0,
        left=(0.0, 0.0),
        right=(0.0, 0.0),
        motion=None,
        battery_mv=None,
        motion_available=False,
    )
    rows = {row["address"]: row for row in hub.snapshot().controllers}
    assert rows["0e6f:0186:30317d80ab45"]["dsu_slot"] is None
    assert rows["0e6f:0186:30317d80ab45"]["motion_available"] is False
    assert "0e6f:0186:30317d80ab45" in hub.gamepad_targets()[1]
    hub.detach(right, "link lost")
    combined, devices = hub.gamepad_targets()
    assert combined is None
    assert list(devices) == ["0e6f:0186:30317d80ab45"]
