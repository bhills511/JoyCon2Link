"""Grip Preview 7: hold the vendor interface, player LEDs and select-0x05 over USB."""

import json
import threading

from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.input import grip_cmd
from joycon2link.input.grip_cmd import GripBulk, led_command, start_output
from joycon2link.input.grip_usb import GripWatcher
from joycon2link.input.hidhide_auto import HidHideManager
from joycon2link.protocol.ids import PRODUCT_LEFT, PRODUCT_RIGHT, Model
from joycon2link.setup.hidhide_helper import HELPER_PS1


class FakeHandle:
    def __init__(self, log, side):
        self.log, self.side = log, side

    def claimInterface(self, n):
        self.log.append(("claim", self.side, n))

    def releaseInterface(self, n):
        self.log.append(("release", self.side, n))

    def bulkWrite(self, ep, data, timeout):
        self.log.append(("write", self.side, ep, bytes(data)))

    def bulkRead(self, ep, n, timeout):
        raise OSError("timeout")

    def close(self):
        self.log.append(("close", self.side))


class FakeDev:
    def __init__(self, world, pid):
        self.world, self.pid = world, pid

    def getVendorID(self):
        return 0x057E

    def getProductID(self):
        return self.pid

    def open(self):
        if self.world.holder.get(self.pid):
            raise OSError("LIBUSB_ERROR_ACCESS [-3]")
        return FakeHandle(self.world.log, self.pid)


class FakeWorld:
    def __init__(self, pids=(PRODUCT_LEFT, PRODUCT_RIGHT), holder=()):
        self.log = []
        self.holder = {pid: True for pid in holder}
        self.devices = [FakeDev(self, pid) for pid in pids]

    def USBContext(self):
        return self

    def open(self):
        pass

    def close(self):
        pass

    def getDeviceList(self, skip_on_error=True):
        return self.devices

    def writes(self, pid=None):
        return [e[3] for e in self.log if e[0] == "write" and (pid is None or e[1] == pid)]


def bulk(world, **kw):
    return GripBulk(world, gap_s=0, sleep=lambda s: None, **kw)


def test_led_and_start_output_commands():
    assert led_command(0x01) == bytes.fromhex("09 91 00 07 00 08 00 00 01 00 00 00 00 00 00 00")
    assert led_command(0x1F)[8] == 0x0F
    assert start_output() == bytes.fromhex("03 91 00 0D 00 08 00 00 01 00 FF FF FF FF FF FF")
    assert all(c[0] != 0x15 for c in (led_command(1), start_output(), *grip_cmd.command_list()))


def test_link_is_opened_once_and_kept_for_leds_and_select():
    world = FakeWorld()
    b = bulk(world)
    assert b.set_led(Model.LEFT, 1) == "LED set"
    assert b.select_common(Model.LEFT).startswith("sent select-0x05")
    assert b.set_led(Model.LEFT, 2) == "LED set"
    assert [e for e in world.log if e[0] == "claim"] == [("claim", PRODUCT_LEFT, 1)]
    assert not [e for e in world.log if e[0] in {"release", "close"}]     # still held
    assert world.writes(PRODUCT_LEFT)[0] == led_command(1)
    assert world.writes(PRODUCT_LEFT)[-1] == led_command(2)
    assert b.led_sent[Model.LEFT] == 2
    b.close(Model.LEFT)
    assert ("release", PRODUCT_LEFT, 1) in world.log and ("close", PRODUCT_LEFT) in world.log
    assert Model.LEFT not in b.led_sent


def test_later_select_tries_add_start_output():
    world = FakeWorld()
    b = bulk(world)
    b.select_common(Model.RIGHT)
    first = world.writes()
    assert start_output() not in first
    b.select_common(Model.RIGHT)
    assert start_output() in world.writes()[len(first):]


def test_busy_interface_is_reported_without_release_hook():
    b = bulk(FakeWorld(holder=[PRODUCT_RIGHT]))
    assert "busy" in b.select_common(Model.RIGHT)
    ok, text = b.open(Model.RIGHT)
    assert not ok and text.startswith("held by another app")


