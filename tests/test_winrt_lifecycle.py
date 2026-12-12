import asyncio
import inspect
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

from joycon2link.ble.winrt_radio import _session
from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.protocol.ids import Model


def test_disconnect_releases_one_hand_without_losing_other():
    async def run():
        cfg = AppConfig(backend="winrt", feature_gap_s=0)
        hub = Hub(cfg)
        pending = []
        devices = []
        for index, model in enumerate((Model.LEFT, Model.RIGHT)):
            char = Mock()
            char.write_client_characteristic_configuration_descriptor_async = AsyncMock(return_value=0)
            service = Mock()
            service.get_characteristics_for_uuid_async = AsyncMock(return_value=NS(characteristics=[char]))
            device = Mock(connection_status=1)
            device.request_preferred_connection_parameters = Mock(side_effect=OSError('no class'))
            device.get_gatt_services_async = AsyncMock(side_effect=OSError('no gap'))
            device.get_gatt_services_for_uuid_async = AsyncMock(return_value=NS(status=0, services=[service]))
            devices.append((device, service, char))
            pending.append(asyncio.create_task(_session(index, str(index), model, cfg, hub, asyncio.Event(), {}, NS(from_bluetooth_address_async=AsyncMock(return_value=device)), NS(NOTIFY=1), NS(SUCCESS=0), None, None, '0'*32, '1'*32, '2'*32, lambda **kw: [], None)))
        try:
            await asyncio.sleep(0.05)
            assert all(hub.controllers[str(i)].connected for i in range(2))
            hub.release_link('0')
            await asyncio.wait_for(pending[0], 1)
            assert not hub.controllers['0'].connected and hub.controllers['1'].connected
            assert not hub.link_paused('1')
            devices[1][0].connection_status = 0
            await asyncio.wait_for(pending[1], 1)
            assert not hub.controllers['1'].connected
            for device, service, char in devices:
                device.close.assert_called_once()
                service.close.assert_called_once()
                char.remove_value_changed.assert_called()
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    asyncio.run(run())


def test_winrt_wake_for_remembered_address_without_manufacturer_data(monkeypatch):
    import pytest
    ads = pytest.importorskip('winrt.windows.devices.bluetooth.advertisement')
    from joycon2link.ble import winrt_radio as radio

    async def run():
        watcher = Mock()
        monkeypatch.setattr(ads, 'BluetoothLEAdvertisementWatcher', lambda: watcher)
        stop = asyncio.Event()
        addr = '00:00:00:00:00:01'
        hub = Hub(AppConfig(backend='winrt', remembered={addr+'/p': 'left'}))
        calls = []
        release = asyncio.Event()

        async def session(numeric, address, model, *args, **kwargs):
            calls.append((numeric, address, model))
            await release.wait()

        monkeypatch.setattr(radio, '_session', session)
        worker = asyncio.create_task(radio.run_winrt_radio(hub.cfg, hub, stop))
        await asyncio.sleep(0)
        handler = watcher.add_received.call_args.args[0]
        def advert(n):
            handler(None, NS(bluetooth_address=n, advertisement=NS(manufacturer_data=[])))

        try:
            hub.release_link(addr)
            advert(1)
            await asyncio.sleep(.01)
            assert calls == [(1, addr, Model.LEFT)]
            advert(1)
            advert(2)
            await asyncio.sleep(.01)
            assert calls == [(1, addr, Model.LEFT)]
            release.set()
            await asyncio.sleep(.05)
            release.clear()
            advert(1)
            await asyncio.sleep(.05)
            assert len(calls) == 2
        finally:
            stop.set()
            await worker
    asyncio.run(run())


def test_negotiated_parameters_are_measured_not_assumed():
    from joycon2link.ble.winrt_radio import _connection_details
    device = NS(get_connection_parameters=lambda: NS(connection_interval=6),
                get_connection_phy=lambda: NS(transmit_info=NS(is_uncoded_2m_phy=True),
                                               receive_info=NS(is_uncoded_1m_phy=True)))
    interval, tx, rx, why = _connection_details(device)
    assert (interval, tx, rx) == (7.5, '2M', '1M')
    assert why == ''
    interval, tx, rx, why = _connection_details(NS())
    assert (interval, tx, rx) == (None, 'unknown', 'unknown') and why


