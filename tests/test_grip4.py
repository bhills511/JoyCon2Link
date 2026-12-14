import os
import threading
import time

import pytest

from joycon2link.config import AppConfig, dump_config, load_config
from joycon2link.hub import Hub, choose_transport
from joycon2link.input import grip_cmd
from joycon2link.input.grip_usb import GripWatcher, payload_for
from joycon2link.protocol.ids import Model
from joycon2link.protocol.report import Button, parse_input_report
from joycon2link.protocol.usb_report import SpecificReport


def packet(report_id, power=0x20, buttons=(0, 0), stick=(0x05, 0x18, 0x7E), counter=1):
    data = bytearray(64)
    data[0] = report_id
    data[1] = counter
    data[2] = power
    data[3], data[4] = buttons
    data[5] = 1
    data[6:9] = bytes(stick)
    return bytes(data)


# ---- 0x07 / 0x08 translation -------------------------------------------------

def test_left_specific_report_translates_to_common_layout():
    t = SpecificReport(Model.LEFT)
    out = t.translate(packet(0x07, buttons=(0x80 | 0x20 | 0x08, 0x01), counter=0x20))
    assert len(out) == 63
    report = parse_input_report(out)
    assert report.buttons == Button.STICK_L | Button.ZL | Button.UP | Button.CAPTURE
    assert report.left_stick == (0x805, 0x7E1)   # centre, as measured at 0x05 5 7E on ZPC
    assert report.counter == 0
    assert out[7] & 0xC0 == 0                    # seated rail bits stay clear
    assert report.battery_mv == 3300 + 800       # level 8 from power byte 0x20


def test_right_specific_report_translates_to_common_layout():
    t = SpecificReport(Model.RIGHT)
    out = t.translate(packet(0x08, buttons=(0x02 | 0x40 | 0x10, 0xC1), power=0x07))
    report = parse_input_report(out)
    assert report.buttons == (Button.A | Button.PLUS | Button.R | Button.SL_R
                              | Button.SR_R | Button.HOME)
    assert report.right_stick == (0x805, 0x7E1)
    assert out[0x21] == 0x34                     # charging bit


def test_specific_report_counter_wraps_and_wrong_id_is_ignored():
    t = SpecificReport(Model.LEFT)
    counts = [parse_input_report(t.translate(packet(0x07, counter=c))).counter for c in (254, 255, 0, 1)]
    assert counts == [0, 1, 2, 3]
    assert t.translate(packet(0x08)) is None     # right report on a left hand
    assert t.translate(packet(0x05)) is None
    assert SpecificReport(Model.RIGHT).translate(b"\x08\x00") is None


def test_payload_for_accepts_common_and_specific():
    t = SpecificReport(Model.LEFT)
    payload, rid = payload_for(b"\x05" + bytes(63), t)
    assert rid == 5 and len(payload) == 63
    payload, rid = payload_for(packet(0x07), t)
    assert rid == 7 and len(payload) == 63
    assert payload_for(packet(0x09), t) == (None, 9)
    assert payload_for(b"", t) == (None, None)


# ---- reader: 0x07/0x08 now streams instead of "ignoring report" -----------------

class FakeDevice:
    def __init__(self, packets):
        self.packets = list(packets)
        self.closed = False

    def open_path(self, path):
        pass

    def read(self, size, timeout):
        if self.packets:
            return self.packets.pop(0)
        time.sleep(.01)
        return b""

    def close(self):
        self.closed = True


class FakeHid:
    def __init__(self, packets):
        self.packets = packets

    def device(self):
        return FakeDevice(self.packets)


def test_reader_streams_default_report_and_asks_for_0x05(monkeypatch):
    monkeypatch.setattr("joycon2link.input.grip_usb.SWITCH_AFTER_S", 0.0)
    hub = Hub(AppConfig())
    asked = []
    watcher = GripWatcher(hub, select_common=lambda side: asked.append(side) or "stub")
    packets = [packet(0x07, buttons=(0x10, 0), counter=c) for c in range(5)]
    watcher.read(FakeHid(packets), Model.LEFT, "p")
    for thread in threading.enumerate():
        if thread.name.startswith("USB cmd"):
            thread.join(1)
    assert asked == [Model.LEFT]
    assert watcher.silent == set() or Model.LEFT not in watcher.silent
    # the hand went through attach/detach cleanly; buttons arrived while attached
    assert "USB-left" not in hub.controllers


