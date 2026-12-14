"""Best-effort USB bulk commands for a Joy-Con 2 hand seated in the grip.

Each hand is a composite USB device. Interface 0 is HID (input reports) and
interface 1 is a vendor interface (bulk OUT 0x02, bulk IN 0x82) where the
controller takes the same commands as over Bluetooth with transport byte 0x00.

Another program (for example Steam Input) may hold interface 1. WinUSB lets
one process open it, so this can fail with an access error. That is reported
and is never fatal: the HID reader still decodes the default 0x07/0x08 report.
Command 0x15 (pairing) is never sent.
"""

from __future__ import annotations

import logging
import threading
import time

from joycon2link.protocol.ids import NINTENDO_VENDOR_ID, PRODUCT_LEFT, PRODUCT_RIGHT, Model

log = logging.getLogger(__name__)

BULK_INTERFACE = 1
BULK_OUT = 0x02
BULK_IN = 0x82
_PRODUCT = {Model.LEFT: PRODUCT_LEFT, Model.RIGHT: PRODUCT_RIGHT}


def _usb(sub_cmd: int, command: int, data: bytes) -> bytes:
    return bytes([command, 0x91, 0x00, sub_cmd, 0x00, len(data), 0x00, 0x00]) + data


def select_common_report() -> bytes:
    """Command 0x03 sub 0x0A: stream input report 0x05."""
    return _usb(0x0A, 0x03, bytes([0x05, 0, 0, 0]))


def feature_commands() -> list[bytes]:
    """The same feature select and enable JoyCon2Link sends over Bluetooth."""
    return [_usb(0x02, 0x0C, bytes([0xFF, 0, 0, 0])), _usb(0x04, 0x0C, bytes([0xFF, 0, 0, 0]))]


def command_list() -> list[bytes]:
    commands = [select_common_report(), *feature_commands()]
    for item in commands:
        if item[0] == 0x15:
            raise RuntimeError("refusing to send pairing command 0x15")
    return commands


def select_common(model: Model, usb_module=None, gap_s: float = 0.2) -> str:
    """Ask one hand to stream report 0x05. Returns a short status for the log."""

    try:
        if usb_module is None:
            from bumble.transport.usb import load_libusb

            load_libusb()
            import usb1 as usb_module
    except Exception as exc:
        return f"libusb unavailable ({exc})"
    try:
        with usb_module.USBContext() as context:
            for device in context.getDeviceList(skip_on_error=True):
                if (device.getVendorID() != NINTENDO_VENDOR_ID
                        or device.getProductID() != _PRODUCT[model]):
                    continue
                try:
                    handle = device.open()
                except Exception as exc:
                    return f"vendor interface busy or not openable ({exc})"
                with handle:
                    handle.claimInterface(BULK_INTERFACE)
                    try:
                        for payload in command_list():
                            handle.bulkWrite(BULK_OUT, payload, 500)
                            time.sleep(gap_s)
                    finally:
                        handle.releaseInterface(BULK_INTERFACE)
                return "sent select-0x05 and feature enable"
    except Exception as exc:
        return f"failed ({exc})"
    return "device not found"


def start_output() -> bytes:
    """Command 0x03 sub 0x0D, the last step of the reference USB init sequence."""
    return bytes([0x03, 0x91, 0x00, 0x0D, 0x00, 0x08, 0x00, 0x00, 0x01, 0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF])


def led_command(mask: int) -> bytes:
    """Command 0x09 sub 0x07: player LEDs, same payload as over Bluetooth, USB transport byte."""
    return _usb(0x07, 0x09, bytes([mask & 0x0F, 0, 0, 0, 0, 0, 0, 0]))


def _is_access(exc: BaseException) -> bool:
    text = str(exc).upper()
    return "ACCESS" in text or "BUSY" in text


