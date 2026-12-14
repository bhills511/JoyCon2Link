"""User-space BLE host.

Hardware-checked path: TP-Link UB500 (RTL8761BU, 2357:0604) on WinUSB with
the rtk driver and firmware/rtl8761bu_fw.bin. Both Joy-Con 2s accept 7.5 ms.
The Archer T2UB (RTL8821CU) moniker is the other board this module can open.
GATT layout and the dongle picker are unit-tested. ViGEm itself is not
exercised here.

What this module does, and does not do:
- It opens one USB device through Bumble with the Realtek driver forced,
  because Bumble 0.0.236 does not list 2357:013c or 0bda:c820.
- It asks for a 7.5 ms connection interval, latency 0, and LE Data Length
  Extension to 251 bytes so a 63-byte report fits in one connection event.
  Bluetooth 4.2 has no 2M PHY; the link stays on 1M.
- It never sends command 0x15, so it does not replace the Switch pairing.
  The controller has to be put into SYNC advertising (empty host address)
  for each connection, including after a drop.
"""

from __future__ import annotations

import asyncio
import logging
import os

from joycon2link.ble.dongles import (
    UsbDev,
    UsbIface,
    choose_dongle,
    describe_devices,
)
from joycon2link.ble.address import guard_key
from joycon2link.ble.usb_shim import install_optional_sco_claim
from joycon2link.config import AppConfig, firmware_dir, reconnect_delay
from joycon2link.hub import Hub
from joycon2link.protocol.advertise import manufacturer_from_ad, parse_manufacturer
from joycon2link.protocol.commands import (
    assert_no_pairing_write,
    enable_grip_buttons,
    player_leds,
    report_rate_descriptor,
    session_writes,
)
from joycon2link.protocol.ids import DESC_REPORT_RATE, CHAR_COMMAND, CHAR_INPUT, Model, vibration_uuid
from joycon2link.protocol.rumble import (
    FULL_AMPLITUDE,
    amplitude_from_byte,
    encode_rumble_packet,
    rumble_steps,
)

# SDL refreshes HD rumble every 12 ms and stops after a beat without a new level.
RUMBLE_INTERVAL_S = 0.012
RUMBLE_REFRESH_S = 0.25
from joycon2link.input.reconnect import SilenceWatch, classify_connect_error

log = logging.getLogger(__name__)


def enumerate_usb() -> list[UsbDev]:
    from bumble.transport.usb import load_libusb

    load_libusb()
    import usb1

    context = usb1.USBContext()
    context.open()
    found: list[UsbDev] = []
    try:
        for index, device in enumerate(context.getDeviceIterator(skip_on_error=True)):
            interfaces: list[UsbIface] = []
            try:
                for configuration in device:
                    for interface in configuration:
                        for setting in interface:
                            interfaces.append(
                                UsbIface(
                                    number=setting.getNumber(),
                                    interface_class=setting.getClass(),
                                    subclass=setting.getSubClass(),
                                    protocol=setting.getProtocol(),
                                )
                            )
                            break
            except usb1.USBError:
                pass
            manufacturer = ""
            product = ""
            try:
                manufacturer = device.getManufacturer() or ""
            except Exception:
                pass
            try:
                product = device.getProduct() or ""
            except Exception:
                pass
            found.append(
                UsbDev(
                    index=index,
                    vendor_id=device.getVendorID(),
                    product_id=device.getProductID(),
                    manufacturer=manufacturer,
                    product=product,
                    interfaces=tuple(interfaces),
                )
            )
            device.close()
    finally:
        context.close()
    return found


class _RejectPairing:
    """Stand-in replaced by a real PairingDelegate inside run_radio.

    Defined here so a test can see that we refuse SMP rather than starting it.
    """

    async def accept(self) -> bool:
        return False


def prepare_firmware_env() -> str:
    path = firmware_dir()
    if path is None:
        raise RuntimeError(
            "rtl8821c_fw.bin was not found next to the program or in ./firmware. "
            "Run: python scripts/download_firmware.py"
        )
    # When this variable is set, Bumble looks only in that directory.
    os.environ["BUMBLE_RTK_FIRMWARE_DIR"] = str(path)
    return str(path)


async def subscribe_command_replies(peer, input_char, on_reply, *, notify_mask: int, per_char_s: float = 0.75) -> int:
    """Subscribe to the command-response channels only, never the input one.

    A subscribe that never answers must not stall the session: the feature and
    LED writes come after this and the pad stays in its pre-init report mode
    until they land.
    """

    best = []
    others = []
    for service in peer.services:
        for characteristic in service.characteristics:
            if characteristic is input_char or not characteristic.properties & notify_mask:
                continue
            handle = getattr(characteristic, "handle", None)
            if handle in (0x001A, 0x001E):
                best.append(characteristic)
            elif handle is None:
                others.append(characteristic)
    subscribed = 0
    for characteristic in (best or others)[:2]:
        try:
            await asyncio.wait_for(peer.subscribe(characteristic, on_reply), timeout=per_char_s)
            subscribed += 1
        except Exception:
            continue
    return subscribed


# Consecutive failed connects before a guard stands down. A controller that is
# switched off otherwise retries forever, and each attempt stalls scanning.
MAX_CONNECT_FAILURES = 12


async def run_link_session(session):
    """Only cancellation of the guard itself should stop reconnecting."""
    try:
        return await session
    except asyncio.CancelledError as exc:
        if asyncio.current_task().cancelling():
            raise
        raise ConnectionError("Bluetooth session cancelled by transport") from exc


def track_guard(guards, busy, address, task):
    """Release ownership on every exit, including cancellation before startup."""
    key = guard_key(address)
    busy[key] = address
    guards[key] = task

    def finished(done):
        if guards.get(key) is done:
            guards.pop(key)
            busy.pop(key, None)
            log.info("%s: connection task ended, listening for wake or SYNC", address)
        if not done.cancelled() and (error := done.exception()) is not None:
            log.error("%s: connection task failed", address, exc_info=error)

    task.add_done_callback(finished)