def test_reader_common_report_never_issues_commands(monkeypatch):
    monkeypatch.setattr("joycon2link.input.grip_usb.SWITCH_AFTER_S", 0.0)
    hub = Hub(AppConfig())
    asked = []
    watcher = GripWatcher(hub, select_common=lambda side: asked.append(side))
    watcher.read(FakeHid([b"\x05" + bytes(63)] * 3), Model.RIGHT, "p")
    assert asked == []


# ---- bulk command helper ------------------------------------------------------

def test_commands_never_pairing_and_use_usb_transport():
    commands = grip_cmd.command_list()
    assert commands[0] == bytes.fromhex("03 91 00 0A 00 04 00 00 05 00 00 00")
    assert all(item[0] != 0x15 and item[2] == 0x00 for item in commands)


class FakeHandle:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def claimInterface(self, n):
        self.log.append(("claim", n))

    def releaseInterface(self, n):
        self.log.append(("release", n))

    def bulkWrite(self, ep, data, timeout):
        self.log.append(("write", ep, bytes(data)))


class FakeDev:
    def __init__(self, pid, handle, fail=None):
        self.pid, self.h, self.fail = pid, handle, fail

    def getVendorID(self):
        return 0x057E

    def getProductID(self):
        return self.pid

    def open(self):
        if self.fail:
            raise self.fail
        return self.h


