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
SWITCH_SLOW_S = 30.0      # after SWITCH_TRIES quick tries, keep trying at this pace
LED_TICK_S = 0.25
LED_RETRY_S = (4.0, 10.0, 30.0)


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
        from joycon2link.input.grip_cmd import GripBulk

        # Keeps each docked hand's vendor interface open: select-0x05 and the
        # player LEDs go over it, and nobody else can take it while we hold it.
        self.bulk = GripBulk(release=self._release_vendor)
        self.bulk_thread = threading.Thread(target=self._bulk_loop, daemon=True, name="Grip bulk")
        self._led_want = {}
        self._led_fail = {}
        self._led_next = {}
        self._said = {}
        self._setup_runs = None

    def start(self):
        self.thread.start()
        self.bulk_thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(2)
        if self.bulk_thread.is_alive():
            self.bulk_thread.join(2)
        self.bulk.close_all()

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
            self.bulk.close(side)
            self.bulk.reset_release(side)
            self._led_want.pop(side, None)
            self._led_fail.pop(side, None)
            self._led_next.pop(side, None)
            self._said.pop(side, None)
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
        pace = SWITCH_RETRY_S if state[0] < SWITCH_TRIES else SWITCH_SLOW_S
        if now - started < SWITCH_AFTER_S or now - state[1] < pace:
            return
        state[0] += 1
        state[1] = now
        threading.Thread(target=self._run_switch, args=(side, state[0]), daemon=True,
                         name="USB cmd " + side.value).start()

    def _run_switch(self, side, attempt):
        select = self.select_common or self.bulk.select_common
        try:
            result = select(side)
        except Exception as exc:
            result = "failed (%s)" % exc
        log.info("USB %s: ask for report 0x05 (try %d): %s", side.value, attempt, result)

    # ---- vendor interface: held open, player LEDs ---------------------------
    def _release_vendor(self, side):
        cloak = getattr(self.hub, "cloak", None)
        release = getattr(cloak, "release_vendor", None)
        if release is None:
            return False
        return bool(release(PRODUCT_LEFT if side is Model.LEFT else PRODUCT_RIGHT))

    def _say(self, side, text):
        if self._said.get(side) != text:
            self._said[side] = text
            log.info("USB %s: %s", side.value, text)

    def _bulk_loop(self):
        while not self.stop_event.wait(LED_TICK_S):
            runs = getattr(getattr(self.hub, "cloak", None), "setup_runs", None)
            if runs is not None:
                if self._setup_runs is not None and runs != self._setup_runs:
                    log.info("Hiding setup finished; USB vendor interface release will be tried again")
                    self.bulk.reset_release()
                    self._led_next.clear()
                    self._led_fail.clear()
                self._setup_runs = runs
            for side in list(self.present):
                try:
                    self._service(side)
                except Exception:
                    log.exception("Grip bulk %s", side.value)
            self._publish_status()

    def _publish_status(self):
        self.hub.usb_cmd_status = {side.value: self.bulk.status.get(side, "") for side in self.present}

    def _service(self, side):
        now = time.monotonic()
        addr = "USB-" + side.value
        for kind, payload in self.hub.drain_feedback(addr):
            if kind == "led":
                self._led_want[side] = int(payload) & 0x0F
        if now < self._led_next.get(side, 0.0):
            return
        if not self.bulk.is_open(side):
            ok, text = self.bulk.open(side)
            if not ok:
                self._schedule_retry(side, now)
                self._say(side, "vendor interface not available, so no player LEDs or 0x05 request yet: " + text)
                return
            self._led_fail.pop(side, None)
            self._say(side, "vendor interface open (held while docked)")
        if side in self.bulk.fresh and side not in self.bulk.init_sent:
            # Another program had initialised the hand and was just released: put the
            # hand under JoyCon2Link's own init so 0x05 (motion) keeps flowing.
            result = self.bulk.init_hand(side)
            if result.startswith("sent"):
                log.info("USB %s: initialised over USB by JoyCon2Link (%s)", side.value, result)
            else:
                self._schedule_retry(side, now)
                self._say(side, "USB init not sent: " + result)
                return
        want = self._led_want.get(side)
        if want is None and addr in self.hub.controllers:
            want = self.hub.led_mask_for(addr)
            self._led_want[side] = want
        if want is None or self.bulk.led_sent.get(side) == want:
            return
        result = self.bulk.set_led(side, want)
        if result == "LED set":
            self._led_fail.pop(side, None)
            self._say(side, "player LED set to 0x%02x over USB" % want)
        else:
            self._schedule_retry(side, now)
            self._say(side, "player LED not set: " + result)

    def _schedule_retry(self, side, now):
        tries = self._led_fail.get(side, 0)
        self._led_fail[side] = tries + 1
        self._led_next[side] = now + LED_RETRY_S[min(tries, len(LED_RETRY_S) - 1)]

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