def release_session(hub, guards, busy, address: str, grace: float = 4.5) -> None:
    """Run on the radio loop and retire only the requested controller's guard."""
    key = guard_key(address)
    task = guards.get(key)

    def finish(done=None):
        if guards.get(key) is not done and key in guards:
            return  # A replacement session owns the address.
        guards.pop(key, None)
        busy.pop(key, None)
        if hub.link_paused(address):
            live = hub.controllers.get(address)
            if live and live.connected:
                hub.detach(address, "Session reset")
            hub.take_link_release(address)
            hub.set_link_state(address, "down")

    if task is None or task.done():
        finish(task)
        return
    task.add_done_callback(finish)

    def cancel_stalled():
        if guards.get(key) is task and hub.link_paused(address) and not task.done():
            task.cancel()

    # Normally the session watcher notices within 250 ms. Give it time for
    # both bounded disconnect attempts. Cancel a hung setup or reconnect too.
    live = hub.controllers.get(address)
    if live and live.connected:
        asyncio.get_running_loop().call_later(grace, cancel_stalled)
    else:
        cancel_stalled()


async def disconnect_link(connection, address: str) -> bool:
    """Connection.disconnect supplies Bumble's required HCI reason."""
    try:
        await asyncio.wait_for(connection.disconnect(), timeout=2.0)
    except Exception as exc:
        log.warning("%s: BLE disconnect not confirmed: %r", address, exc)
        return False
    log.info("%s: BLE disconnect confirmed", address)
    return True


