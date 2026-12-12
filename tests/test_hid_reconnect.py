import time

from joycon2link.config import AppConfig, load_config, save_config
from joycon2link.hub import Hub
from joycon2link.input.hid_parse import parse_hid, switch_init_reports, switch_output
from joycon2link.input.hid_watch import HidDevice, HidWatcher
from joycon2link.input.hidhide import hidhide_status
from joycon2link.input.reconnect import ReconnectMachine, classify_connect_error
from joycon2link.protocol.report import Button


def test_stick_up_is_positive_on_ds4_generic_and_joycon():
    from joycon2link.input.hid_generic import heuristic_sample
    from joycon2link.protocol.sticks import StickCalibrator

    ds4 = bytearray(16)
    ds4[0] = 0x01
    ds4[1] = 128
    ds4[2] = 0  # DS4 raw up
    ds4[3] = 128
    ds4[4] = 0
    ds4[5] = 0x08
    sample = parse_hid(bytes(ds4), 0x054C, 0x05C4, deadzone=0.0)
    assert sample is not None
    assert sample.left_stick[1] > 0.5
    assert sample.right_stick[1] > 0.5
    from joycon2link.input.hid_generic import HidField, ReportLayout, sample_from_layout

    # Byte 0 ends the heuristic axis scan, so the lowest up sample it can see is 1.
    generic = heuristic_sample(bytes([0x01, 128, 1, 128, 1, 8, 0, 0]))
    assert generic is not None and generic.left_stick[1] > 0.5
    laid_out = sample_from_layout(
        bytes([128, 0, 128, 0]),
        [
            ReportLayout(
                None,
                [
                    HidField("axis", 0x30, 0, 8, 0, 255),
                    HidField("axis", 0x31, 8, 8, 0, 255),
                    HidField("axis", 0x32, 16, 8, 0, 255),
                    HidField("axis", 0x35, 24, 8, 0, 255),
                ],
            )
        ],
    )
    assert laid_out is not None and laid_out.left_stick[1] > 0.5
    cal = StickCalibrator(still_samples=2, deadzone=0.0)
    cal.apply(2000, 2000)
    cal.apply(2000, 2000)
    _x, y = cal.apply(2000, 2000 + 1180)
    assert y > 0.5


def test_invert_flags_roundtrip_and_flip_thumb_y(tmp_path):
    from joycon2link.ui.stick_wizard import entry_from_profiles
    from joycon2link.input.switch_proto import StickCal

    cal = StickCal(2000, 2000, 1200, 1200, 1200, 1200)
    entry = entry_from_profiles(cal, cal, 0.08)
    assert entry["invert_left_y"] is False
    entry["invert_left_y"] = True
    cfg = AppConfig()
    cfg.stick_cals["aa:bb:cc:dd:ee:02"] = entry
    path = tmp_path / "joycon2link.toml"
    save_config(path, cfg)
    loaded = load_config(path)
    assert loaded.stick_cals["aa:bb:cc:dd:ee:02"]["invert_left_y"] is True
    hub = Hub(loaded)
    from joycon2link.protocol.ids import Model

    hub.attach(
        "aa:bb:cc:dd:ee:02",
        Model.LEFT,
        interval_ms=7.5,
        latency=0,
        supervision_ms=2000,
        dle_tx_octets=251,
        mtu=247,
    )
    data = bytearray(64)
    data[0:4] = (1).to_bytes(4, "little")
    value = (2000 & 0xFFF) | ((2000 + 1180) << 12)
    data[0x0A:0x0D] = value.to_bytes(3, "little")
    for _ in range(4):
        hub.on_report("aa:bb:cc:dd:ee:02", bytes(data), host_time=0.0)
    assert hub.pad.left_stick[1] < 0


def test_reconnect_backoff_and_reinit():
    machine = ReconnectMachine(initial_s=1.0, max_s=4.0)
    machine.remember("pad")
    assert machine.due(0.0) == ["pad"]
    assert machine.due(0.0) == []
    machine.note_online("pad")
    machine.note_init("pad")
    assert machine.state("pad") == "online"
    assert machine.devices["pad"].needs_init is False
    machine.note_drop("pad", 10.0)
    assert machine.state("pad").startswith("reconnecting")
    assert machine.devices["pad"].needs_init is True
    assert machine.due(10.0) == []
    assert machine.due(11.0) == ["pad"]
    machine.note_failed("pad", 11.0)
    assert machine.due(12.0) == []
    assert machine.due(13.0) == ["pad"]


def test_switch_init_is_report_mode_imu_vibration_and_leds():
    reports = switch_init_reports(0x01)
    assert [item[10] for item in reports] == [0x03, 0x40, 0x48, 0x30]
    assert reports[0][11] == 0x30  # standard full input
    assert reports[1][11] == 0x01
    assert reports[3][11] == 0x01
    assert switch_output(4, 0x30, 0x02)[1] == 4


def test_ds4_buttons_and_partial_switch_report():
    ds4 = bytearray(64)
    ds4[0] = 0x01
    ds4[1] = 255
    ds4[2] = 128
    ds4[3] = 128
    ds4[4] = 128
    ds4[5] = 0x08 | 0x20  # hat released, cross
    ds4[13:15] = (100).to_bytes(2, "little", signed=True)
    sample = parse_hid(bytes(ds4), 0x054C, 0x05C4)
    assert sample is not None
    assert sample.kind == "ds4"
    assert sample.has_imu
    assert Button.A in Button(sample.buttons)
    assert sample.left_stick[0] > 0.9
    short = bytearray(12)
    short[0] = 0x30
    short[3] = 0x08  # A
    partial = parse_hid(bytes(short), 0x1234, 0x0001)
    nintendo = parse_hid(bytes(short), 0x057E, 0x2009)
    assert nintendo is not None and Button.A in Button(nintendo.buttons)
    if partial is not None:
        assert partial.kind == "generic"
        assert not partial.has_imu
        assert Button.A not in Button(partial.buttons) or partial.left_stick != nintendo.left_stick
    simple = parse_hid(bytes([0x3F, 0x01, 0x00]), 0x057E, 0x2009)
    assert simple is not None and not simple.has_imu
    assert Button.DOWN in Button(simple.buttons)


