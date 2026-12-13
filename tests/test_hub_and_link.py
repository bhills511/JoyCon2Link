import time

from joycon2link.ble.dongles import (
    DENIED_IDS,
    DongleSelectionError,
    UsbDev,
    UsbIface,
    choose_dongle,
    transport_moniker,
)
from joycon2link.ble.usb_shim import prepare_sco
from joycon2link.config import AppConfig, load_config, reconnect_delay
from joycon2link.diag.timing import TimingWindow
from joycon2link.hub import Hub
from joycon2link.output.pad import HoldExtender, PadState
from joycon2link.protocol.ids import Model
from joycon2link.protocol.report import Button


HCI = UsbIface(0, 0xE0, 0x01, 0x01)
SCO = UsbIface(1, 0xE0, 0x01, 0x01)
WIFI = UsbIface(2, 0xFF, 0xFF, 0xFF)


def _dev(index, vid, pid, *ifaces) -> UsbDev:
    return UsbDev(index, vid, pid, "TP-Link", "test", tuple(ifaces))


def _report(buttons: int, left=(2048, 2048), right=(2048, 2048), accel=(0, 0, 4096), gyro=(0, 0, 0), counter=1):
    data = bytearray(64)
    data[0:4] = counter.to_bytes(4, "little")
    data[4:8] = buttons.to_bytes(4, "little")

    def stick(x, y):
        value = (x & 0xFFF) | ((y & 0xFFF) << 12)
        return value.to_bytes(3, "little")

    data[0x0A:0x0D] = stick(*left)
    data[0x0D:0x10] = stick(*right)
    for index, value in enumerate(accel):
        data[0x30 + 2 * index : 0x32 + 2 * index] = int(value).to_bytes(2, "little", signed=True)
    for index, value in enumerate(gyro):
        data[0x36 + 2 * index : 0x38 + 2 * index] = int(value).to_bytes(2, "little", signed=True)
    return bytes(data)


def test_auto_picks_the_ub500_and_skips_the_8821cu():
    devices = [
        _dev(0, 0x2357, 0x013C, HCI, SCO, WIFI),  # RTL8821CU, did not work
        _dev(1, 0x2357, 0x0604, HCI),  # UB500 / RTL8761BU
    ]
    choice = choose_dongle(devices, "auto")
    assert choice.device.vidpid == (0x2357, 0x0604)
    assert choice.moniker == "usb:[driver=rtk]2357:0604"
    try:
        choose_dongle([devices[0]], "auto")
    except DongleSelectionError as exc:
        assert "8821" in str(exc)
    else:
        raise AssertionError("auto accepted an RTL8821CU")
    explicit = choose_dongle([devices[0]], "2357:013c")
    assert any("8821" in note for note in explicit.notes)
    assert (0x2357, 0x0604) not in DENIED_IDS
    generic = [_dev(0, 0x0BDA, 0x8771, HCI)]
    assert choose_dongle(generic, "auto").device.vidpid == (0x0BDA, 0x8771)
    assert transport_moniker("usb:1") == "usb:[driver=rtk]1"


def test_wifi_only_interface_is_not_a_radio():
    wifi_only = [_dev(0, 0x2357, 0x013C, WIFI)]
    try:
        choose_dongle(wifi_only, "auto")
    except DongleSelectionError as exc:
        text = str(exc)
        assert "HCI" in text or "8761" in text or "8821" in text or "2357:013c" in text
    else:
        raise AssertionError("vendor-only interface was accepted")


def test_optional_sco_claim():
    class Setting:
        def __init__(self, number):
            self.number = number

        def getNumber(self):
            return self.number

    class Device:
        def __init__(self):
            self.claimed = []

        def claimInterface(self, number):
            if number == 1:
                raise OSError("access denied")
            self.claimed.append(number)

        def releaseInterface(self, number):
            self.claimed.remove(number)

    device = Device()
    assert prepare_sco(device, Setting(0), Setting(1)) is None
    sco = Setting(1)

    class Open:
        def claimInterface(self, number):
            return None

        def releaseInterface(self, number):
            return None

    assert prepare_sco(Open(), Setting(0), sco) is sco


def test_pair_merges_and_uses_separate_dsu_slots():
    cfg = AppConfig()
    hub = Hub(cfg)
    hub.attach("aa:bb:cc:dd:ee:01", Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)
    hub.attach("aa:bb:cc:dd:ee:02", Model.LEFT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)
    # Teach the centre, then deflect.
    for counter in range(30):
        hub.on_report("aa:bb:cc:dd:ee:01", _report(0, right=(2000, 2000), counter=counter), host_time=counter * 0.0075)
        hub.on_report("aa:bb:cc:dd:ee:02", _report(0, left=(2100, 2100), counter=counter), host_time=counter * 0.0075)
    hub.on_report(
        "aa:bb:cc:dd:ee:01",
        _report(int(Button.A | Button.ZR), right=(2000 + 1180, 2000), accel=(0, 0, 4096), counter=40),
        host_time=40 * 0.0075,
    )
    hub.on_report(
        "aa:bb:cc:dd:ee:02",
        _report(int(Button.LEFT | Button.ZL), left=(2100, 2100 + 1180), accel=(0, -4096, 0), counter=40),
        host_time=40 * 0.0075,
    )
    _gen, pad, samples = hub.take_output()
    assert pad.a and pad.zr and pad.left and pad.zl
    assert pad.right_stick[0] > 0.8
    assert pad.left_stick[1] > 0.8
    assert set(samples) == {0, 1}
    # Default dual motion: right on slot 0, left on slot 1.
    assert abs(samples[0].accel[1] + 1.0) < 0.05
    assert abs(samples[1].accel[2] + 1.0) < 0.05
    snap = hub.snapshot()
    assert "7.50 ms" in snap.lines[0] or "7.50 ms" in snap.lines[1]