def test_aborted_watcher_is_restarted(monkeypatch):
    import pytest
    ads = pytest.importorskip('winrt.windows.devices.bluetooth.advertisement')
    from joycon2link.ble import winrt_radio as radio

    async def run():
        states = {'status': 4}

        class W:
            status = property(lambda self: states['status'])
            def __init__(self):
                self.starts = 0
            def start(self): self.starts += 1; states['status'] = 1
            def stop(self): states['status'] = 3
            def add_received(self, h): return 1
            def remove_received(self, t): pass

        watcher = W()
        monkeypatch.setattr(ads, 'BluetoothLEAdvertisementWatcher', lambda: watcher)
        real_sleep = asyncio.sleep
        monkeypatch.setattr(radio.asyncio, 'sleep', lambda s: real_sleep(0))
        stop = asyncio.Event()
        worker = asyncio.create_task(radio.run_winrt_radio(AppConfig(backend='winrt'), Hub(AppConfig()), stop))
        for _ in range(40):
            if watcher.starts >= 1: break
            await real_sleep(0.01)
        assert watcher.starts == 1
        assert watcher.status == 1
        stop.set()
        await worker
    asyncio.run(run())


def test_bond_address_is_wire_order():
    from joycon2link.ble.winrt_radio import adapter_address_wire
    # Windows reports 0xA842A1FB8CD5 for an adapter the advertisements call a8:42:a1:fb:8c:d5.
    assert adapter_address_wire(0xA842A1FB8CD5) == bytes.fromhex("d58cfba142a8")


def test_cadence_reports_median_gap_and_rate(caplog):
    import logging as _logging
    from joycon2link import hub as hub_module
    from joycon2link.hub import Hub

    hub = Hub(AppConfig(backend='winrt'))
    hub._lock = __import__('threading').RLock()
    with caplog.at_level(_logging.INFO, logger='joycon2link.hub'):
        t = 0.0
        for _ in range(hub_module.CADENCE_EVERY):
            hub._note_cadence('aa:bb', t)
            t += 0.0075
    lines = [r.message for r in caplog.records if 'cadence' in r.message]
    assert len(lines) == 1
    assert 'cadence 7.5 ms / 133 Hz over 500 reports' in lines[0]
    assert hub.cadence('aa:bb')[2] == hub_module.CADENCE_EVERY


def test_claim_is_confirmed_by_an_advert_not_by_a_write(monkeypatch):
    import pytest
    ads = pytest.importorskip('winrt.windows.devices.bluetooth.advertisement')
    from joycon2link.ble import winrt_radio as radio
    from joycon2link.protocol import advertise

    async def run():
        watcher = Mock()
        monkeypatch.setattr(ads, 'BluetoothLEAdvertisementWatcher', lambda: watcher)
        addr = '00:00:00:00:00:01'
        hub = Hub(AppConfig(backend='winrt', remembered={addr+'/p': 'left'}))
        stop = asyncio.Event()
        worker = asyncio.create_task(radio.run_winrt_radio(hub.cfg, hub, stop))
        await asyncio.sleep(0)
        handler = watcher.add_received.call_args.args[0]
        payload = bytes.fromhex('0100037e0567200001') + bytes.fromhex('a842a1fb8cd5') + bytes(8)
        def advert():
            manufacturer = NS(company_id=0x0553, data=NS())
            handler(None, NS(bluetooth_address=1,
                             advertisement=NS(manufacturer_data=[manufacturer])))
        monkeypatch.setattr(radio, '_buffer_bytes', lambda buffer, reader: payload)
        monkeypatch.setattr(radio, '_session', AsyncMock(side_effect=asyncio.CancelledError))
        try:
            advert()
            await asyncio.sleep(.05)
            assert hub.cfg.paired_hosts == {}
        finally:
            stop.set()
            await worker
    asyncio.run(run())