def test_watcher_reads_a_ds4_and_reinits_a_switch_pad_after_drop():
    hub = Hub(AppConfig())
    watcher = HidWatcher(hub.cfg, hub)
    ds4 = HidDevice("ds4-path", 0x054C, 0x09CC, "AAAA", "DualShock 4")
    report = bytearray(64)
    report[0] = 0x01
    report[5] = 0x08 | 0x20
    watcher.poll_once([ds4], lambda _path: bytes(report))
    combined, devices = hub.gamepad_targets()
    assert combined is None
    assert any(state.a for state in devices.values())
    _gen, _pad, samples = hub.take_output()
    assert samples
    pro = HidDevice("pro-path", 0x057E, 0x2009, "BBBB", "Pro Controller")
    body = bytearray(64)
    body[0] = 0x30
    body[3] = 0x08
    watcher.poll_once([ds4, pro], lambda path: bytes(report if "ds4" in path else body), lambda *_args: None)
    assert any(payload[10] == 0x40 for _path, payload in watcher.writes)
    assert hub.controllers[pro.ident].source == "hid"
    # Drop and come back. Init is sent again.
    before = len(watcher.writes)
    watcher.poll_once([ds4], lambda path: bytes(report))
    assert pro.ident not in {live for live in hub.controllers if hub.controllers[live].connected}
    watcher.machine.devices[pro.ident].next_try = 0
    watcher.poll_once([ds4, pro], lambda path: bytes(report if "ds4" in path else body))
    assert len(watcher.writes) > before
    assert hub.controllers[pro.ident].connected


def test_stale_connection_identifier_waits_for_an_advertisement():
    assert classify_connect_error("UNKNOWN_CONNECTION_IDENTIFIER_ERROR") == "stale_identifier"
    assert classify_connect_error("Unknown Connection Identifier") == "stale_identifier"
    assert classify_connect_error("timeout") == "retry"


def test_present_pad_reconnects_without_waiting_out_backoff_and_logs_it():
    hub = Hub(AppConfig())
    watcher = HidWatcher(hub.cfg, hub)
    ds4 = HidDevice("ds4-path", 0x054C, 0x09CC, "AAAA", "DualShock 4")
    report = bytearray(64)
    report[0] = 0x01
    report[5] = 0x08
    watcher.poll_once([ds4], lambda _path: bytes(report))
    watcher.poll_once([], lambda _path: None)
    assert "reconnecting" in hub.controllers[ds4.ident].detail
    watcher.machine.devices[ds4.ident].next_try = time.monotonic() + 10_000
    watcher.poll_once([ds4], lambda _path: bytes(report))
    assert hub.controllers[ds4.ident].connected
    assert any("present, opening now" in line for line in hub.log)


def test_switch_protocol_setup_is_sent_again_after_a_drop():
    hub = Hub(AppConfig())
    watcher = HidWatcher(hub.cfg, hub)
    pdp = HidDevice("pdp-path", 0x0E6F, 0x0186, "CCCC", "Lic Pro Controller")
    report = bytearray(49)
    report[0] = 0x30
    watcher.poll_once([pdp], lambda _path: bytes(report), lambda *_args: None)
    assert any(payload[10] == 0x03 for _path, payload in watcher.writes)
    before = len(watcher.writes)
    watcher.poll_once([], lambda _path: None)
    watcher.poll_once([pdp], lambda _path: bytes(report), lambda *_args: None)
    assert len(watcher.writes) > before
    assert any("opening" in line for line in hub.log)


def test_remembered_devices_roundtrip_and_are_not_an_allowlist(tmp_path):
    cfg = AppConfig()
    cfg.remembered["aa:bb:cc:dd:ee:01"] = "right"
    path = tmp_path / "joycon2link.toml"
    save_config(path, cfg)
    loaded = load_config(path)
    assert loaded.remembered["aa:bb:cc:dd:ee:01"] == "right"
    assert loaded.known_addresses == ()
    status = hidhide_status()
    assert "Windows" in status or "HidHide CLI found" in status


def test_silence_watch_notices_a_link_that_stopped_reporting():
    from joycon2link.input.reconnect import SilenceWatch

    watch = SilenceWatch(limit_s=5.0, last=100.0)
    assert not watch.expired(102.0)
    watch.feed(104.0)
    assert not watch.expired(108.0)
    assert watch.expired(109.5)
    assert watch.idle(104.5) == 0.5
    # A limit below half a second would flap on a healthy 7.5 ms link.
    quick = SilenceWatch(limit_s=0.01, last=0.0)
    assert not quick.expired(0.4)
    assert quick.expired(0.6)


def test_bring_up_has_a_deadline():
    """A controller that stalls in discovery must not pin the guard forever."""

    import pathlib

    source = pathlib.Path("src/joycon2link/ble/radio.py").read_text(encoding="utf-8")
    for call in ("peer.request_mtu", "peer.discover_all", "peer.subscribe"):
        index = source.index(call)
        window = source[max(0, index - 120):index]
        assert "wait_for" in window, f"{call} is not bounded by a timeout"
