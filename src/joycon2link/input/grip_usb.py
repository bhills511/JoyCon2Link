"""Read the two USB HID interfaces presented by a Joy-Con 2 charging grip.

A hand streams either the common report 0x05 (63-byte payload) or Nintendo's
default controller-specific report, 0x07 (left) or 0x08 (right). Which one it
sends depends on whether another program initialised the hand over USB, so both
are accepted: 0x07/0x08 are translated to the common layout (buttons, stick and
power state; no motion). When a hand stays on 0x07/0x08, one best-effort bulk
command asks it for 0x05 (see grip_cmd). Only claim a hand on receipt of a valid
report. No USB driver replacement, pairing writes or legacy Switch 1 init.
"""
import logging
import threading
import time

from joycon2link.protocol.ids import Model, PRODUCT_LEFT, PRODUCT_RIGHT, NINTENDO_VENDOR_ID
from joycon2link.protocol.usb_report import SpecificReport

log = logging.getLogger(__name__)
SIDES = {PRODUCT_LEFT: Model.LEFT, PRODUCT_RIGHT: Model.RIGHT}
SWITCH_AFTER_S = 0.5      # on 0x07/0x08 this long before asking for 0x05
SWITCH_RETRY_S = 6.0
SWITCH_TRIES = 3


def usb_hand(info):
    if (info.get("vendor_id") == NINTENDO_VENDOR_ID and info.get("bus_type") == 1
            and info.get("interface_number") == 0 and info.get("usage_page") == 1
            and info.get("usage") == 5):
        return SIDES.get(info.get("product_id"))


def common(packet):
    if len(packet) == 64 and packet[0] == 5:
        return bytes(packet[1:])


def payload_for(packet, translator):
    """(payload, report id) for a 0x05 or this hand's 0x07/0x08 report, else (None, id)."""

    if not packet:
        return None, None
    payload = common(packet)
    if payload is not None:
        return payload, 5
    return translator.translate(packet), packet[0]


class GripWatcher:
    def __init__(self, hub, select_common=None):
        self.hub = hub
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="Grip USB")
        self.readers = {}
        self.present = set()
        self.silent = set()
        self.mode = {}
        self.select_common = select_common
        self._switch = {}

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(2)

    def run(self):
        try:
            import hid
        except ImportError:
            self.hub.usb_scan_finished()
            return
        while not self.stop_event.is_set():
            if not self.hub.cfg.usb_grip:
                self.hub.usb_scan_finished()
                self.stop_event.wait(.5)
                continue
            try:
                seen = set()
                for info in hid.enumerate(NINTENDO_VENDOR_ID):
                    side = usb_hand(info)
                    if side:
                        seen.add(side)
                    if not side or (side in self.readers and self.readers[side].is_alive()):
                        continue
                    reader = threading.Thread(target=self.read, args=(hid, side, info["path"]),
                                              daemon=True, name="USB " + side.value)
                    self.readers[side] = reader
                    reader.start()
                self.sync_presence(seen)
                self.hub.poll_unplugged()
                self.hub.usb_scan_finished()
            except Exception:
                log.exception("Grip USB discovery")
                self.stop_event.wait(3)
            self.stop_event.wait(.7)
        for reader in self.readers.values():
            reader.join(.5)

    def sync_presence(self, seen):
        for side in seen - self.present:
            log.info("USB %s: HID interface enumerated, waiting for first report", side.value)
            self.hub.usb_seen(side, True)
        for side in self.present - seen:
            log.info("USB %s: HID interface removed", side.value)
            self.silent.discard(side)
            self.mode.pop(side, None)
            self._switch.pop(side, None)
            self.hub.usb_seen(side, False)
        self.present = set(seen)

    def _note_mode(self, side, report_id):
        if self.mode.get(side) == report_id:
            return
        previous = self.mode.get(side)
        self.mode[side] = report_id
        if report_id == 5:
            log.info("USB %s: streaming common report 0x05%s", side.value,
                     "" if previous is None else " (switched from 0x%02x)" % previous)
        else:
            log.info("USB %s: streaming default report 0x%02x; translated, no motion until 0x05",
                     side.value, report_id)

    def _maybe_switch(self, side, started):
        """On the default report for a while: one bulk command asks for 0x05."""

        state = self._switch.setdefault(side, [0, 0.0])
        now = time.monotonic()
        if state[0] >= SWITCH_TRIES or now - started < SWITCH_AFTER_S or now - state[1] < SWITCH_RETRY_S:
            return
        state[0] += 1
        state[1] = now
        threading.Thread(target=self._run_switch, args=(side, state[0]), daemon=True,
                         name="USB cmd " + side.value).start()

    def _run_switch(self, side, attempt):
        select = self.select_common
        if select is None:
            from joycon2link.input.grip_cmd import select_common as select
        try:
            result = select(side)
        except Exception as exc:
            result = "failed (%s)" % exc
        log.info("USB %s: ask for report 0x05 (try %d): %s", side.value, attempt, result)

    def read(self, hid, side, path):
        addr = "USB-" + side.value
        device = hid.device()
        translator = SpecificReport(side)
        active = False
        started = time.monotonic()
        try:
            device.open_path(path)
            last = time.monotonic()
            while self.hub.cfg.usb_grip and not self.stop_event.is_set() and time.monotonic() - last < .65:
                packet = device.read(64, 60)
                payload, report_id = payload_for(packet, translator)
                if payload is None:
                    if packet and side not in self.silent:
                        log.info("USB %s: ignoring report id 0x%02x len %d", side.value, packet[0], len(packet))
                        self.silent.add(side)
                    if packet:
                        self.stop_event.wait(.002)
                    continue
                last = time.monotonic()
                self.silent.discard(side)
                self._note_mode(side, report_id)
                if report_id != 5:
                    self._maybe_switch(side, started)
                if not active:
                    self.hub.attach(addr, side, interval_ms=None, latency=None,
                                    supervision_ms=None, dle_tx_octets=None, mtu=None, source="usb")
                    active = True
                self.hub.on_report(addr, payload)
        except (OSError, ValueError) as exc:
            log.debug("USB %s unavailable: %s", side.value, exc)
        except Exception:
            log.exception("Grip USB %s", side.value)
        finally:
            if active:
                self.hub.detach(addr, "USB disconnected")
            device.close()
            self.mode.pop(side, None)
            if not active and side not in self.silent:
                log.info("USB %s: opened but no input report within 0.65 s, will retry", side.value)
                self.silent.add(side)