class FakeUsb:
    def __init__(self, devices):
        self.devices = devices

    def USBContext(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def getDeviceList(self, skip_on_error=True):
        return self.devices


def test_select_common_writes_over_bulk_and_reports_busy():
    log = []
    ok = FakeUsb([FakeDev(0x2067, FakeHandle(log))])
    assert "sent" in grip_cmd.select_common(Model.LEFT, ok, gap_s=0)
    assert [e for e in log if e[0] == "write"][0][1] == 0x02
    assert log[0] == ("claim", 1) and log[-1] == ("release", 1)
    busy = FakeUsb([FakeDev(0x2066, None, fail=OSError("access denied"))])
    assert "busy" in grip_cmd.select_common(Model.RIGHT, busy)
    assert grip_cmd.select_common(Model.RIGHT, FakeUsb([])) == "device not found"


# ---- transport choice / detection --------------------------------------------

@pytest.mark.parametrize("usb_present,streaming,ble,seated,expected", [
    (True, True, False, False, "usb"),
    (True, True, True, True, "usb"),
    (True, False, False, False, "usb-pending"),
    (True, False, True, True, "usb-pending"),
    (False, False, True, True, "wireless-seated"),
    (False, False, True, False, "wireless"),
    (False, False, False, False, "none"),
])
def test_choose_transport(usb_present, streaming, ble, seated, expected):
    assert choose_transport(usb_present, streaming, ble, seated) == expected


def attach(hub, address, side, source):
    hub.attach(address, side, source=source, interval_ms=None, latency=None,
               supervision_ms=None, dle_tx_octets=None, mtu=None)


def test_hand_location_follows_enumeration_and_stream():
    hub = Hub(AppConfig())
    assert hub.hand_location(Model.LEFT) == "none"
    attach(hub, "left", Model.LEFT, "ble")
    hub.on_report("left", bytes(63))                 # rail bits clear: seated
    assert hub.hand_location(Model.LEFT) == "wireless-seated"
    hub.usb_seen(Model.LEFT, True)
    assert hub.hand_location(Model.LEFT) == "usb-pending"
    attach(hub, "USB-left", Model.LEFT, "usb")
    assert hub.hand_location(Model.LEFT) == "usb"
    assert hub.hand_location(Model.RIGHT) == "none"


def test_enumeration_releases_wireless_and_holds_the_radio():
    hub = Hub(AppConfig())
    held, released = [], []
    hub.on_usb_hold = held.append
    hub.on_link_release = released.append
    attach(hub, "left", Model.LEFT, "ble")
    hub.usb_seen(Model.LEFT, True)
    assert held == [Model.LEFT] and released == ["left"]
    hub.usb_seen(Model.LEFT, True)                   # no new transition, no repeat
    assert held == [Model.LEFT]


def test_wireless_report_is_dropped_while_usb_is_pending():
    hub = Hub(AppConfig())
    released = []
    hub.on_link_release = released.append
    attach(hub, "left", Model.LEFT, "ble")
    hub._usb_first_seen[Model.LEFT] = hub.clock()    # enumerated, no stream yet
    hub.on_report("left", bytes(63))
    assert released == ["left"]
    assert not hub.controllers["left"].connected


def test_startup_waits_for_the_first_usb_scan_only_briefly():
    hub = Hub(AppConfig())
    now = [hub._started_at]
    hub.clock = lambda: now[0]
    assert hub.usb_scan_pending()
    hub.usb_scan_finished()
    assert not hub.usb_scan_pending()
    fresh = Hub(AppConfig())
    fresh.clock = lambda: fresh._started_at + fresh.USB_SCAN_WAIT_S + .1
    assert not fresh.usb_scan_pending()              # never blocks forever
    off = Hub(AppConfig(usb_grip=False))
    assert not off.usb_scan_pending()


# ---- unplug search toggle -----------------------------------------------------

def test_unplug_toggle_defaults_on_and_round_trips(tmp_path):
    assert AppConfig().usb_unplug_search is True
    path = tmp_path / "joycon2link.toml"
    path.write_text("[hid]\nusb_grip = true\n", encoding="utf-8")
    assert load_config(path).usb_unplug_search is True        # key absent: on
    cfg = AppConfig()
    cfg.usb_unplug_search = False
    path.write_text(dump_config(cfg), encoding="utf-8")
    assert "usb_unplug_search = false" in path.read_text(encoding="utf-8")
    assert load_config(path).usb_unplug_search is False
    cfg.usb_unplug_search = True
    path.write_text(dump_config(cfg), encoding="utf-8")
    assert load_config(path).usb_unplug_search is True


def test_unplug_starts_a_wireless_search_when_on():
    cfg = AppConfig()
    cfg.remembered = {"C8:91:43:9F:F2:32/P": "left"}
    hub = Hub(cfg)
    searched = []
    hub.on_wireless_search = searched.append
    now = [100.0]
    hub.clock = lambda: now[0]
    hub._idle_disconnected["c8:91:43:9f:f2:32"] = hub.clock()
    hub.usb_seen(Model.LEFT, True)
    hub.usb_seen(Model.LEFT, False)
    assert searched == []                            # settle window first
    now[0] += hub.UNPLUG_SETTLE_S
    hub.poll_unplugged()
    assert searched == [Model.LEFT]
    assert hub.wireless_search_active(Model.LEFT)
    assert not hub.wireless_search_active(Model.RIGHT)
    assert hub._idle_disconnected == {}
    assert not hub.usb_blocks_ble(Model.LEFT)


def test_unplug_does_not_search_when_off():
    hub = Hub(AppConfig(usb_unplug_search=False))
    searched = []
    hub.on_wireless_search = searched.append
    now = [100.0]
    hub.clock = lambda: now[0]
    hub.usb_seen(Model.LEFT, True)
    hub.usb_seen(Model.LEFT, False)
    now[0] += hub.UNPLUG_SETTLE_S
    hub.poll_unplugged()
    assert searched == []
    assert not hub.wireless_search_active(Model.LEFT)


def test_settings_page_has_the_toggle(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from joycon2link.ui.gui import SettingsPage

    from PySide6.QtWidgets import QWidget

    class Owner(QWidget):
        def apply_layout_hotkey(self):
            pass

        def _close_settings(self):
            pass

    app = QApplication.instance() or QApplication([])
    cfg = AppConfig()
    cfg.config_path = tmp_path / "joycon2link.toml"
    hub = Hub(cfg)
    owner = Owner()
    page = SettingsPage(hub, owner)
    assert page.usb_search.text() == "Search wirelessly when USB grip is unplugged"
    assert page.usb_search.isChecked()
    page.usb_search.setChecked(False)
    page._save()
    assert cfg.usb_unplug_search is False
    assert load_config(cfg.config_path).usb_unplug_search is False
