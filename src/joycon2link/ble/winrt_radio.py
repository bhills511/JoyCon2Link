"""Joy-Con 2 over the Windows Bluetooth stack.

Windows 10 does not let an app set the LE connection interval, so this path
cannot ask for 7.5 ms. Input works after a normal Windows pair (hold SYNC,
add the controller in Settings) and is choppier than the dedicated dongle.
No Zadig step, and the PC's normal Bluetooth radio stays on Windows.

The WinRT bindings are the `winrt-*` packages (they ship Python 3.14 wheels).
`winsdk` does not. Helpers below are pure so they can be tested anywhere.
The GATT session is unverified against a live controller.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import time
import sys

from joycon2link.protocol.ids import NINTENDO_COMPANY_ID

import logging

log = logging.getLogger(__name__)


def format_bluetooth_address(value: int) -> str:
    """Windows stores a BLE address as a uint64. Display it as six bytes."""

    return ":".join(f"{(value >> (8 * shift)) & 0xFF:02x}" for shift in range(5, -1, -1))


def address_to_uint64(text: str) -> int:
    parts = text.replace("-", ":").split(":")
    if len(parts) != 6:
        raise ValueError(f"not a Bluetooth address: {text}")
    value = 0
    for part in parts:
        value = (value << 8) | int(part, 16)
    return value


def company_payload(company_id: int, data: bytes) -> bytes | None:
    if company_id != NINTENDO_COMPANY_ID:
        return None
    return bytes(data)


def winrt_available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winrt.windows.devices.bluetooth.advertisement  # noqa: F401
    except Exception:
        return False
    return True


async def run_winrt_radio(cfg, hub, stop) -> None:
    """Subscribe to the common input characteristic. Interval stays at the Windows default."""

    if sys.platform != "win32":
        raise RuntimeError(
            "Windows Bluetooth mode only runs on Windows. On this machine use "
            "--console with a dongle, or the HID-only path."
        )
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEDevice
        from winrt.windows.devices.bluetooth.advertisement import (
            BluetoothLEAdvertisementWatcher,
            BluetoothLEScanningMode,
        )
        from winrt.windows.devices.bluetooth.genericattributeprofile import (
            GattClientCharacteristicConfigurationDescriptorValue,
            GattCommunicationStatus,
        )
        from winrt.windows.storage.streams import DataReader, DataWriter
    except Exception as exc:
        raise RuntimeError(
            "Windows Bluetooth mode needs the winrt packages "
            "(winrt-runtime, winrt-Windows.Foundation, winrt-Windows.Storage.Streams, "
            "winrt-Windows.Devices.Bluetooth, winrt-Windows.Devices.Bluetooth.Advertisement, "
            "winrt-Windows.Devices.Bluetooth.GenericAttributeProfile)."
        ) from exc

    import asyncio

    # The radio runs on its own thread with no COM apartment, and WinRT drops
    # every advertisement event for a watcher created on such a thread. The
    # main thread gets an apartment from Python; a worker thread does not.
    try:
        import winrt._winrt as _winrt

        _winrt.init_apartment(0)  # MTA; measured: without it a worker thread gets no adverts
    except Exception as exc:  # pragma: no cover - depends on the winrt build
        log.warning("winrt: apartment init failed: %s", exc)

    from joycon2link.protocol.ids import Model
    from joycon2link.protocol.advertise import parse_manufacturer
    from joycon2link.protocol.commands import assert_no_pairing_write, session_writes
    from joycon2link.protocol.ids import vibration_uuid
    from joycon2link.protocol.rumble import amplitude_from_byte, encode_rumble_packet, rumble_steps
    from joycon2link.protocol.ids import CHAR_COMMAND, CHAR_INPUT, INPUT_SERVICE

    hub.note(
        "Windows Bluetooth mode: the stack will not accept a 7.5 ms interval. "
        "Expect higher latency than the dedicated dongle."
    )
    hub.set_dongle("Windows Bluetooth (no connection-interval control)")
    loop = asyncio.get_running_loop()
    sessions: dict[str, asyncio.Task] = {}
    pending_claims: dict[str, str] = {}
    retry_at = {}
    pending = {}
    seen_reasons = {}
    known = {key.lower().split("/")[0]: Model(value) for key, value in cfg.remembered.items()
             if value in {m.value for m in Model}}

    watcher = BluetoothLEAdvertisementWatcher()
    watcher.scanning_mode = BluetoothLEScanningMode.ACTIVE

    counter = {"adverts": 0, "nintendo": 0}

    def handle(args) -> None:
        address = format_bluetooth_address(args.bluetooth_address)
        counter["adverts"] += 1
        if counter["adverts"] in (1, 25, 100, 500):
            log.info("winrt: %d adverts handled so far", counter["adverts"])
        payload = None
        for entry in args.advertisement.manufacturer_data:
            payload = company_payload(entry.company_id, _buffer_bytes(entry.data, DataReader))
            if payload:
                break
        info = parse_manufacturer(payload) if payload else None
        if info is None and address not in known:
            return
        if info is not None:
            host = info.host_address[::-1].hex(":").upper()
            wanted = pending_claims.get(address)
            if wanted and host == wanted:
                pending_claims.pop(address, None)
                console = cfg.console_hosts.get(address)
                loop.call_soon_threadsafe(
                    lambda: hub.remember_pairing(address, host=wanted, console=console)
                )
                log.info("pairing %s: bond confirmed by advert (%s)", address, wanted)
        details = (f"company=0553 product={info.product_id:04x} host={info.host_address[::-1].hex(':')}"
                   if info else "no recognized Nintendo payload")
        loop.call_soon_threadsafe(discovered, args.bluetooth_address, address, info, details)

    def on_received(_sender, args) -> None:
        # A raise in here is swallowed by WinRT and would look like a silent
        # radio, so every failure has to reach the log.
        try:
            handle(args)
        except Exception as exc:
            log.warning("winrt: advert handler failed: %r", exc)

    async def run_hand(numeric, address, model):
        failed = False
        try:
            log.info("winrt: opening %s %s", model.label, address)
            await _session(
                numeric=numeric,
                address=address,
                model=model,
                cfg=cfg,
                hub=hub,
                stop=stop,
                pending_claims=pending_claims,
                bluetooth_device=BluetoothLEDevice,
                cccd_value=GattClientCharacteristicConfigurationDescriptorValue,
                status_ok=GattCommunicationStatus,
                data_reader=DataReader,
                data_writer=DataWriter,
                service_uuid=INPUT_SERVICE,
                input_uuid=CHAR_INPUT,
                command_uuid=CHAR_COMMAND,
                session_writes=session_writes,
                assert_no_pairing_write=assert_no_pairing_write,
            )
        except Exception as exc:
            failed = True
            hub.note(f"{model.label} session failed: {exc}")
            log.warning("winrt: %s session failed: %s", address, exc)
        finally:
            if cfg.remembered.get(address) == model.value:
                known[address] = model
            sessions.pop(address, None)
            hub.take_link_release(address)
            retry_at[address] = loop.time() + (2.0 if failed else 0.0)
            seen_reasons.pop(address, None)

    def log_decision(address, details, action):
        previous = seen_reasons.get(address)
        if previous is None or previous[1] != action or (previous[0] != details and details not in previous[2]):
            log.info("winrt: %s %s -> %s", address, details, action)
            shapes = previous[2] if previous and previous[1] == action else set()
            shapes.add(details)
            seen_reasons[address] = (details, action, shapes)

    def start(numeric, address, model):
        pending.pop(address, None)
        if (
            not stop.is_set() and address not in sessions and not hub.link_paused(address)
            and not hub.usb_blocks_ble(model) and hub.idle_reconnect_allowed(address)
        ):
            sessions[address] = asyncio.create_task(run_hand(numeric, address, model))

    def discovered(numeric, address, info, details):
        if stop.is_set():
            return
        if address in sessions:
            log_decision(address, details, "session already scheduled")
            return
        hub.take_link_release(address)
        if not hub.idle_reconnect_allowed(address, sync=bool(info and info.sync_advertisement), advertisement=True):
            return
        model = info.model if info else known.get(address)
        if model is None or hub.usb_blocks_ble(model) or (address not in known and cfg.require_sync and not info.sync_advertisement):
            log_decision(address, details, "waiting for SYNC on unknown controller")
            return
        delay = retry_at.get(address, 0) - loop.time()
        if delay > 0:
            log_decision(address, details, "retry queued")
            if address not in pending:
                pending[address] = loop.call_later(delay, start, numeric, address, model)
            return
        if address in pending:
            pending.pop(address).cancel()
        log_decision(address, details, "opening remembered controller" if address in known else "opening new controller")
        start(numeric, address, model)

    def resume(address):
        model = known.get(address)
        if model and not stop.is_set():
            log.info("winrt: %s reconnect allowed; trying remembered address", address)
            if address in pending:
                pending.pop(address).cancel()
            start(address_to_uint64(address), address, model)

    def release_session(address):
        timer = pending.pop(address, None)
        if timer is not None:
            timer.cancel()
        task = sessions.get(address)
        if task is None:
            hub.take_link_release(address)
        elif hub.link_paused(address):
            task.cancel()

    def hold_model(model):
        """The USB grip owns this hand: drop its pending and half-open sessions."""
        for address, other in list(known.items()):
            if other is not model:
                continue
            timer = pending.pop(address, None)
            if timer is not None:
                timer.cancel()
            live = hub.controllers.get(address)
            task = sessions.get(address)
            if task is not None and not (live and live.connected):
                log.info("winrt: %s: USB grip owns the hand; cancelling its Bluetooth session", address)
                task.cancel()

    def search_model(model):
        for address, other in list(known.items()):
            if other is model:
                log.info("winrt: %s: wireless search after USB unplug", address)
                resume(address)

    hub.on_link_release = lambda address: loop.call_soon_threadsafe(release_session, address)
    hub.on_link_resume = lambda address: loop.call_soon_threadsafe(resume, address)
    hub.on_usb_hold = lambda model: loop.call_soon_threadsafe(hold_model, model)
    hub.on_wireless_search = lambda model: loop.call_soon_threadsafe(search_model, model)
    token = watcher.add_received(on_received)
    watcher.start()
    hub.note("Windows Bluetooth scan started. Hold SYNC to connect.")
    log.info("winrt: scan started (status %s)", watcher.status)

    async def supervise():
        """A radio that leaves the bus aborts the watcher for good, and the one
        that comes back later never restarts it by itself."""

        running = 1
        while not stop.is_set():
            await asyncio.sleep(2.0)
            status = getattr(watcher, "status", None)
            if status == running:
                continue
            if status is not None and getattr(status, "value", status) == 4:
                log.info("winrt: watcher aborted; no Bluetooth radio? retrying")
                hub.note("Windows Bluetooth scan stopped; retrying")
            try:
                watcher.stop()
                watcher.start()
                log.info("winrt: scan restarted (status %s)", watcher.status)
            except Exception as exc:
                log.info("winrt: restart failed: %s", exc)

    supervisor = asyncio.create_task(supervise())
    try:
        await stop.wait()
    finally:
        supervisor.cancel()
        hub.on_link_release = None
        hub.on_link_resume = None
        hub.on_usb_hold = None
        hub.on_wireless_search = None
        for timer in pending.values():
            timer.cancel()
        watcher.stop()
        watcher.remove_received(token)
        tasks = list(sessions.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _buffer_bytes(buffer, data_reader) -> bytes:
    """WinRT wants a writable buffer here, not a length; an int raises and the
    exception is swallowed inside the event handler."""

    if buffer is None:
        return b""
    if data_reader is None:
        from winrt.windows.storage.streams import DataReader

        data_reader = DataReader
    reader = data_reader.from_buffer(buffer)
    out = bytearray(reader.unconsumed_buffer_length)
    reader.read_bytes(out)
    return bytes(out)


_PARAMS_NOTE_SHOWN = False


async def _tune_connection(device, service_uuid, status_ok, cache):
    """Ask for a fast connection: preferred parameters, then the GAP characteristic.

    Windows owns the connection interval, so these are requests, not settings.
    Every outcome is logged because the cadence line is what proves or disproves
    them.
    """

    global _PARAMS_NOTE_SHOWN
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters

        params = BluetoothLEPreferredConnectionParameters.throughput_optimized
        request = device.request_preferred_connection_parameters(params)
        await asyncio.sleep(0.5)
        log.info("winrt: preferred parameters request status=%s", request.status)
    except Exception as exc:
        # Windows 10 has no BluetoothLEPreferredConnectionParameters; the class
        # is Windows 11 22000+. Noted once per run, not per connection.
        if not _PARAMS_NOTE_SHOWN:
            _PARAMS_NOTE_SHOWN = True
            log.info(
                "winrt: preferred connection parameters unsupported on this Windows build (%s); "
                "the interval stays at the OS default",
                exc,
            )

    try:
        every = await device.get_gatt_services_async(cache) if cache is not None else await device.get_gatt_services_async()
        gap = next((item for item in every.services if str(item.uuid).startswith("00001800")), None)
        if gap is None:
            log.info("winrt: no GAP service; connection parameters left to Windows")
            return
        chars = await gap.get_characteristics_for_uuid_async(_uuid("00002a04-0000-1000-8000-00805f9b34fb"))
        if not chars.characteristics:
            log.info("winrt: controller has no 2A04 preferred-parameter characteristic")
            return
        char = chars.characteristics[0]
        reading = await char.read_value_async(cache) if cache is not None else await char.read_value_async()
        if reading.status == status_ok.SUCCESS:
            log.info("winrt: 2A04 currently %s", _buffer_bytes(reading.value, None).hex() if reading.value else "empty")
        wanted = (6).to_bytes(2, "little") + (12).to_bytes(2, "little") + (0).to_bytes(2, "little") + (400).to_bytes(2, "little")
        from winrt.windows.storage.streams import DataWriter

        writer = DataWriter()
        writer.write_bytes(bytearray(wanted))
        result = await char.write_value_async(writer.detach_buffer())
        log.info("winrt: 2A04 write status=%s (asked 7.5-15 ms)", result)
    except Exception as exc:
        log.info("winrt: connection parameter request failed (%s)", exc)


def _connection_details(device):
    interval = None
    why = ""
    try:
        raw = device.get_connection_parameters().connection_interval
        if isinstance(raw, int) and 6 <= raw <= 3200:
            interval = raw * 1.25
        else:
            why = f"interval field {raw!r}"
    except Exception as exc:
        why = f"{type(exc).__name__}: {exc}"

    def phy_name(info):
        for field, name in (("is_uncoded_2m_phy", "2M"), ("is_uncoded_1m_phy", "1M"), ("is_coded_phy", "coded")):
            if getattr(info, field, False) is True:
                return name
        return "unknown"

    try:
        phy = device.get_connection_phy()
        tx, rx = phy_name(phy.transmit_info), phy_name(phy.receive_info)
    except Exception as exc:
        tx = rx = "unknown"
        why = why or f"{type(exc).__name__}: {exc}"
    return interval, tx, rx, why


async def _session(
    numeric,
    address,
    model,
    cfg,
    hub,
    stop,
    pending_claims,
    bluetooth_device,
    cccd_value,
    status_ok,
    data_reader,
    data_writer,
    service_uuid,
    input_uuid,
    command_uuid,
    session_writes,
    assert_no_pairing_write,
) -> None:
    from joycon2link.protocol.commands import enable_grip_buttons
    from joycon2link.protocol.ids import Model

    device = await bluetooth_device.from_bluetooth_address_async(numeric)
    if device is None:
        raise RuntimeError(f"Windows did not open {address}")
    with ExitStack() as resources:
        resources.callback(device.close)
        try:
            from winrt.windows.devices.bluetooth import BluetoothCacheMode

            cache = BluetoothCacheMode.UNCACHED
        except Exception:  # pragma: no cover - older bindings
            cache = None

        async def find_service():
            """Windows refuses discovery for a moment after a fresh link opens, so
            ask a few times before calling the controller unreadable."""

            last = None
            for attempt in range(5):
                for mode in ((None, cache) if cache is not None else (None,)):
                    try:
                        if mode is None:
                            result = await device.get_gatt_services_for_uuid_async(_uuid(service_uuid))
                        else:
                            result = await device.get_gatt_services_for_uuid_async(_uuid(service_uuid), mode)
                    except Exception as exc:
                        last = exc
                        continue
                    if result.status == status_ok.SUCCESS and result.services:
                        if attempt:
                            log.info("winrt: %s service found on attempt %d", address, attempt + 1)
                        return result
                    last = result.status
                await asyncio.sleep(0.6)
            return last

        services = await find_service()
        if not hasattr(services, "services") or not services.services:
            found: list[str] = []
            try:
                every = await device.get_gatt_services_async(cache) if cache is not None else await device.get_gatt_services_async()
                found = [str(item.uuid) for item in every.services]
            except Exception as exc:
                log.info("winrt: %s service listing failed: %s", address, exc)
            log.info("winrt: %s no input service (%s); device offers %s", address, services, found or "nothing")
            raise RuntimeError(
                "Joy-Con GATT service was not found on the Windows stack "
                f"({services}, services {found or 'none'})"
            )
        service = services.services[0]
        resources.callback(service.close)
        inputs = await service.get_characteristics_for_uuid_async(_uuid(input_uuid))
        commands = await service.get_characteristics_for_uuid_async(_uuid(command_uuid))
        if not inputs.characteristics or not commands.characteristics:
            raise RuntimeError("Joy-Con input or command characteristic is missing")
        input_char = inputs.characteristics[0]
        command_char = commands.characteristics[0]

        last_report = time.monotonic()
        accepting = True

        replies: list[bytes] = []
        notify = {"count": 0, "bytes": {}}

        def on_reply(_sender, args) -> None:
            frame = _buffer_bytes(args.characteristic_value, data_reader)
            if len(frame) >= 4 and frame[0] == 0x15:
                replies.append(frame)

        def on_value(_sender, args) -> None:
            nonlocal last_report
            if not accepting:
                return
            data = _buffer_bytes(args.characteristic_value, data_reader)
            notify["count"] += 1
            notify["bytes"][len(data)] = notify["bytes"].get(len(data), 0) + 1
            if len(data) >= 4 and data[0] == 0x15:
                replies.append(data)
                return
            try:
                hub.on_report(address, data)
                last_report = time.monotonic()
            except Exception as exc:
                hub.note(f"report parse failed: {exc}")

        token = input_char.add_value_changed(on_value)
        resources.callback(input_char.remove_value_changed, token)
        result = await input_char.write_client_characteristic_configuration_descriptor_async(
            cccd_value.NOTIFY
        )
        if result != status_ok.SUCCESS:
            raise RuntimeError(f"notify subscribe failed ({result})")
        interval_ms, tx, rx, why = _connection_details(device)
        log.info("winrt: %s %s interval=%s PHY tx=%s rx=%s%s", model.label, address,
                 f"{interval_ms:g} ms" if interval_ms is not None else "unknown", tx, rx,
                 f" ({why})" if why else "")
        hub.attach(
            address,
            model,
            interval_ms=interval_ms,
            latency=None,
            supervision_ms=None,
            dle_tx_octets=None,
            mtu=None,
        )
        reason = "Windows Bluetooth session closed"
        def detached():
            nonlocal accepting
            accepting = False
            hub.detach(address, reason)
            log.info("winrt: %s %s", address, reason)
        resources.callback(detached)
        hub.remember_device(address, model)
        live = hub.controllers.get(address)
        if live is not None:
            live.detail = "Windows Bluetooth (interval not controllable)"
        writes = session_writes(led_mask=hub.led_mask_for(address), rumble_sample=None)
        for index, payload in enumerate(writes):
            assert_no_pairing_write(payload)
            writer = data_writer()
            writer.write_bytes(bytearray(payload))
            status = await command_char.write_value_async(writer.detach_buffer())
            if status != status_ok.SUCCESS:
                raise RuntimeError(f"setup write {index} failed ({status})")
            if index == 0:
                await asyncio.sleep(cfg.feature_gap_s)
        if model in (Model.LEFT, Model.RIGHT):
            try:
                writer = data_writer()
                writer.write_bytes(bytearray(enable_grip_buttons()))
                status = await asyncio.wait_for(
                    command_char.write_value_async(writer.detach_buffer()), 3.0
                )
                if status != status_ok.SUCCESS:
                    hub.note(f"Charging grip button setup failed (non-fatal): {status}")
            except Exception as exc:
                hub.note(f"Charging grip button setup failed (non-fatal): {exc}")
        await _tune_connection(device, service_uuid, status_ok, cache)
        log.info("winrt: %s command char props=%s input props=%s", address,
                 getattr(command_char.characteristic_properties, "value", command_char.characteristic_properties),
                 getattr(input_char.characteristic_properties, "value", input_char.characteristic_properties))
        await _claim_bond(
            device, input_char, command_char, address, model, cfg, hub, replies,
            status_ok, cccd_value, data_reader, data_writer, on_reply, resources,
            pending_claims,
        )
        vib = None
        try:
            found_vib = await service.get_characteristics_for_uuid_async(_uuid(vibration_uuid(model)))
            if found_vib.characteristics:
                vib = found_vib.characteristics[0]
        except Exception as exc:
            log.info("winrt: %s no vibration characteristic (%s)", address, exc)

        async def pump_feedback() -> None:
            counter = 0
            while not stop.is_set():
                batch = hub.drain_feedback(address)
                for kind, payload in batch:
                    if kind == "led":
                        from joycon2link.protocol.commands import player_leds
                        writer = data_writer()
                        writer.write_bytes(bytearray(player_leds(int(payload))))
                        try:
                            await asyncio.wait_for(command_char.write_value_async(writer.detach_buffer()), 1.0)
                        except Exception as exc:
                            log.info("winrt: %s LED write failed (%s)", address, exc)
                        continue
                    if kind == "grip_enable":
                        writer = data_writer()
                        writer.write_bytes(bytearray(enable_grip_buttons()))
                        try:
                            status = await asyncio.wait_for(
                                command_char.write_value_async(writer.detach_buffer()), 1.0
                            )
                            if status != status_ok.SUCCESS:
                                log.info("winrt: %s %s write failed (%s)", address, kind, status)
                        except Exception as exc:
                            log.info("winrt: %s %s write failed (%s)", address, kind, exc)
                        continue
                    if kind != "rumble" or vib is None:
                        continue
                    if payload == "mouse_toggle":
                        start = asyncio.get_running_loop().time()
                        for at, amplitude in rumble_steps(payload):
                            await asyncio.sleep(max(0.0, start + at - asyncio.get_running_loop().time()))
                            counter = (counter + 1) & 0x0F
                            writer = data_writer()
                            writer.write_bytes(bytearray(encode_rumble_packet(counter, amplitude)))
                            try:
                                await asyncio.wait_for(vib.write_value_async(writer.detach_buffer()), 1.0)
                            except Exception as exc:
                                log.info("winrt: %s mouse feedback write failed (%s)", address, exc)
                                break
                        continue
                    level = int(payload) if isinstance(payload, (int, float)) else 0
                    # Refresh the level the way the dongle path does; one packet
                    # on its own is a pulse the hand cannot feel.
                    until = asyncio.get_running_loop().time() + 0.25
                    while level and asyncio.get_running_loop().time() < until:
                        counter = (counter + 1) & 0x0F
                        writer = data_writer()
                        writer.write_bytes(
                            bytearray(encode_rumble_packet(counter, amplitude_from_byte(level)))
                        )
                        try:
                            await asyncio.wait_for(vib.write_value_async(writer.detach_buffer()), 1.0)
                        except Exception as exc:
                            log.info("winrt: %s rumble write failed (%s)", address, exc)
                            break
                        await asyncio.sleep(0.012)
                await asyncio.sleep(0.02)

        resources.callback(asyncio.get_running_loop().create_task(pump_feedback()).cancel)
        hub.note(f"{model.label} reporting over Windows Bluetooth")
        async def report_shapes() -> None:
            while not stop.is_set():
                await asyncio.sleep(5.0)
                if notify["count"]:
                    shapes = ", ".join(f"{n}B x{c}" for n, c in sorted(notify["bytes"].items()))
                    log.info("winrt: %s notifications %d (%s)", address, notify["count"], shapes)
                    notify["count"] = 0
                    notify["bytes"] = {}
        resources.callback(asyncio.get_running_loop().create_task(report_shapes()).cancel)
        while not stop.is_set():
            if hub.link_paused(address):
                reason = "Disconnected manually"
                break
            if not device.connection_status or time.monotonic() - last_report >= cfg.stale_after_s:
                reason = "Link lost or reports stopped"
                break
            await asyncio.sleep(0.2)


def adapter_address_wire(adapter_address: int) -> bytes:
    """Windows reports the adapter address in the same order as advertisements."""

    return int(adapter_address).to_bytes(6, "little")


async def _claim_bond(device, input_char, command_char, address, model, cfg, hub, replies,
                      status_ok, cccd_value, data_reader, data_writer, on_reply, resources,
                      pending_claims):
    """Point the controller's bond at this radio, so a button press wakes for it.

    Sent blind: the controller does not answer 0x15 over this stack, so the
    only trustworthy confirmation is the next advertisement naming this radio.
    `[pairing.host]` is written then, never on the strength of a write ack.
    """

    if not cfg.claim_pairing:
        return
    from joycon2link.protocol import pairing

    try:
        adapter = await _windows_adapter()
        if adapter is None:
            log.info("pairing %s: no Windows adapter address; bond left alone", address)
            return
        ours = pairing.display_address(adapter)
        if cfg.paired_hosts.get(address) == ours:
            log.info("pairing %s: already bonded to %s, nothing to write", address, ours)
            return
        try:
            token = command_char.add_value_changed(on_reply)
            resources.callback(command_char.remove_value_changed, token)
        except Exception as exc:
            log.info("pairing %s: no reply channel (%s)", address, exc)

        async def write(payload: bytes) -> None:
            from winrt.windows.devices.bluetooth.genericattributeprofile import GattWriteOption

            writer = data_writer()
            writer.write_bytes(bytearray(payload))
            await asyncio.wait_for(
                command_char.write_value_async(
                    writer.detach_buffer(), GattWriteOption.WRITE_WITHOUT_RESPONSE
                ),
                1.0,
            )

        hub.note(f"pairing {address}: claiming the bond as {ours}")
        log.info("pairing %s: claiming the bond as %s (blind)", address, ours)
        pending_claims[address] = ours
        await write(pairing.exchange_addresses(adapter))
        await asyncio.sleep(0.15)
        await write(pairing.exchange_keys())
        await asyncio.sleep(0.15)
        await write(pairing.confirm_ltk(pairing.derive_ltk(pairing.HOST_PUBLIC_KEY)))
        await asyncio.sleep(0.15)
        await write(pairing.finalise())
        hub.note(f"pairing {address}: claim sent; waiting for its next advert to confirm")
        log.info("pairing %s: claim sent (blind); confirm on the next advert", address)
    except Exception as exc:
        hub.note(f"pairing {address}: failed, bond left alone: {exc}")
        log.warning("pairing %s failed: %s", address, exc)


async def _windows_adapter():
    try:
        from winrt.windows.devices.bluetooth import BluetoothAdapter

        adapter = await BluetoothAdapter.get_default_async()
        if adapter is None:
            return None
        return adapter_address_wire(adapter.bluetooth_address)
    except Exception as exc:
        log.info("winrt: adapter address unavailable: %s", exc)
        return None


def _uuid(text: str):
    """PyWinRT accepts a stdlib UUID for GATT lookups."""

    import uuid

    return uuid.UUID(text)
