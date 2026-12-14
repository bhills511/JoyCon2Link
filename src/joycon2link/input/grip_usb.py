"""Read the two USB HID interfaces presented by a Joy-Con 2 charging grip.

Only claim a hand on receipt of a valid common input report. No USB driver
replacement, pairing writes or legacy Switch 1 initialization.
"""
import logging
import threading
import time

from joycon2link.protocol.ids import Model, PRODUCT_LEFT, PRODUCT_RIGHT, NINTENDO_VENDOR_ID

log = logging.getLogger(__name__)
SIDES = {PRODUCT_LEFT: Model.LEFT, PRODUCT_RIGHT: Model.RIGHT}


def usb_hand(info):
    if (info.get("vendor_id") == NINTENDO_VENDOR_ID and info.get("bus_type") == 1
            and info.get("interface_number") == 0 and info.get("usage_page") == 1
            and info.get("usage") == 5):
        return SIDES.get(info.get("product_id"))


def common(packet):
    if len(packet) == 64 and packet[0] == 5:
        return bytes(packet[1:])


class GripWatcher:
    def __init__(self, hub):
        self.hub = hub
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="Grip USB")
        self.readers = {}
        self.present = set()
        self.silent = set()

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(2)

    def run(self):
        try:
            import hid
        except ImportError:
            return
        while not self.stop_event.is_set():
            if not self.hub.cfg.usb_grip:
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
            self.hub.usb_seen(side, False)
            self.silent.discard(side)
        self.present = set(seen)

    def read(self, hid, side, path):
        addr = "USB-" + side.value
        device = hid.device()
        active = False
        try:
            device.open_path(path)
            last = time.monotonic()
            while self.hub.cfg.usb_grip and not self.stop_event.is_set() and time.monotonic() - last < .65:
                packet = device.read(64, 60)
                payload = common(packet)
                if payload is None:
                    if packet and side not in self.silent and packet[0] != 5:
                        log.info("USB %s: ignoring report id 0x%02x len %d", side.value, packet[0], len(packet))
                        self.silent.add(side)
                    if packet:
                        self.stop_event.wait(.002)
                    continue
                last = time.monotonic()
                self.silent.discard(side)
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
            if not active and side not in self.silent:
                log.info("USB %s: opened but no input report within 0.65 s, will retry", side.value)
                self.silent.add(side)