def test_busy_interface_is_released_through_the_helper_then_opened():
    world = FakeWorld(holder=[PRODUCT_LEFT])
    asked = []

    def release(side):
        asked.append(side)
        world.holder.clear()         # the restart dropped the other program's handle
        return True

    b = bulk(world, release=release)
    assert b.set_led(Model.LEFT, 1) == "LED set"
    assert asked == [Model.LEFT]


def test_release_is_limited_by_cooldown_and_count():
    world = FakeWorld(holder=[PRODUCT_LEFT])
    now = [1000.0]
    asked = []
    b = bulk(world, release=lambda side: asked.append(side) or False, clock=lambda: now[0])
    b.open(Model.LEFT)
    b.open(Model.LEFT)
    assert len(asked) == 1                      # retry delay
    # Grip 8: a release the helper could not do does not spend the budget ...
    for _ in range(5):
        now[0] += b.RELEASE_RETRY_S + 1
        b.open(Model.LEFT)
    assert len(asked) == 6
    # ... but a release that happened is capped
    asked.clear()
    b = bulk(world, release=lambda side: asked.append(side) or True, clock=lambda: now[0])
    for _ in range(6):
        now[0] += b.RELEASE_COOLDOWN_S + 1
        b.open(Model.LEFT)
    assert len(asked) == b.RELEASE_MAX


def test_write_failure_drops_the_link_and_resends_after_reopen():
    world = FakeWorld()
    b = bulk(world)
    b.set_led(Model.LEFT, 1)
    handle = b._links[Model.LEFT]

    def boom(*a):
        raise OSError("device gone")

    handle.bulkWrite = boom
    assert b.set_led(Model.LEFT, 2).startswith("write failed")
    assert not b.is_open(Model.LEFT) and Model.LEFT not in b.led_sent
    assert b.set_led(Model.LEFT, 2) == "LED set" and b.led_sent[Model.LEFT] == 2


# ---- GripWatcher: LEDs follow the player assignment ------------------------------

def watcher(world=None, **kw):
    hub = Hub(AppConfig())
    w = GripWatcher(hub)
    w.bulk = bulk(world or FakeWorld(), **kw)
    return hub, w


def test_leds_follow_feedback_and_are_resent_after_a_new_link():
    world = FakeWorld()
    hub, w = watcher(world)
    w.present = {Model.LEFT}
    hub.attach("USB-left", Model.LEFT, interval_ms=None, latency=None, supervision_ms=None,
               dle_tx_octets=None, mtu=None, source="usb")
    w._service(Model.LEFT)
    assert world.writes(PRODUCT_LEFT) == [led_command(1)]
    w._service(Model.LEFT)
    assert len(world.writes(PRODUCT_LEFT)) == 1          # unchanged, nothing resent
    hub._feedback_one("USB-left", "led", 4)              # player assignment changed
    w._service(Model.LEFT)
    assert world.writes(PRODUCT_LEFT)[-1] == led_command(4)
    w.bulk.close(Model.LEFT)                             # re-enumerated: new link gets the lamp again
    w._service(Model.LEFT)
    assert world.writes(PRODUCT_LEFT)[-1] == led_command(4)
    assert hub.drain_feedback("USB-left") == []


def test_failed_leds_back_off_then_retry():
    world = FakeWorld(holder=[PRODUCT_LEFT])
    hub, w = watcher(world)
    w.present = {Model.LEFT}
    hub._feedback_one("USB-left", "led", 1)
    w._service(Model.LEFT)
    assert world.writes() == [] and w._led_fail[Model.LEFT] == 1
    first_due = w._led_next[Model.LEFT]
    w._service(Model.LEFT)                               # still backing off
    assert w._led_fail[Model.LEFT] == 1
    world.holder.clear()
    w._led_next[Model.LEFT] = 0.0
    w._service(Model.LEFT)
    assert world.writes() == [led_command(1)] and Model.LEFT not in w._led_fail and first_due > 0


def test_hand_removed_closes_the_link():
    world = FakeWorld()
    hub, w = watcher(world)
    w.sync_presence({Model.LEFT})
    w.bulk.open(Model.LEFT)
    w.sync_presence(set())
    assert not w.bulk.is_open(Model.LEFT)