class WakeSpacing:
    """Experiment: separate different pads' link opens, never delay reports."""

    def __init__(self):
        self.last = None
        self.until = 0.0
        self.release = asyncio.Event()

    def opened(self, address, now):
        self.last = guard_key(address)
        self.until = now + 3.25
        self.release = asyncio.Event()
        return self.release

    def ended(self, token):
        if token is not None:
            token.set()
            if token is self.release:
                self.until = 0.0

    async def wait(self, delay, stop):
        tasks = [asyncio.create_task(event.wait()) for event in (self.release, stop)]
        try:
            await asyncio.wait(tasks, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def delay(self, address, now):
        if self.last == guard_key(address):
            return 0.0
        return max(0.0, self.until - now)


class WakeRetries:
    """Only a validated advertisement for a sleeping retry task may interrupt it."""

    def __init__(self):
        self.pending = {}

    def signal(self, owner):
        event = self.pending.get(owner)
        if event is not None:
            event.set()

    async def wait(self, delay):
        owner = asyncio.current_task()
        event = self.pending[owner] = asyncio.Event()
        try:
            return await asyncio.wait_for(event.wait(), delay)
        except asyncio.TimeoutError:
            return False
        finally:
            self.pending.pop(owner, None)


def setup_retry_delay(delay, failed_setup, used_fast_retry):
    if failed_setup and not used_fast_retry:
        return min(delay, 0.25)
    return delay


HCI_COMMAND_DISALLOWED = 0x0C


def is_command_disallowed(exc: BaseException) -> bool:
    """The controller refused LE Create Connection: one is already pending."""
    return (getattr(exc, "error_code", None) == HCI_COMMAND_DISALLOWED
            or "COMMAND_DISALLOWED" in str(exc) or "COMMAND_DISALLOWED" in repr(exc))


async def clear_pending_create(device, address: str) -> bool:
    """Send LE Create Connection Cancel for a create the host no longer tracks.

    Bumble only cancels a create at the controller on its own timeout. A task
    cancelled mid-connect leaves the create pending: every later connect gets
    COMMAND_DISALLOWED, and when the pad next advertises the stale create
    completes into a link the host does not know (AssertionError in
    on_le_connection, then 'no connection for handle'), so the pad stops
    advertising and its direct connects time out.
    """
    try:
        from bumble.hci import HCI_LE_Create_Connection_Cancel_Command

        await asyncio.wait_for(device.send_command(HCI_LE_Create_Connection_Cancel_Command()), 2.0)
        log.info("%s: cleared a stale LE create connection on the radio", address)
        return True
    except Exception as exc:
        log.info("%s: create-connection cancel not accepted: %r", address, exc)
        return False


async def dial_shielded(device, start, address: str):
    """Run one connect_le so that cancelling the caller never orphans the create.

    On cancel: ask the controller to cancel the create, let connect_le finish,
    drop a link that still opened, then re-raise the cancel.
    """
    task = asyncio.ensure_future(start())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if not task.done():
            try:
                if getattr(device, "is_le_connecting", False):
                    await asyncio.wait_for(device.cancel_connection(), 2.0)
                else:
                    await clear_pending_create(device, address)
            except Exception as exc:
                log.info("%s: connect cancel not confirmed: %r", address, exc)
            connection = None
            try:
                connection = await asyncio.wait_for(asyncio.shield(task), 3.0)
            except BaseException:
                pass
            if connection is not None:
                log.info("%s: link opened while cancelling; dropping it", address)
                await disconnect_link(connection, address)
        raise


def plan_usb_hold(guards, guard_models, dialing, live_keys, model):
    """Which reconnect loops of this hand to cancel now and which to let finish.

    Loops inside connect_le are deferred: they stop on their own when the
    attempt returns. Loops with a live session are left to release_link.
    """
    cancel, defer = [], []
    for key, task in guards.items():
        if guard_models.get(key) is not model or task.done() or key in live_keys:
            continue
        (defer if key in dialing else cancel).append(key)
    return cancel, defer


def should_retire(failures: int, limit: int = MAX_CONNECT_FAILURES) -> bool:
    return failures >= max(1, limit)


def dual_interval(active: int, single_ms: float, dual_ms: float) -> float:
    """One dongle cannot hold two 133 Hz links: ease off once a second hand joins."""

    return float(dual_ms) if active >= 1 and dual_ms > 0 else float(single_ms)


def guard_conflict(busy: dict[str, str], address: str) -> str | None:
    """The address form already guarding this controller, if any.

    Bumble hears the same Joy-Con under a public and a random address; both
    must collapse to one guard or two connect loops fight over one radio.
    """

    return busy.get(guard_key(address))


async def run_radio(cfg: AppConfig, hub: Hub, stop: asyncio.Event) -> None:
    from bumble.core import UUID
    from bumble.device import ConnectionParametersPreferences, Device, Peer
    from bumble.hci import (
        HCI_LE_1M_PHY,
        HCI_LE_Write_Suggested_Default_Data_Length_Command,
        Address,
        OwnAddressType,
    )
    from bumble.gatt import Characteristic

    INDICATE = Characteristic.Properties.INDICATE
    NOTIFY = Characteristic.Properties.NOTIFY
    from bumble.pairing import PairingConfig, PairingDelegate
    from bumble.transport import open_transport

    class Reject(PairingDelegate):
        async def accept(self) -> bool:
            hub.note("controller asked for SMP pairing; refused (it would drop the link)")
            return False

    fw = prepare_firmware_env()
    install_optional_sco_claim()
    devices = enumerate_usb()
    hub.note("USB devices:\n" + describe_devices(devices))
    choice = choose_dongle(
        devices,
        "auto" if cfg.backend == "auto" else cfg.dongle_select,
        force_rtk=cfg.force_rtk,
        allow_denied=cfg.allow_denied,
    )
    for note in choice.notes:
        hub.note(note)
    hub.dedicated = True
    hub.set_dongle(f"{choice.device.id_text}  {choice.moniker}")
    hub.note(f"opening {choice.moniker} (firmware {fw})")

    def preferences(interval_ms: float) -> object:
        chosen = ConnectionParametersPreferences()
        chosen.connection_interval_min = interval_ms
        chosen.connection_interval_max = interval_ms
        chosen.max_latency = cfg.latency
        chosen.supervision_timeout = cfg.supervision_timeout_ms
        return chosen

    prefs = preferences(cfg.interval_ms)

    # On Windows WinUSB the dongle often drops the first HCI Reset reply after
    # a previous session closed (it alternates run to run). Reopen and retry.
    transport = None
    device = None
    powered = False
    for attempt in range(1, 7):
        if stop.is_set():
            return
        transport = None
        try:
            transport = await asyncio.wait_for(open_transport(choice.moniker), 5.0)
            device = Device.with_hci(
                "JoyCon2Link", Address("F0:F1:F2:F3:F4:F5"), transport.source, transport.sink,
            )
            await asyncio.wait_for(device.power_on(), 6.0)
            powered = True
            break
        except Exception as exc:
            hub.note(f"radio start attempt {attempt} failed ({type(exc).__name__}); reopening")
            try:
                if transport is not None:
                    await asyncio.wait_for(transport.close(), 2.0)
            except Exception:
                pass
            if attempt == 4:
                from .recovery import request_restart
                if stop.is_set():
                    return
                if not await asyncio.to_thread(request_restart, choice.device.vidpid, devices):
                    break
                hub.note("Windows restarted the dedicated adapter. Reopening it.")
                await asyncio.sleep(2.0)
            await asyncio.sleep(0.5)
    if not powered:
        hub.set_banner("Dedicated adapter did not respond after startup retries. Reconnect it and restart JoyCon2Link.")
        raise RuntimeError("the Bluetooth dongle did not answer after startup retries; replug it")
    hub.note("radio powered on")
    async with transport:
        device.pairing_config_factory = lambda _connection: PairingConfig(
            sc=False,
            mitm=False,
            bonding=False,
            delegate=Reject(),
        )
        try:
            await device.send_sync_command(
                HCI_LE_Write_Suggested_Default_Data_Length_Command(
                    suggested_max_tx_octets=cfg.dle_tx_octets,
                    suggested_max_tx_time=cfg.dle_tx_time_us,
                )
            )
            hub.note(
                f"default data length {cfg.dle_tx_octets} bytes / {cfg.dle_tx_time_us} µs"
            )
        except Exception as exc:
            hub.note(f"default data length was rejected ({exc}). Will retry per link.")

        busy: dict[str, str] = {}  # guard key -> address form that owns the guard
        guards: dict[str, asyncio.Task] = {}  # guard key -> the running connect loop
        adopted: dict[str, float] = {}  # guard key -> when the form last changed

        def quiet_loop_errors(loop, context) -> None:
            """A dead HCI handle surfaces here as an unhandled ConnectionError.
            It is expected noise while a controller is asleep, not a fault."""

            exc = context.get("exception")
            text = str(exc or context.get("message") or "")
            if isinstance(exc, ConnectionError) or "UNKNOWN_CONNECTION_IDENTIFIER" in text.upper():
                log.debug("ignoring radio teardown noise: %s", text)
                return
            loop.default_exception_handler(context)

        asyncio.get_running_loop().set_exception_handler(quiet_loop_errors)
        fails: dict[str, int] = {}
        # Address -> the host it was advertising, so a takeover can be logged and undone.
        console_host: dict[str, str] = {}
        claim_tasks: list[asyncio.Task] = []  # kept alive; none of them blocks a session
        scan_lock = asyncio.Lock()
        spacing = WakeSpacing()
        retries = WakeRetries()
        feedback_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        hub.on_feedback_wake = lambda: loop.call_soon_threadsafe(feedback_event.set)

        async def ensure_scan() -> None:
            if not device.scanning:
                await device.start_scanning(
                    active=True,
                    own_address_type=OwnAddressType.PUBLIC,
                    scanning_phys=(HCI_LE_1M_PHY,),
                    filter_duplicates=False,
                )

        pair_generation = hub.pair_generation
        await ensure_scan()
        hub.note("scanning. Hold SYNC on a Joy-Con until the LED searches.")

        hub.on_link_release = lambda address: loop.call_soon_threadsafe(
            release_session, hub, guards, busy, address
        )
        guard_models: dict[str, Model] = {}
        dialing: set[str] = set()  # guard keys inside connect_le right now

        def hold_model(model: Model) -> None:
            """The USB grip owns this hand: stop its reconnect loops.

            A loop that is mid connect is never cancelled (that orphans the
            controller's create); it stops itself when the attempt returns.
            """
            live_keys = {guard_key(live.address) for live in hub.controllers.values() if live.connected}
            cancel, defer = plan_usb_hold(guards, guard_models, dialing, live_keys, model)
            for key in defer:
                log.info("%s: USB grip owns the hand; stopping after the connect in flight", key)
            for key in cancel:
                log.info("%s: USB grip owns the hand; cancelling its Bluetooth reconnect", key)
                guards[key].cancel()

        hub.on_usb_hold = lambda model: loop.call_soon_threadsafe(hold_model, model)

        def on_advertisement(advertisement) -> None:
            if stop.is_set() or not advertisement.is_connectable:
                return
            payload = manufacturer_from_ad(bytes(advertisement.data_bytes))
            if not payload:
                return
            info = parse_manufacturer(payload)
            if info is None:
                return
            address = str(advertisement.address)
            if hub.usb_blocks_ble(info.model) or hub.link_paused(address) or not hub.idle_reconnect_allowed(
                address, sync=info.sync_advertisement, advertisement=True
            ):
                return
            if info.host_address and info.host_address != b"\x00" * 6:
                console_host[address] = ":".join(
                    f"{byte:02X}" for byte in reversed(info.host_address)
                )
            if cfg.known_addresses and address.lower() not in cfg.known_addresses:
                return
            if cfg.require_sync and not info.sync_advertisement:
                # A Joy-Con this program has already had a session with may
                # advertise without SYNC. Brand-new ones still have to.
                if not any(key in cfg.remembered for key in lookup_keys(address)):
                    return
            key = guard_key(address)
            previous = guards.get(key)
            if previous is None or previous.done():
                busy.pop(key, None)
            owner = guard_conflict(busy, address)
            if owner is not None and owner.casefold() != address.casefold():
                if live_session(address) is not None:
                    return
                # The pad is advertising under a different address form than the
                # guard is trying, so the guard is dialling an address that will
                # not answer. Adopt the form that is actually being heard.
                now = loop.time()
                if now - adopted.get(key, 0.0) < 3.0:
                    return
                adopted[key] = now
                stale = guards.pop(key, None)
                if stale is not None:
                    stale.cancel()
                log.info(
                    "connect %s: advertising; taking over from %s", address, owner
                )
            elif owner is not None:
                retries.signal(previous)
                return
            log.info("%s: connecting from %s advertisement", address,
                     "SYNC" if info.sync_advertisement else "wake")
            track_guard(guards, busy, address, asyncio.create_task(
                _connect_guard(advertisement.address, address, info.model),
                name=f"joycon-{address}",
            ))

        def _release_busy(address: str) -> None:
            key = guard_key(address)
            if guards.get(key) is not asyncio.current_task():
                return
            busy.pop(key, None)
            guards.pop(key, None)

        def live_session(address: str):
            """The connected controller this guard would be duplicating, if any."""

            key = guard_key(address)
            for live in hub.controllers.values():
                if live.connected and guard_key(live.address) == key:
                    return live
            return None

        async def _connect_guard(peer, address: str, model: Model) -> None:
            # Stay on this address while reconnect is on. Joy-Con 2 will only
            # accept the direct connect when it is advertising connectably.
            # This program still never sends pairing command 0x15, so a
            # controller that only wakes for a bonded Switch host still needs
            # SYNC. That limit is the controller firmware, not the backoff.

            attempt = 0
            handed_to_scan = False
            used_fast_retry = False
            guard_models[guard_key(address)] = model
            while not stop.is_set() and not hub.link_paused(address) and not hub.usb_active(model):
                if hub.usb_pending(model) or hub.usb_scan_pending() or hub.usb_settling(model):
                    # Grip just powered the hand over USB. Wait for its first
                    # report instead of racing it for the radio.
                    await asyncio.sleep(.25)
                    continue
                connection = None
                first_report = loop.create_future()
                failed_setup = False
                token = None
                phase = "connecting" if attempt == 0 else f"reconnecting ({attempt})"
                hub.set_link_state(address, phase)
                hub.note(f"reconnect {model.label} {address}: {phase}, direct connect")
                log.info("reconnect %s %s: direct connect attempt %s", model.label, address, attempt)
                live = live_session(address)
                if live is not None and live.address != address:
                    log.info(
                        "reconnect %s %s: already online as %s; this guard stops",
                        model.label, address, live.address,
                    )
                    hub.note(f"{model.label} {address}: already connected as {live.address}")
                    _release_busy(address)
                    return
                if live is not None and attempt:
                    log.info(
                        "reconnect %s %s: session already open; skipping the reconnect",
                        model.label, address,
                    )
                    await asyncio.sleep(1.0)
                    continue
                try:
                    if scan_lock.locked():
                        log.info("reconnect %s %s: waiting for the radio", model.label, address)
                    async with scan_lock:
                        delay = spacing.delay(address, loop.time())
                        if delay:
                            log.info("%s: spacing second connection by %.3f s", address, delay)
                            hub.set_link_state(address, "waiting for first controller")
                            # Keep scanning, so other wake advertisements are still heard.
                            await spacing.wait(delay, stop)
                            if stop.is_set() or hub.link_paused(address):
                                break
                            hub.set_link_state(address, phase)
                        if device.scanning:
                            await device.stop_scanning()
                        try:
                            # Bound each turn on the shared radio. Resume scanning between turns.
                            timeout = connect_budget(attempt, len(guards))
                            active = sum(
                                1
                                for live in hub.controllers.values()
                                if live.connected and live.address != address
                            )
                            interval = dual_interval(active, cfg.interval_ms, cfg.dual_interval_ms)
                            if interval != cfg.interval_ms:
                                log.info(
                                    "reconnect %s %s: %g ms, another controller is already linked",
                                    model.label, address, interval,
                                )
                            dialing.add(guard_key(address))
                            try:
                                connection = await dial_shielded(device, lambda: device.connect_le(
                                    peer,
                                    connection_parameters_preferences={HCI_LE_1M_PHY: preferences(interval)},
                                    own_address_type=OwnAddressType.PUBLIC,
                                    timeout=timeout,
                                ), address)
                            finally:
                                dialing.discard(guard_key(address))
                            token = spacing.opened(address, loop.time())
                        finally:
                            try:
                                await ensure_scan()
                            except Exception as exc:
                                hub.note(f"scan restart failed: {exc}")
                            # Let Bumble finish tearing the failed attempt down
                            # before the next one claims the radio.
                            await asyncio.sleep(0)
                    if hub.usb_blocks_ble(model):
                        log.info("reconnect %s %s: USB grip took the hand during the connect; dropping the link",
                                 model.label, address)
                        spacing.ended(token)
                        await disconnect_link(connection, address)
                        connection = None
                        break
                    hub.set_link_state(address, "waiting for input")
                    hub.note(f"reconnect {model.label} {address}: link open")
                    log.info("reconnect %s %s: link open", model.label, address)
                    try:
                        await run_link_session(_supervise_session(connection, address, model, first_report, token))
                        attempt = 0
                        used_fast_retry = False
                    except Exception:
                        failed_setup = not first_report.done()
                        if not token.is_set():
                            spacing.ended(token)
                            await disconnect_link(connection, address)
                        raise
                    finally:
                        spacing.ended(token)
                    if stop.is_set() or hub.link_paused(address):
                        break
                    hub.set_link_state(address, "reconnecting (0)")
                    hub.note(f"reconnect {model.label} {address}: dropped, direct connect again")
                    log.info("reconnect %s %s: session ended, retrying", model.label, address)
                except asyncio.CancelledError:
                    if connection is not None:
                        spacing.ended(token)
                        await disconnect_link(connection, address)
                    raise
                except Exception as exc:
                    attempt += 1
                    if hub.link_paused(address):
                        break
                    if is_command_disallowed(exc):
                        # A create is stuck on the controller. Clear it instead
                        # of burning the retry budget against it.
                        await clear_pending_create(device, address)
                        if attempt <= 3:
                            attempt -= 1
                    if hub.usb_blocks_ble(model):
                        log.info("reconnect %s %s: USB grip owns the hand; stopping", model.label, address)
                        break
                    if should_retire(attempt):
                        hub.note(
                            f"reconnect {model.label} {address}: {attempt} failed connects; "
                            "standing down until it advertises again"
                        )
                        log.info(
                            "reconnect %s %s: retiring the guard after %d failures",
                            model.label, address, attempt,
                        )
                        hub.set_link_state(address, "waiting for wake or SYNC")
                        _release_busy(address)
                        return
                    kind = classify_connect_error(str(exc))
                    hub.set_link_state(address, f"reconnecting ({attempt})")
                    hub.note(f"reconnect {model.label} {address}: {kind} ({exc})")
                    log.info("reconnect %s %s: %s: %r", model.label, address, kind, exc)
                    if kind == "stale_identifier" and cfg.reconnect and not stop.is_set():
                        hub.note(
                            f"reconnect {model.label} {address}: waiting for SYNC or a connectable advert"
                        )
                        log.info("reconnect %s %s: handing off to the scanner", model.label, address)
                        _release_busy(address)
                        handed_to_scan = True
                        break
                if not cfg.reconnect or stop.is_set():
                    break
                delay = reconnect_delay(attempt, cfg.reconnect_initial_s, cfg.reconnect_max_s)
                delay = setup_retry_delay(delay, failed_setup, used_fast_retry)
                if failed_setup and not used_fast_retry:
                    used_fast_retry = True
                    log.info("%s: setup failed before input, retrying in %.3f s", address, delay)
                hub.note(f"reconnect {model.label} {address}: next try in {delay:g}s")
                if await retries.wait(delay):
                    log.info("%s: fresh advertisement interrupted retry delay", address)
            if not handed_to_scan:
                hub.take_link_release(address)
                _release_busy(address)
                hub.set_link_state(address, "down")
                hub.note(f"reconnect {model.label} {address}: stopped")

        async def _claim_after_setup(
            peer, input_char, command_char, address: str, model: Model, replies: list[bytes], on_reply
        ) -> None:
            """Let the session finish reporting first, then take the bond in the background."""

            try:
                await asyncio.sleep(2.0)
                try:
                    await asyncio.wait_for(
                        subscribe_command_replies(
                            peer, input_char, on_reply, notify_mask=NOTIFY | INDICATE
                        ),
                        timeout=1.5,
                    )
                except Exception as exc:
                    log.info(f"pairing {address}: reply channels unavailable ({exc})")
                await asyncio.wait_for(
                    _claim_pairing(command_char, address, model, replies), timeout=8.0
                )
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                hub.note(f"pairing {address}: timed out; bond left alone")
                log.info(f"pairing {address}: timed out; bond left alone")
            except Exception as exc:
                hub.note(f"pairing {address}: skipped ({exc}); bond left alone")
                log.info(f"pairing {address}: skipped ({exc}); bond left alone")

        async def _claim_pairing(command_char, address: str, model: Model, replies: list[bytes]) -> None:
            """Write this adapter into the controller's bond slot, like a console would."""

            from joycon2link.protocol import pairing

            host = bytes(getattr(device, "public_address", b"") or b"")
            if len(host) != 6:
                hub.note(f"pairing {address}: this adapter has no public address; skipping")
                log.info(f"pairing {address}: this adapter has no public address; skipping")
                return
            loop_now = asyncio.get_running_loop()

            async def wait_for(subcommand: int, timeout: float = 1.5) -> bytes | None:
                deadline = loop_now.time() + timeout
                while loop_now.time() < deadline:
                    for frame in list(replies):
                        if len(frame) >= 4 and frame[0] == pairing.CMD_BLUETOOTH_PAIRING and frame[3] == subcommand:
                            return frame
                    await asyncio.sleep(0.01)
                return None

            ours = pairing.display_address(host)
            if console_host.get(address) == ours and cfg.paired_hosts.get(address) == ours:
                hub.note(f"pairing {address}: already bonded to {ours}, nothing to write")
                log.info(f"pairing {address}: already bonded to {ours}, nothing to write")
                return
            hub.note(f"pairing {address}: claiming the bond as {ours}")
            log.info(f"pairing {address}: claiming the bond as {ours}")
            try:
                await command_char.write_value(pairing.exchange_addresses(host), with_response=False)
                step1 = await wait_for(pairing.SUBCMD_EXCHANGE_ADDRESSES)
                if step1 is None:
                    hub.note(
                        f"pairing {address}: no reply to step 1 ({step1}) — bond left alone. "
                        "The controller only answers this while it is in SYNC advertising."
                    )
                    return
                pad_address = pairing.parse_controller_address(step1)
                if pad_address is not None:
                    hub.note(f"pairing {address}: step 1 ok, controller says {pairing.display_address(pad_address)}")
                    log.info(f"pairing {address}: step 1 ok, controller says {pairing.display_address(pad_address)}")

                await command_char.write_value(pairing.exchange_keys(), with_response=False)
                step2 = await wait_for(pairing.SUBCMD_EXCHANGE_KEYS)
                controller_key = pairing.parse_controller_key(step2) if step2 is not None else None
                if controller_key is None:
                    hub.note(
                        f"pairing {address}: no usable key in step 2 reply "
                        f"({step2.hex() if step2 else 'none'}); not finalising so the bond stays as it was"
                    )
                    return
                ltk = pairing.derive_ltk(controller_key)
                await command_char.write_value(pairing.confirm_ltk(ltk), with_response=False)
                await asyncio.sleep(0.1)
                await command_char.write_value(pairing.finalise(), with_response=False)
                await asyncio.sleep(0.2)
                hub.remember_pairing(
                    address,
                    host=pairing.display_address(host),
                    console=console_host.get(address) or None,
                )
                hub.note(f"pairing {address}: done ({model.label})")
                log.info(f"pairing {address}: done ({model.label})")
            except Exception as exc:
                hub.note(f"pairing {address}: failed, bond left alone: {exc}")
                log.info(f"pairing {address}: failed, bond left alone: {exc}")
                log.info("pairing %s failed: %s", address, exc)

        async def _supervise_session(connection, address: str, model: Model, first_report, token) -> None:
            loop = asyncio.get_running_loop()
            disconnected = loop.create_future()

            def on_drop(reason) -> None:
                spacing.ended(token)
                log.info("%s: Bluetooth disconnect reason %s", address, reason)
                if not disconnected.done():
                    disconnected.set_result(reason)

            connection.on(connection.EVENT_DISCONNECTION, on_drop)
            session = asyncio.create_task(_session(connection, address, model, first_report, disconnected))
            try:
                done, _ = await asyncio.wait(
                    {session, first_report, disconnected},
                    timeout=24.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if session in done:
                    await session
                elif disconnected in done:
                    raise RuntimeError(f"link lost before first input report ({disconnected.result()})")
                elif first_report in done:
                    hub.remember_device(address, model)
                    hub.set_link_state(address, "online")
                    log.info("%s %s: input confirmed", model.label, address)
                    await session
                else:
                    raise TimeoutError("link opened but no input report arrived within 24 seconds")
            finally:
                connection.remove_listener(connection.EVENT_DISCONNECTION, on_drop)
                session.cancel()
                await asyncio.gather(session, return_exceptions=True)

        async def _session(connection, address: str, model: Model, first_report, disconnected) -> None:
            interval_ms = None
            latency = None
            supervision = None
            try:
                await asyncio.wait_for(_tune(connection), 4.0)
                params = connection.parameters
                interval_ms = getattr(params, "connection_interval", None)
                latency = getattr(params, "peripheral_latency", None)
                supervision = getattr(params, "supervision_timeout", None)
            except Exception as exc:
                hub.note(f"{address} link tune failed, continuing: {exc!r}")
            dle = cfg.dle_tx_octets
            try:
                await asyncio.wait_for(
                    connection.set_data_length(cfg.dle_tx_octets, cfg.dle_tx_time_us), 3.0
                )
            except Exception as exc:
                dle = None
                hub.note(f"{address} per-link DLE rejected: {exc!r}")
            peer = Peer(connection)
            attached = False
            reason = "closed"
            feedback_task: asyncio.Task | None = None
            claim_task = silence_task = stop_wait = None
            accepting = True
            watch = SilenceWatch(
                limit_s=cfg.stale_after_s, last=asyncio.get_running_loop().time()
            )
            try:
                try:
                    mtu = await asyncio.wait_for(peer.request_mtu(cfg.mtu), 4.0)
                except Exception as exc:
                    mtu = None
                    hub.note(f"MTU request failed ({exc}); reports may truncate")
                hub.attach(
                    address,
                    model,
                    interval_ms=interval_ms,
                    latency=latency,
                    supervision_ms=supervision,
                    dle_tx_octets=dle,
                    mtu=mtu,
                )
                attached = True
                await asyncio.wait_for(peer.discover_all(), 6.0)
                target_input = UUID(CHAR_INPUT)
                target_command = UUID(CHAR_COMMAND)
                target_vib = UUID(vibration_uuid(model))
                target_rate = UUID(DESC_REPORT_RATE)
                input_char = command_char = vib_char = None
                for service in peer.services:
                    for characteristic in service.characteristics:
                        if characteristic.uuid == target_input:
                            input_char = characteristic
                        elif characteristic.uuid == target_command:
                            command_char = characteristic
                        elif characteristic.uuid == target_vib:
                            vib_char = characteristic
                if input_char is None or command_char is None:
                    raise RuntimeError(
                        "Joy-Con GATT service was not found. The link came up but "
                        "this does not look like a Switch 2 controller."
                    )

                def on_input(value: bytes) -> None:
                    if not accepting:
                        return
                    try:
                        hub.on_report(address, bytes(value))
                        watch.feed(asyncio.get_running_loop().time())
                        if not first_report.done():
                            first_report.set_result(None)
                    except Exception as exc:
                        hub.note(f"report parse failed: {exc}")

                await asyncio.wait_for(peer.subscribe(input_char, on_input), 6.0)
                if cfg.claim_pairing:
                    replies: list[bytes] = []

                    def on_reply(value: bytes) -> None:
                        # Input reports already have their own handler. Only the
                        # short command replies matter here, and never at INFO.
                        frame = bytes(value)
                        if len(frame) >= 4 and frame[0] == 0x15:
                            replies.append(frame)
                            log.debug("%s pairing reply %s", address, frame.hex())

                    # Never awaited here: a subscribe the controller never answers
                    # must not hold up the LED and feature writes, which is what
                    # leaves a pad connected and silent.
                    claim_tasks[:] = [task for task in claim_tasks if not task.done()]
                    claim_tasks.append(
                        asyncio.create_task(
                            _claim_after_setup(
                                peer, input_char, command_char, address, model, replies, on_reply
                            ),
                            name=f"pair-{address}",
                        )
                    )
                    claim_task = claim_tasks[-1]
                rate = input_char.get_descriptor(target_rate)
                if rate is not None:
                    try:
                        await asyncio.wait_for(
                            rate.write_value(report_rate_descriptor(), with_response=True), 3.0
                        )
                    except Exception as exc:
                        hub.note(f"report-rate descriptor write failed (non-fatal): {exc}")
                writes = session_writes(
                    led_mask=hub.led_mask_for(address),
                    rumble_sample=0x03 if cfg.connect_rumble else None,
                )
                for index, payload in enumerate(writes):
                    assert_no_pairing_write(payload)
                    await asyncio.wait_for(
                        command_char.write_value(payload, with_response=False), 3.0
                    )
                    if index == 0:
                        await asyncio.sleep(cfg.feature_gap_s)
                if model in (Model.LEFT, Model.RIGHT):
                    try:
                        await asyncio.wait_for(
                            command_char.write_value(enable_grip_buttons(), with_response=False),
                            3.0,
                        )
                    except Exception as exc:
                        hub.note(f"Charging grip button setup failed (non-fatal): {exc}")
                if vib_char is not None and cfg.connect_rumble:
                    try:
                        await asyncio.wait_for(
                            vib_char.write_value(
                                encode_rumble_packet(0, FULL_AMPLITUDE // 3), with_response=False
                            ),
                            3.0,
                        )
                    except Exception as exc:
                        hub.note(f"vibration characteristic write failed: {exc}")
                if not first_report.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(first_report), 3.0)
                    except asyncio.TimeoutError:
                        raise TimeoutError("no usable input after setup, retrying this hand") from None
                hub.note(f"{model.label} reporting")

                async def pump_feedback() -> None:
                    while True:
                        feedback_event.clear()
                        while True:
                            batch = hub.drain_feedback(address)
                            if not batch:
                                break
                            for kind, payload in batch:
                                try:
                                    if kind == "rumble" and vib_char is not None:
                                        await _play_rumble(vib_char, payload)
                                    elif kind == "grip_enable":
                                        await asyncio.wait_for(
                                            command_char.write_value(enable_grip_buttons(), with_response=False),
                                            3.0,
                                        )
                                    elif kind == "led" and command_char is not None:
                                        led = player_leds(int(payload))  # type: ignore[arg-type]
                                        assert_no_pairing_write(led)
                                        await command_char.write_value(led, with_response=False)
                                except Exception as exc:
                                    hub.note(f"feedback failed: {exc}")
                        await feedback_event.wait()

                feedback_task = asyncio.create_task(pump_feedback())
                silent = asyncio.get_running_loop().create_future()

                async def watch_silence() -> None:
                    while not silent.done():
                        await asyncio.sleep(0.25)
                        if hub.link_paused(address):
                            silent.set_result(None)
                            return
                        if watch.expired(asyncio.get_running_loop().time()):
                            silent.set_result(watch.idle(asyncio.get_running_loop().time()))
                            return

                silence_task = asyncio.create_task(watch_silence())
                stop_wait = asyncio.create_task(stop.wait())
                done, _pending = await asyncio.wait(
                    {disconnected, stop_wait, silent},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                stop_wait.cancel()
                silence_task.cancel()
                if disconnected in done:
                    reason = f"link lost ({disconnected.result()})"
                elif silent in done:
                    idle = silent.result()
                    if idle is None:
                        live = hub.controllers.get(address)
                        reason = "Idle sleep" if live and live.idle_sleeping else "Session reset"
                    else:
                        reason = f"silent for {idle:.0f} s"
                    log.info("%s %s: %s, dropping the link", model.label, address, reason)
                    hub.note(f"{model.label} {address}: {reason}")
                    if not await disconnect_link(connection, address) and not disconnected.done():
                        hub.set_banner(f"{model.label}: Bluetooth disconnect not confirmed. Retrying.")
                        await disconnect_link(connection, address)
                elif stop.is_set():
                    await disconnect_link(connection, address)
            finally:
                accepting = False
                for child in (feedback_task, claim_task, silence_task, stop_wait):
                    if child is not None:
                        child.cancel()
                if attached:
                    hub.detach(address, reason)

        async def _play_rumble(vib_char, kind) -> None:
            counter = 0
            start = asyncio.get_running_loop().time()
            if isinstance(kind, (int, float)):
                # A level must be refreshed: one packet is a sub-10 ms pulse and
                # the actuator falls silent straight after it. SDL re-sends every
                # 12 ms for as long as the amplitude is non-zero.
                amplitude = amplitude_from_byte(int(kind))
                until = start + RUMBLE_REFRESH_S
                while amplitude and asyncio.get_running_loop().time() < until:
                    counter = (counter + 1) & 0x0F
                    await vib_char.write_value(
                        encode_rumble_packet(counter, amplitude), with_response=False
                    )
                    await asyncio.sleep(RUMBLE_INTERVAL_S)
                return
            steps = rumble_steps(str(kind))
            for at, amplitude in steps:
                delay = at - (asyncio.get_running_loop().time() - start)
                if delay > 0:
                    await asyncio.sleep(delay)
                counter = (counter + 1) & 0x0F
                await vib_char.write_value(
                    encode_rumble_packet(counter, amplitude),
                    with_response=False,
                )

        async def _tune(connection) -> None:
            targets = [cfg.interval_ms, *cfg.interval_fallbacks_ms]
            last_error: Exception | None = None
            for ms in targets:
                if ms < 7.5:
                    hub.note(
                        f"not requesting {ms} ms; 7.5 ms is the Bluetooth minimum "
                        "on this 4.2 dongle"
                    )
                    continue
                try:
                    await connection.update_parameters(
                        ms,
                        ms,
                        cfg.latency,
                        float(cfg.supervision_timeout_ms),
                    )
                    got = connection.parameters.connection_interval
                    hub.note(f"negotiated connection interval {got} ms (asked {ms})")
                    return
                except Exception as exc:
                    last_error = exc
                    hub.note(f"interval {ms} ms was rejected: {exc}")
            if last_error is not None:
                raise last_error

        device.on(device.EVENT_ADVERTISEMENT, on_advertisement)
        from bumble.hci import Address

        from joycon2link.ble.address import guard_key, lookup_keys, remembered_peers

        def spawn_remembered(only: Model | None = None) -> None:
            peers, skipped = remembered_peers(dict(cfg.remembered))
            if only is None:
                for note in skipped:
                    hub.note(f"skipping remembered entry ({note})")
            known = {key for item in cfg.known_addresses for key in lookup_keys(item)}
            for mac, kind, model_name in peers:
                if known and not known.intersection(lookup_keys(mac)):
                    continue
                if guard_key(mac) in busy:
                    continue
                try:
                    remembered_model = Model(model_name)
                    if only is not None and remembered_model is not only:
                        continue
                    address_type = (
                        Address.PUBLIC_DEVICE_ADDRESS
                        if kind == "public"
                        else Address.RANDOM_DEVICE_ADDRESS
                    )
                    peer = Address(mac, address_type)
                except Exception as exc:
                    hub.note(f"skipping remembered {mac}: {exc}")
                    continue
                label = str(peer)
                hub.note(f"reconnecting remembered {remembered_model.label} {label}")
                hub.set_link_state(label, "reconnecting (0)")
                track_guard(guards, busy, label, asyncio.create_task(
                    _connect_guard(peer, label, remembered_model),
                    name=f"joycon-remembered-{mac}",
                ))

        def search_model(model: Model) -> None:
            """The hand left the USB grip: reconnect to it without waiting for a button."""
            if stop.is_set() or hub.usb_blocks_ble(model):
                return
            log.info("%s: wireless search after USB unplug", model.label)
            spawn_remembered(model)

        hub.on_wireless_search = lambda model: loop.call_soon_threadsafe(search_model, model)
        spawn_remembered()
        try:
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), 1.0)
                except asyncio.TimeoutError:
                    refresh = pair_generation != hub.pair_generation
                    if not scan_lock.locked() and (refresh or not device.scanning):
                        try:
                            async with scan_lock:
                                if refresh:
                                    pair_generation = hub.pair_generation
                                    if device.scanning:
                                        await asyncio.wait_for(device.stop_scanning(), 2.0)
                                await asyncio.wait_for(ensure_scan(), 2.0)
                                if refresh:
                                    log.info("Pair requested: refreshed Bluetooth scan")
                        except Exception as exc:
                            log.warning("Scan recovery failed: %s", exc)
                            hub.set_banner("Scanning stalled. Reconnect the dedicated adapter if this persists.")
        finally:
            hub.on_feedback_wake = None
            hub.on_link_release = None
            hub.on_usb_hold = None
            hub.on_wireless_search = None
            pending = [*guards.values(), *claim_tasks]
            if pending:
                _, remaining = await asyncio.wait(pending, timeout=2.2)
                for task in remaining:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
        try:
            await device.stop_scanning()
        except Exception:
            pass


def connect_budget(attempt: int, guards: int) -> float:
    if guards > 1:
        return 2.5 if attempt else 3.5
    return 4.0 if attempt else 6.0


def format_usb_listing() -> str:
    try:
        devices = enumerate_usb()
    except Exception as exc:
        return f"Could not enumerate USB devices: {exc}"
    return describe_devices(devices)
