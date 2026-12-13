"""Read Windows-paired HID pads next to the Bumble radio.

Each physical pad gets its own reader thread. The read blocks inside hidapi
(a timeout in the driver, not a sleep over every device). Output and rumble
go out a second handle on a writer thread so a write cannot stall the read.
hidapi is imported only when the watcher starts. Without it, Joy-Con 2 over
the UB500 still works and the log says HID was skipped.
"""

from __future__ import annotations

import logging
import queue
import threading
import time

from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.input.hid_allow import admit_hid
from joycon2link.input.hid_parse import (
    SWITCH_VID,
    parse_hid,
    switch_init_reports,
)
from joycon2link.input.reconnect import ReconnectMachine
from joycon2link.protocol.ids import Model

log = logging.getLogger(__name__)

# Driver-side wait. An empty timeout return is "no report yet", not a disconnect.
READ_TIMEOUT_MS = 200
ENUM_INTERVAL_S = 1.0
PREVIEW_REPORTS = 4
RATE_LOG_S = 2.0


class HidDevice:
    def __init__(self, path: str, vendor: int, product: int, serial: str, product_name: str) -> None:
        self.path = path
        self.vendor = vendor
        self.product = product
        self.serial = serial
        self.product_name = product_name
        self.descriptor = b""

    @property
    def ident(self) -> str:
        tail = self.serial or self.path
        return f"{self.vendor:04x}:{self.product:04x}:{tail}"