def test_release_hook_goes_to_the_cloak_with_the_hands_product_id():
    hub, w = watcher()
    seen = []

    class Cloak:
        def release_vendor(self, product):
            seen.append(product)
            return True

    assert w._release_vendor(Model.LEFT) is False        # no cloak yet
    hub.cloak = Cloak()
    assert w._release_vendor(Model.LEFT) and w._release_vendor(Model.RIGHT)
    assert seen == [PRODUCT_LEFT, PRODUCT_RIGHT]


def test_select_retries_keep_going_slowly(monkeypatch):
    monkeypatch.setattr("joycon2link.input.grip_usb.SWITCH_AFTER_S", 0.0)
    hub, w = watcher()
    asked = []
    w.select_common = lambda side: asked.append(side) or "stub"
    clock = [100.0]
    monkeypatch.setattr("joycon2link.input.grip_usb.time.monotonic", lambda: clock[0])
    for step in range(12):
        clock[0] += 7.0
        w._maybe_switch(Model.LEFT, 0.0)
        for thread in threading.enumerate():
            if thread.name.startswith("USB cmd"):
                thread.join(1)
    assert 3 < len(asked) < 12                            # past the quick tries, slower after


# ---- helper manager: release the vendor interface ---------------------------------

class FakeSystem:
    def __init__(self, base, message="restarted 1 Joy-Con vendor interface(s), 0 failed", ok=True):
        self.base, self.message, self.ok, self.requests, self.calls = base, message, ok, [], []

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        if argv[:2] == ["schtasks", "/query"]:
            return 0, ""
        req = json.loads((self.base / "request.json").read_text(encoding="utf-8"))
        self.requests.append(req)
        (self.base / "result.json").write_text(
            json.dumps({"id": req["id"], "ok": self.ok, "message": self.message, "hidden": []}), encoding="utf-8")
        return 0, ""


def manager(tmp_path, system, cfg=None):
    return HidHideManager(cfg or AppConfig(), runner=system, elevated=False, platform="win32",
                          exe=r"C:\JC2L\JoyCon2Link.exe", base=tmp_path / "state", saved=tmp_path / "s.json",
                          cli=True, sleep=lambda s: None)


def test_manager_release_vendor_sends_only_that_product(tmp_path):
    system = FakeSystem(tmp_path / "state")
    m = manager(tmp_path, system)
    assert m.release_vendor(PRODUCT_LEFT)
    assert system.requests[0]["action"] == "release_vendor" and system.requests[0]["products"] == [PRODUCT_LEFT]


def test_manager_release_needs_hiding_on_and_flags_an_old_helper(tmp_path):
    cfg = AppConfig()
    cfg.hide_joycons = False
    system = FakeSystem(tmp_path / "state")
    m = manager(tmp_path, system, cfg)
    assert not m.release_vendor(PRODUCT_LEFT) and system.requests == []
    old = FakeSystem(tmp_path / "state", message="unknown action release_vendor", ok=False)
    m = manager(tmp_path, old)
    assert not m.release_vendor(PRODUCT_RIGHT)
    assert m.update_needed and "helper update needed" in m.vendor_status


def test_helper_release_is_narrow():
    assert "'release_vendor'" in HELPER_PS1
    assert "MI_01" in HELPER_PS1 and "VID_057E" in HELPER_PS1
    assert "@(0x2066, 0x2067, 0x2069, 0x2073)" in HELPER_PS1
    assert "/restart-device" in HELPER_PS1
    release = HELPER_PS1.split("'release_vendor'")[1].split("default {")[0]
    assert "--dev-hide" not in release and "disable" not in release.lower() and "remove" not in release.lower()


def test_settings_text_mentions_usb_status_and_update():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QWidget

    from joycon2link.ui.gui import SettingsPage

    class Owner(QWidget):
        def apply_layout_hotkey(self):
            pass

        def _close_settings(self):
            pass

    class Cloak:
        status = "hidden from other apps (2 Joy-Con node(s); startup)"
        update_needed = True
        vendor_status = "helper update needed (Settings)"

        def set_enabled(self, value):
            pass

    app = QApplication.instance() or QApplication([])
    hub = Hub(AppConfig())
    hub.cloak = Cloak()
    hub.usb_cmd_status = {"left": "open", "right": "held by another app"}
    page = SettingsPage(hub, Owner())
    text = page.hide_status.text()
    assert "setup needed" in text and "left open" in text and "right held by another app" in text