def test_call_site_matches_the_real_session(monkeypatch, caplog):
    """A TypeError here once shipped: the call site passed one argument too few."""

    import logging as _logging

    import pytest
    ads = pytest.importorskip('winrt.windows.devices.bluetooth.advertisement')
    from joycon2link.ble import winrt_radio as radio

    seen: list[dict] = []
    expected = set(inspect.signature(radio._session).parameters)

    async def run():
        watcher = Mock()
        monkeypatch.setattr(ads, 'BluetoothLEAdvertisementWatcher', lambda: watcher)
        cfg = AppConfig(backend='winrt')
        hub = Hub(cfg)
        stop = asyncio.Event()
        device_module = NS(from_bluetooth_address_async=AsyncMock(return_value=None))
        payload = bytes.fromhex('0100037e0567200001') + bytes(6) + bytes(8)
        monkeypatch.setattr(radio, '_buffer_bytes', lambda buffer, reader: payload)
        real = radio._session

        async def spy(**kwargs):
            seen.append(dict(kwargs))
            kwargs['bluetooth_device'] = device_module
            return await real(**kwargs)

        monkeypatch.setattr(radio, '_session', spy)
        worker = asyncio.create_task(radio.run_winrt_radio(cfg, hub, stop))
        await asyncio.sleep(0)
        handler = watcher.add_received.call_args.args[0]
        handler(None, NS(bluetooth_address=1,
                         advertisement=NS(manufacturer_data=[NS(company_id=0x0553, data=NS())])))
        await asyncio.sleep(0.4)
        stop.set()
        await worker
        assert seen, "the session was never called"
        assert set(seen[0]) == expected, sorted(seen[0])

    with caplog.at_level(_logging.INFO, logger='joycon2link.ble.winrt_radio'):
        asyncio.run(run())
    text = chr(10).join(record.message for record in caplog.records)
    assert 'missing 1 required' not in text


def test_bond_confirmation_never_passes_keywords_to_the_loop(monkeypatch, caplog):
    """call_soon_threadsafe takes positional arguments only; this once raised
    on every wake advert that confirmed a claim, so the session aborted."""

    import logging as _logging

    import pytest
    ads = pytest.importorskip('winrt.windows.devices.bluetooth.advertisement')
    from joycon2link.ble import winrt_radio as radio

    addr = '00:00:00:00:00:01'
    ours = 'A8:42:A1:FB:8C:D5'
    payload = (
        bytes.fromhex('0100037e0567200001')
        + bytes(1)
        + bytes.fromhex('d58cfba142a8')
        + bytes(6)
    )

    async def run():
        watcher = Mock()
        monkeypatch.setattr(ads, 'BluetoothLEAdvertisementWatcher', lambda: watcher)
        hub = Hub(AppConfig(backend='winrt', remembered={addr + '/p': 'left'}))
        stop = asyncio.Event()
        monkeypatch.setattr(radio, '_buffer_bytes', lambda buffer, reader: payload)

        async def arm(**kwargs):
            kwargs['pending_claims'][addr] = ours
            return None

        monkeypatch.setattr(radio, '_session', arm)
        worker = asyncio.create_task(radio.run_winrt_radio(hub.cfg, hub, stop))
        await asyncio.sleep(0)
        handler = watcher.add_received.call_args.args[0]

        def advert():
            handler(None, NS(bluetooth_address=1,
                             advertisement=NS(manufacturer_data=[NS(company_id=0x0553, data=NS())])))

        try:
            advert()
            await asyncio.sleep(0.05)
            advert()
            await asyncio.sleep(0.1)
            assert hub.cfg.paired_hosts.get(addr) == ours
        finally:
            stop.set()
            await worker

    with caplog.at_level(_logging.INFO, logger='joycon2link.ble.winrt_radio'):
        asyncio.run(run())
    text = chr(10).join(record.message for record in caplog.records)
    assert 'unexpected keyword argument' not in text, text
    assert 'bond confirmed by advert' in text, text