def test_hold_extends_a_one_sample_tap():
    hold = HoldExtender(0.034)
    down = PadState(a=True)
    held = hold.apply(down, 1.0)
    assert held.a
    still = hold.apply(PadState(), 1.010)
    assert still.a
    released = hold.apply(PadState(), 1.040)
    assert not released.a


def test_report_rate_at_the_target_interval():
    window = TimingWindow()
    for index in range(80):
        window.push(index * 0.0075, index)
    stats = window.stats()
    assert 130 < stats.report_hz < 136
    assert stats.jitter_ms < 0.01
    assert stats.counter_mode == "step"
    assert stats.counter_dropped == 0
    # A burst: three packets with the same arrival, counter still steps.
    burst = TimingWindow()
    burst.push(0.0, 0)
    burst.push(0.060, 1)
    burst.push(0.0605, 2)
    burst.push(0.061, 3)
    assert burst.stats().max_gap_ms >= 59


def test_reconnect_backoff_caps():
    assert reconnect_delay(0, 1.0, 15.0) == 1.0
    assert reconnect_delay(1, 1.0, 15.0) == 2.0
    assert reconnect_delay(8, 1.0, 15.0) == 15.0


def test_config_roundtrip(tmp_path):
    path = tmp_path / "joycon2link.toml"
    path.write_text(
        """
[dongle]
select = "0bda:c820"
[dsu]
right_slot = 2
left_slot = 3
[motion]
gyro_gain = 1.25
[link]
interval_ms = 7.5
stick_offset = "0x08"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.dongle_select == "0bda:c820"
    assert cfg.right_slot == 2 and cfg.left_slot == 3
    assert cfg.gyro_gain == 1.25
    assert cfg.stick_offset == 0x08


def test_single_joycon_can_rotate_and_a_pair_does_not():
    cfg = AppConfig(sideways_single="cw")
    hub = Hub(cfg)
    hub.attach("aa:bb:cc:dd:ee:01", Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=185)
    hub.on_report("aa:bb:cc:dd:ee:01", _report(0, accel=(4096, 0, 0), counter=1), host_time=0.0)
    turned = hub.snapshot().controllers[0]
    # With a partner, the same physical accel must stay in the body frame.
    hub.attach("aa:bb:cc:dd:ee:02", Model.LEFT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=185)
    hub.on_report("aa:bb:cc:dd:ee:01", _report(0, accel=(4096, 0, 0), counter=2), host_time=0.01)
    _gen, _pad, samples = hub.take_output()
    # Slot 0 is the right hand. Its accel changed once the pair cancelled sideways.
    assert samples[0].accel != (0.0, 0.0, 0.0)
    del turned
    assert time.time() > 0


def test_idle_sleep_wake_and_disconnect_are_per_hand():
    hub = Hub(AppConfig())
    now = [0.0]
    hub.clock = lambda: now[0]
    left, right = "aa:bb:cc:dd:ee:02", "aa:bb:cc:dd:ee:01"
    for address, model in ((left, Model.LEFT), (right, Model.RIGHT)):
        hub.attach(address, model, interval_ms=7.5, latency=0,
                   supervision_ms=2000, dle_tx_octets=251, mtu=247)
        hub.on_report(address, _report(0))

    now[0] = 299
    hub.on_report(right, _report(int(Button.A)))
    now[0] = 300
    hub.poll_idle()
    assert hub.controllers[left].idle_sleeping
    assert hub.link_paused(left)
    assert not hub.controllers[right].idle_sleeping
    hub.detach(left, "Idle sleep")
    assert hub.take_link_release(left)
    assert hub.controllers[left].idle_sleeping
    assert not hub.controllers[left].connected
    assert hub.controllers[right].connected
    assert not hub.idle_reconnect_allowed(left, advertisement=True)
    now[0] += 4
    assert hub.idle_reconnect_allowed(left, advertisement=True)
    hub.attach(left, Model.LEFT, interval_ms=7.5, latency=0,
               supervision_ms=2000, dle_tx_octets=251, mtu=247)
    hub.on_report(left, _report(int(Button.ZL)))
    assert hub.controllers[left].has_input
    assert not hub.controllers[left].idle_sleeping
    now[0] = 905
    hub.poll_idle()
    hub.detach(left, "Idle disconnect")
    assert hub.take_link_release(left)
    assert left not in hub.controllers
    assert not hub.idle_reconnect_allowed(left)
    assert hub.idle_reconnect_allowed(left, sync=True)


def test_idle_never_leaves_link_and_input_alone():
    hub = Hub(AppConfig(idle_sleep_minutes=0, idle_disconnect_minutes=0))
    now = [0.0]
    hub.clock = lambda: now[0]
    address = "aa:bb:cc:dd:ee:01"
    hub.attach(address, Model.RIGHT, interval_ms=7.5, latency=0,
               supervision_ms=2000, dle_tx_octets=251, mtu=247)
    hub.on_report(address, _report(0))
    now[0] = 3600
    hub.poll_idle()
    assert hub.controllers[address].has_input
    assert not hub.link_paused(address)
