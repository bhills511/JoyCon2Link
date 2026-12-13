"""System Bluetooth via BlueZ. Never claim the Linux host adapter or overwrite bonds."""
import asyncio
import logging

from joycon2link.protocol.advertise import parse_manufacturer
from joycon2link.protocol.commands import (assert_no_pairing_write, enable_grip_buttons,
                                           player_leds, session_writes)
from joycon2link.protocol.ids import (CHAR_INPUT, CHAR_COMMAND, Model, NINTENDO_COMPANY_ID,
                                     vibration_uuid)
from joycon2link.protocol.rumble import amplitude_from_byte, encode_rumble_packet, rumble_steps

log = logging.getLogger(__name__)


def identify(address, data, cfg):
    raw = data.get(NINTENDO_COMPANY_ID, b"")
    info = parse_manufacturer(raw) if raw else None
    known = next((m for key, m in cfg.remembered.items()
                  if key.split("/")[0].lower() == address.lower()), None)
    sync = bool(info and info.sync_advertisement)
    if known is None and (info is None or (cfg.require_sync and not sync)):
        return None, False
    if info:
        return info.model, sync
    return (Model(known) if known in {m.value for m in Model} else None), False


async def session(client, model, cfg, hub, stop):
    loop = asyncio.get_running_loop()
    address = client.address.lower()
    last = loop.time()
    accepting = True
    received = False
    def report(_, packet):
        nonlocal last, received
        if not accepting or not packet or packet[0] == 0x15:
            return
        hub.on_report(address, bytes(packet))
        last = loop.time()
        received = True

    async def send(char, data):
        await asyncio.wait_for(client.write_gatt_char(char, data, response=False), 3)

    hub.attach(address, model, interval_ms=None, latency=None, supervision_ms=None,
               dle_tx_octets=None, mtu=client.mtu_size)
    try:
        await client.start_notify(CHAR_INPUT, report)
        for index, payload in enumerate(session_writes(led_mask=hub.led_mask_for(address), rumble_sample=None)):
            assert_no_pairing_write(payload)
            await send(CHAR_COMMAND, payload)
            if not index:
                await asyncio.sleep(cfg.feature_gap_s)
        if model in (Model.LEFT, Model.RIGHT):
            try:
                await send(CHAR_COMMAND, enable_grip_buttons())
            except Exception as exc:
                hub.note(f"Grip setup unavailable: {exc}")
        counter = 0
        remembered = False
        vib = vibration_uuid(model)
        while not stop.is_set() and client.is_connected and not hub.link_paused(address):
            if loop.time() - last > cfg.stale_after_s:
                raise TimeoutError("Joy-Con reports stopped")
            if received and not remembered:
                hub.remember_device(address, model)
                remembered = True
            for kind, value in hub.drain_feedback(address):
                try:
                    if kind == "led":
                        await send(CHAR_COMMAND, player_leds(int(value)))
                    elif kind == "grip_enable":
                        await send(CHAR_COMMAND, enable_grip_buttons())
                    elif kind == "rumble" and client.services.get_characteristic(vib):
                        steps = (rumble_steps(value) if isinstance(value, str) else
                                 [(0., amplitude_from_byte(int(value)))])
                        start = loop.time()
                        for at, amplitude in steps:
                            await asyncio.sleep(max(0., start + at - loop.time()))
                            counter = (counter + 1) & 15
                            await send(vib, encode_rumble_packet(counter, amplitude))
                except Exception as exc:
                    log.info("Optional BlueZ feedback unavailable: %s", exc)
            await asyncio.sleep(.02)
    finally:
        accepting = False
        hub.detach(address, "BlueZ session ended")


async def run_bluez(cfg, hub, stop):
    from bleak import BleakClient, BleakScanner
    loop = asyncio.get_running_loop()
    sessions, next_try = {}, {}
    gate = asyncio.Lock()
    hub.dedicated = False
    hub.set_dongle("BlueZ • timing controlled by Linux")
    hub.note("Hold SYNC to connect. Linux Bluetooth does not take over console pairing.")

    async def hand(device, address, model):
        client = BleakClient(device, timeout=12)
        try:
            async with gate:
                await client.connect()
            await session(client, model, cfg, hub, stop)
        except Exception as exc:
            hub.note(f"BlueZ {model.label}: {exc}")
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), 4)
            except Exception:
                log.debug("BlueZ disconnect failed", exc_info=True)

    def ended(address, task):
        sessions.pop(address, None)
        hub.take_link_release(address)
        next_try[address] = loop.time() + 1
        if not task.cancelled() and task.exception():
            hub.note(f"BlueZ: {task.exception()}")

    def discovered(device, ad):
        address = device.address.lower()
        if stop.is_set() or address in sessions or loop.time() < next_try.get(address, 0):
            return
        model, sync = identify(address, ad.manufacturer_data, cfg)
        if model is None or hub.usb_active(model) or hub.link_paused(address):
            return
        if not hub.idle_reconnect_allowed(address, sync=sync, advertisement=True):
            return
        task = sessions[address] = asyncio.create_task(hand(device, address, model))
        task.add_done_callback(lambda t: ended(address, t))

    def release(address):
        task = sessions.get(address)
        if task:
            task.cancel()
        else:
            hub.take_link_release(address)

    hub.on_link_release = lambda a: loop.call_soon_threadsafe(release, a)
    try:
        while not stop.is_set():
            try:
                async with BleakScanner(detection_callback=discovered):
                    await stop.wait()
            except Exception as exc:
                hub.set_dongle(f"BlueZ unavailable: {exc}")
                try:
                    await asyncio.wait_for(stop.wait(), 5)
                except TimeoutError:
                    pass
    finally:
        hub.on_link_release = None
        tasks = list(sessions.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