class HidWatcher:
    def __init__(self, cfg: AppConfig, hub: Hub) -> None:
        self.cfg = cfg
        self.hub = hub
        self.machine = ReconnectMachine(cfg.reconnect_initial_s, cfg.reconnect_max_s)
        self.writes: list[tuple[str, bytes]] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._opened: dict[str, object] = {}
        self._inited: set[str] = set()
        self.skipped: list[str] = []
        self._skip_noted: set[str] = set()
        self._readers: dict[str, threading.Thread] = {}
        self._reader_stops: dict[str, threading.Event] = {}
        self._preview: dict[str, int] = {}
        self._rate: dict[str, tuple[float, int]] = {}
        self._cloak_tried: set[str] = set()
        self._blocking_logged = False
        self._gates: dict[str, object] = {}
        self._switch_setup: set[str] = set()
        self._open_failed: set[str] = set()

    def start(self) -> None:
        if not self.cfg.hid_enable:
            self.hub.note("Windows HID pads are disabled in settings.")
            return
        try:
            import hid  # noqa: F401
        except Exception as exc:
            self.hub.note(f"HID pads skipped (hidapi not available: {exc}).")
            return
        self._thread = threading.Thread(target=self._loop, name="joycon2link-hid", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        for ident in list(self._reader_stops):
            self._stop_reader(ident)
        for device in list(self._opened.values()):
            try:
                close = getattr(device, "close", None)
                if close:
                    close()
            except Exception:
                pass
        self._opened.clear()

    def poll_once(self, found: list[HidDevice], read, write=None) -> None:
        """One pass. `read(path)` returns a report or None when the handle died.

        `write(path, payload)` is used for Switch init. Tests pass both.
        """

        now = time.monotonic()
        self._write = write
        present: dict[str, HidDevice] = {}
        for device in found:
            if device.vendor == 0x057E and device.product in (0x2066, 0x2067):
                continue  # GripWatcher owns USB Joy-Con 2, never send Switch 1 setup
            allowed, reason = admit_hid(
                device.vendor,
                device.product,
                device.path,
                extra=self.cfg.hid_allow,
                already_open=len(present),
            )
            if not allowed:
                self._skip(device, reason)
                continue
            present[device.ident] = device
        for ident in list(self.machine.devices):
            if ident not in present and self.machine.state(ident) == "online":
                self._note_hid_drop(ident, now, "left the bus")
        for ident in self.machine.due(now):
            device = present.get(ident)
            if device is None:
                self.machine.note_failed(ident, now)
                self.hub.note(f"HID reconnect {ident}: absent, {self.machine.state(ident)}")
                log.info("HID reconnect %s: absent, %s", ident, self.machine.state(ident))
                continue
            self.hub.note(f"HID reconnect {device.ident}: opening")
            log.info("HID reconnect %s: opening after backoff", device.ident)
            self._open_and_init(device, write)
        for device in present.values():
            link = self.machine.devices.get(device.ident)
            if link is None:
                self.machine.remember(device.ident)
                self.hub.note(f"HID reconnect {device.ident}: first open")
                self._open_and_init(device, write)
            elif link.phase == "waiting":
                # The pad is already back. Waiting out the backoff is what left
                # a card sitting on "reconnecting (1)" after Bluetooth returned.
                self.hub.note(f"HID reconnect {device.ident}: present, opening now")
                log.info("HID reconnect %s: present during backoff, opening", device.ident)
                self._open_and_init(device, write)
            elif link.phase not in {"online", "connecting"}:
                continue
            report = read(device.path)
            if report is None:
                if self.machine.devices[device.ident].phase == "online":
                    self._note_hid_drop(device.ident, now, "read ended")
                continue
            self._ingest(device, bytes(report))

    def _note_hid_drop(self, ident: str, now: float, reason: str) -> None:
        self.machine.note_drop(ident, now)
        state = self.machine.state(ident)
        self._inited.discard(ident)
        self._switch_setup.discard(ident)
        self._gates.pop(ident, None)
        self._cloak_tried.discard(ident)
        self.hub.detach(ident, state)
        self.hub.note(f"HID reconnect {ident}: {reason}, {state}")
        log.info("HID reconnect %s: %s, %s", ident, reason, state)

    def _skip(self, device: HidDevice, reason: str) -> None:
        self.skipped.append(f"{device.ident}: {reason}")
        if device.ident in self._skip_noted:
            return
        self._skip_noted.add(device.ident)
        log.warning("HID skipped %s (%s): %s", device.ident, device.path, reason)
        self.hub.note(f"HID skipped {device.ident}: {reason}")

    def _open_and_init(self, device: HidDevice, write) -> None:
        self.machine.note_online(device.ident)
        self._open_failed.discard(device.ident)
        self.hub.note(f"HID reconnect {device.ident}: handle open")
        log.info("HID reconnect %s: handle open", device.ident)
        if device.ident in self._inited:
            self.machine.note_init(device.ident)
            return
        # Nintendo init bytes are the wrong protocol on a PDP or other
        # third-party pad, and writing them on the read handle adds lag.
        if device.vendor == SWITCH_VID:
            led = self.hub.led_mask_for(device.ident) if device.ident in self.hub.controllers else 0x01
            for payload in switch_init_reports(led):
                self.writes.append((device.path, payload))
                if write is not None:
                    try:
                        write(device.path, payload)
                    except Exception as exc:
                        self.hub.note(f"HID init write failed: {exc}")
        self._inited.add(device.ident)
        self.machine.note_init(device.ident)
        self.hub.note(f"HID {device.product_name or device.ident} online")

    def _ingest(self, device: HidDevice, report: bytes) -> None:
        if not report:
            return
        self._note_raw(device, report)
        self.hub.record_hid_bytes(device.ident, report)
        self._maybe_switch_setup(device, report)
        sample = parse_hid(
            report,
            device.vendor,
            device.product,
            deadzone=self.cfg.stick_deadzone,
            descriptor=device.descriptor or None,
        )
        if sample is None:
            return
        sample = self._shape_sticks(device, report, sample)
        model = {
            "left": Model.LEFT,
            "right": Model.RIGHT,
            "pro": Model.PRO,
        }.get(sample.model, Model.PRO)
        motion = None
        if sample.has_imu and sample.accel_g is not None and sample.gyro_dps is not None:
            from joycon2link.protocol.motion import MotionSample

            motion = MotionSample(
                accel_g=sample.accel_g,
                pitch_dps=sample.gyro_dps[0],
                yaw_dps=sample.gyro_dps[1],
                roll_dps=sample.gyro_dps[2],
            )
        self.hub.on_hid_sample(
            device.ident,
            model=model,
            kind=sample.kind,
            buttons=sample.buttons,
            left=sample.left_stick,
            right=sample.right_stick,
            motion=motion,
            battery_mv=None,
            path=device.path,
            triggers=sample.triggers,
            touches=sample.touches,
            vendor=device.vendor,
            product=device.product,
            product_name=device.product_name,
            raw_left=sample.raw_left,
            raw_right=sample.raw_right,
            motion_available=False if sample.no_motion else (True if sample.has_imu else None),
        )
        self.hub.set_link_state(device.ident, "online")
        if device.ident not in self._cloak_tried and self.cfg.hid_cloak.get(device.ident):
            self._cloak_tried.add(device.ident)
            self.hub.set_hid_cloak(device.ident, True)

    def _deadzone_for(self, ident: str) -> float:
        override = getattr(self.cfg, "hid_deadzones", {}).get(ident)
        if override is not None:
            return float(override)
        return float(getattr(self.cfg, "hid_stick_deadzone", 0.08))

    def _gate(self, device: HidDevice):
        from joycon2link.input.switch_proto import StickGate

        gate = self._gates.get(device.ident)
        if gate is None:
            gate = StickGate(deadzone=self._deadzone_for(device.ident))
            self._gates[device.ident] = gate
        gate.deadzone = max(gate.deadzone, self._deadzone_for(device.ident)) if gate.noise_logged else self._deadzone_for(device.ident)
        return gate

    def _maybe_switch_setup(self, device: HidDevice, report: bytes) -> None:
        from joycon2link.input.switch_proto import descriptor_is_switch, is_switch_report, switch_setup_reports

        if not report or not is_switch_report(report):
            return
        if report[0] not in (0x21, 0x3F) and not (
            report[0] in (0x30, 0x31, 0x32, 0x33) and (len(report) >= 49 or descriptor_is_switch(device.descriptor))
        ):
            if device.vendor != 0x057E:
                return
        gate = self._gate(device)
        if report[0] == 0x21:
            message = gate.absorb_reply(report)
            if message:
                log.info("HID %s %s", device.ident, message)
        if device.ident in self._switch_setup:
            return
        self._switch_setup.add(device.ident)
        log.info("HID %s speaks the Switch report protocol; requesting 0x30 and stick calibration", device.ident)
        for payload in switch_setup_reports():
            self.writes.append((device.path, payload))
            writer = getattr(self, "_write", None)
            if writer is not None:
                try:
                    writer(device.path, payload)
                except Exception as exc:
                    self.hub.note(f"HID switch setup write failed: {exc}")

    def _shape_sticks(self, device: HidDevice, report: bytes, sample):
        from joycon2link.input.hid_parse import HidSample

        gate = self._gate(device)
        gate.load_saved(self.cfg.stick_cals.get(device.ident))
        raw_left = raw_right = None
        if report and report[0] in (0x30, 0x31, 0x32, 0x33) and device.ident in self._switch_setup:
            gate.note_imu(report)
            raw_left, raw_right = gate.raw_full(report)
            left, right = gate.full_sticks(report)
        elif report and report[0] == 0x3F and device.ident in self._switch_setup:
            left, right = gate.simple_sticks(report)
        else:
            left, right = sample.left_stick, sample.right_stick
        left, right, note = gate.filter_pair(left, right, buttons_down=bool(sample.buttons))
        if note:
            level = log.warning if "calibration error" in note else log.info
            level("HID %s %s", device.ident, note)
        return HidSample(
            sample.kind,
            sample.model,
            sample.buttons,
            left,
            right,
            None if gate.no_motion else sample.accel_g,
            None if gate.no_motion else sample.gyro_dps,
            sample.triggers,
            sample.touches,
            raw_left,
            raw_right,
            gate.no_motion,
        )

    def _note_raw(self, device: HidDevice, report: bytes) -> None:
        seen = self._preview.get(device.ident, 0)
        if seen < PREVIEW_REPORTS:
            self._preview[device.ident] = seen + 1
            log.info(
                "HID %s report id=0x%02x len=%d %s",
                device.ident,
                report[0],
                len(report),
                report[:24].hex(),
            )
        start, count = self._rate.get(device.ident, (time.monotonic(), 0))
        count += 1
        now = time.monotonic()
        if now - start >= RATE_LOG_S:
            log.info("HID %s %.1f Hz", device.ident, count / (now - start))
            self._rate[device.ident] = (now, 0)
        else:
            self._rate[device.ident] = (start, count)

    def read_report(self, handle) -> bytes:
        """Blocking read. Falls back only if this hidapi build has no timeout."""

        try:
            data = handle.read(128, READ_TIMEOUT_MS)
        except TypeError:
            if not self._blocking_logged:
                self._blocking_logged = True
                log.info("hidapi read has no timeout; this pad waits inside a short retry")
            handle.set_nonblocking(True)
            data = handle.read(128)
            if not data:
                time.sleep(0.002)
        if not data:
            return b""
        return bytes(data)

    def _loop(self) -> None:
        import hid

        while not self._stop.is_set():
            try:
                self._supervise(hid)
            except Exception as exc:
                log.exception("HID enumerate failed")
                self.hub.note(f"HID enumerate failed: {exc}")
            self._stop.wait(ENUM_INTERVAL_S)

    def _supervise(self, hidmod) -> None:
        found: list[HidDevice] = []
        for info in hidmod.enumerate():
            found.append(
                HidDevice(
                    path=_path(info.get("path")),
                    vendor=int(info.get("vendor_id") or 0),
                    product=int(info.get("product_id") or 0),
                    serial=str(info.get("serial_number") or ""),
                    product_name=str(info.get("product_string") or ""),
                )
            )
        present: dict[str, HidDevice] = {}
        for device in found:
            if device.vendor == 0x057E and device.product in (0x2066, 0x2067):
                continue  # GripWatcher owns USB Joy-Con 2, never send Switch 1 setup
            allowed, reason = admit_hid(
                device.vendor,
                device.product,
                device.path,
                extra=self.cfg.hid_allow,
                already_open=len(present),
            )
            if not allowed:
                self._skip(device, reason)
                continue
            present[device.ident] = device
        now = time.monotonic()
        for ident, thread in list(self._readers.items()):
            if ident not in present or not thread.is_alive():
                self._stop_reader(ident)
                if self.machine.state(ident) == "online":
                    reason = "reader stopped" if ident in present else "left the bus"
                    self._note_hid_drop(ident, now, reason)
                elif ident not in present and ident in self.machine.devices:
                    log.info("HID reconnect %s: still absent (%s)", ident, self.machine.state(ident))
        for device in present.values():
            thread = self._readers.get(device.ident)
            if thread is not None and thread.is_alive():
                continue
            link = self.machine.devices.get(device.ident)
            # A pad that failed to open keeps its backoff. A pad that dropped
            # while it was working opens again at once.
            if device.ident in self._open_failed and link is not None and now < link.next_try:
                continue
            self.hub.note(f"HID reconnect {device.ident}: opening")
            log.info("HID reconnect %s: opening", device.ident)
            self._start_reader(device, hidmod)

    def _start_reader(self, device: HidDevice, hidmod) -> None:
        stop = threading.Event()
        self._reader_stops[device.ident] = stop
        thread = threading.Thread(
            target=self._read_loop,
            args=(device, hidmod, stop),
            name=f"hid-{device.product:04x}",
            daemon=True,
        )
        self._readers[device.ident] = thread
        thread.start()

    def _stop_reader(self, ident: str) -> None:
        stop = self._reader_stops.pop(ident, None)
        if stop is not None:
            stop.set()
        self._readers.pop(ident, None)

    def _read_loop(self, device: HidDevice, hidmod, stop: threading.Event) -> None:
        path = device.path.encode("utf-8") if isinstance(device.path, str) else device.path
        reader = hidmod.device()
        writer = None
        try:
            reader.open_path(path)
            try:
                reader.set_nonblocking(False)
            except Exception:
                pass
            device.descriptor = _descriptor(reader)
            if device.descriptor:
                log.info("HID %s report descriptor %d bytes", device.ident, len(device.descriptor))
            try:
                writer = hidmod.device()
                writer.open_path(path)
            except Exception:
                writer = None
                log.info("HID %s output shares no second handle; writes run between reads", device.ident)
            outgoing: queue.Queue[bytes] = queue.Queue()
            writer_stop = threading.Event()
            if writer is not None:
                threading.Thread(
                    target=_drain_writes,
                    args=(device.ident, writer, outgoing, writer_stop),
                    name=f"hid-out-{device.product:04x}",
                    daemon=True,
                ).start()
            self.machine.remember(device.ident)
            self._write = lambda _path, payload: outgoing.put(payload)
            self._open_and_init(device, self._write)
            while not stop.is_set() and not self._stop.is_set():
                if writer is None:
                    _drain_nowait(reader, outgoing)
                try:
                    report = self.read_report(reader)
                except Exception:
                    log.info("HID read ended for %s", device.ident)
                    break
                if report:
                    self._ingest(device, report)
        except Exception as exc:
            log.info("HID reconnect %s: open failed: %s", device.ident, exc)
            self.hub.note(f"HID reconnect {device.ident}: open failed: {exc}")
            self._open_failed.add(device.ident)
            self.machine.note_failed(device.ident, time.monotonic())
            self.hub.set_link_state(device.ident, self.machine.state(device.ident))
        finally:
            if writer is not None:
                writer_stop.set()
                close = getattr(writer, "close", None)
                if close:
                    close()
            close = getattr(reader, "close", None)
            if close:
                close()


def _descriptor(handle) -> bytes:
    getter = getattr(handle, "get_report_descriptor", None)
    if not callable(getter):
        return b""
    try:
        data = getter()
    except Exception:
        return b""
    return bytes(data or b"")


def _drain_writes(ident: str, handle, outgoing: queue.Queue, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            payload = outgoing.get(timeout=0.2)
        except queue.Empty:
            continue
        try:
            handle.write(bytes(payload))
        except Exception as exc:
            log.info("HID write failed %s: %s", ident, exc)


def _drain_nowait(handle, outgoing: queue.Queue) -> None:
    while True:
        try:
            payload = outgoing.get_nowait()
        except queue.Empty:
            return
        try:
            handle.write(bytes(payload))
        except Exception:
            return


def _path(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value or "")