class GripBulk:
    """Keeps each hand's vendor interface open for as long as the hand is docked.

    The vendor interface (MI_01, WinUSB) can be opened by one program at a
    time. Steam and any SDL based program (Lichii included) grab it the moment
    they see a hand, and then nobody else can send the hand a command: no
    select-0x05, no player LEDs. JoyCon2Link therefore opens it as soon as the
    hand shows up and keeps it, which also stops the others from initialising
    the hand behind its back. When another program already holds it, the
    elevated helper may restart just that interface (release), after which the
    link is opened straight away.
    """

    RELEASE_COOLDOWN_S = 60.0
    RELEASE_MAX = 3
    # The helper could not even try (old helper, helper error, no answer): that is not a
    # spent attempt. Ask again soon, so a re-run setup takes effect within seconds.
    RELEASE_RETRY_S = 3.0
    REOPEN_POLLS = 40
    REOPEN_POLL_S = 0.05

    def __init__(self, usb_module=None, gap_s: float = 0.2, release=None,
                 clock=time.monotonic, sleep=time.sleep):
        self._module = usb_module
        self.gap_s = gap_s
        self.release = release            # callable(Model) -> bool, may restart the interface
        self.clock = clock
        self.sleep = sleep
        self._lock = threading.RLock()
        self._context = None
        self._links: dict[Model, object] = {}
        self.led_sent: dict[Model, int] = {}
        self.status: dict[Model, str] = {}
        self._select_calls: dict[Model, int] = {}
        self._released_at: dict[Model, float] = {}
        self._released_n: dict[Model, int] = {}
        self._release_wait: dict[Model, float] = {}
        self.fresh: set[Model] = set()          # links opened after another program was released
        self.init_sent: set[Model] = set()
        self.on_release_result = None           # optional callable() -> release outcome text

    # ---- libusb ---------------------------------------------------------
    def _usb(self):
        if self._module is None:
            from bumble.transport.usb import load_libusb

            load_libusb()
            import usb1

            self._module = usb1
        return self._module

    def _ctx(self):
        if self._context is None:
            self._context = self._usb().USBContext()
            enter = getattr(self._context, "open", None)
            if callable(enter):
                enter()
        return self._context

    def is_open(self, side: Model) -> bool:
        return side in self._links

    def _find(self, side: Model):
        for device in self._ctx().getDeviceList(skip_on_error=True):
            if device.getVendorID() == NINTENDO_VENDOR_ID and device.getProductID() == _PRODUCT[side]:
                return device
        return None

    def _try_open(self, side: Model):
        device = self._find(side)
        if device is None:
            raise LookupError("device not found")
        handle = device.open()
        try:
            handle.claimInterface(BULK_INTERFACE)
        except Exception:
            try:
                handle.close()
            except Exception:
                pass
            raise
        return handle

    def open(self, side: Model) -> tuple[bool, str]:
        """Open and keep the vendor interface. Returns (ok, short status)."""
        with self._lock:
            if side in self._links:
                return True, "open"
            try:
                handle = self._try_open(side)
            except LookupError:
                self.status[side] = "device not found"
                return False, "device not found"
            except Exception as exc:
                if not _is_access(exc):
                    self.status[side] = f"not openable ({exc})"
                    return False, self.status[side]
                handle = self._after_busy(side, exc)
                if handle is None:
                    self.status[side] = f"held by another app ({exc})"
                    return False, self.status[side]
            self._links[side] = handle
            self.led_sent.pop(side, None)
            self.init_sent.discard(side)
            self.status[side] = "open"
            return True, "open"

    def reset_release(self, side: Model | None = None) -> None:
        """Forget release attempts (hand re-docked, or setup was re-run)."""
        with self._lock:
            sides = list(self._released_at) + list(self._released_n) if side is None else [side]
            for s in set(sides):
                self._released_at.pop(s, None)
                self._released_n.pop(s, None)
                self._release_wait.pop(s, None)

    def _after_busy(self, side: Model, exc: BaseException):
        """Another program holds the interface: maybe ask the helper to release it."""
        release = self.release
        now = self.clock()
        if (release is None or self._released_n.get(side, 0) >= self.RELEASE_MAX
                or now - self._released_at.get(side, -1e9) < self._release_wait.get(side, self.RELEASE_COOLDOWN_S)):
            return None
        self._released_at[side] = now
        log.info("USB %s: vendor interface held by another app; asking the helper to release it", side.value)
        try:
            released = bool(release(side))
        except Exception:
            log.exception("USB %s: release request failed", side.value)
            released = False
        if released:
            self._released_n[side] = self._released_n.get(side, 0) + 1
            self._release_wait[side] = self.RELEASE_COOLDOWN_S
        else:
            # Nothing was restarted: do not spend one of the attempts, retry soon.
            self._release_wait[side] = self.RELEASE_RETRY_S
            return None
        for _ in range(self.REOPEN_POLLS):
            self.sleep(self.REOPEN_POLL_S)
            try:
                handle = self._try_open(side)
                self.fresh.add(side)
                return handle
            except Exception:
                continue
        log.info("USB %s: released, but the vendor interface did not open within %.0f s", side.value,
                 self.REOPEN_POLLS * self.REOPEN_POLL_S)
        return None

    def close(self, side: Model) -> None:
        with self._lock:
            handle = self._links.pop(side, None)
            self.led_sent.pop(side, None)
            self._select_calls.pop(side, None)
            self.fresh.discard(side)
            self.init_sent.discard(side)
            if handle is not None:
                for step in (lambda: handle.releaseInterface(BULK_INTERFACE), handle.close):
                    try:
                        step()
                    except Exception:
                        pass

    def close_all(self) -> None:
        with self._lock:
            for side in list(self._links):
                self.close(side)
            context, self._context = self._context, None
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass

    # ---- commands -------------------------------------------------------
    def _write(self, side: Model, payloads: list[bytes], gap_s: float | None = None) -> str:
        for item in payloads:
            if item[0] == 0x15:
                raise RuntimeError("refusing to send pairing command 0x15")
        gap = self.gap_s if gap_s is None else gap_s
        handle = self._links[side]
        try:
            for payload in payloads:
                handle.bulkWrite(BULK_OUT, payload, 500)
                try:
                    handle.bulkRead(BULK_IN, 64, 40)
                except Exception:
                    pass
                if gap:
                    self.sleep(gap)
        except Exception as exc:
            self.close(side)
            self.status[side] = f"write failed ({exc})"
            return self.status[side]
        return "sent"

    def select_common(self, side: Model) -> str:
        """Ask one hand to stream report 0x05 (later tries also send start-output)."""
        with self._lock:
            ok, text = self.open(side)
            if not ok:
                return f"vendor interface busy or not openable ({text})"
            calls = self._select_calls.get(side, 0)
            self._select_calls[side] = calls + 1
            payloads = command_list()
            if calls >= 1:
                payloads.append(start_output())
            result = self._write(side, payloads)
            return "sent select-0x05 and feature enable" + (" and start-output" if calls >= 1 else "") if result == "sent" else result

    def init_hand(self, side: Model) -> str:
        """Bring a hand that another program initialised under JoyCon2Link's own control:
        feature select/enable, select report 0x05, start output (the reference USB init)."""
        with self._lock:
            ok, text = self.open(side)
            if not ok:
                return text
            result = self._write(side, [*command_list(), start_output()])
            if result != "sent":
                return result
            self.init_sent.add(side)
            self.fresh.discard(side)
            return "sent select-0x05, feature enable and start-output"

    def set_led(self, side: Model, mask: int) -> str:
        with self._lock:
            ok, text = self.open(side)
            if not ok:
                return text
            result = self._write(side, [led_command(mask)], gap_s=0)
            if result != "sent":
                return result
            self.led_sent[side] = mask & 0x0F
            return "LED set"
