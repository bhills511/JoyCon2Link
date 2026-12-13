import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bumble.device import Connection
from bumble import hci
from joycon2link.ble.radio import disconnect_link
from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.protocol.ids import Model


def test_bumble_connection_supplies_reason():
    class Device:
        async def disconnect(self, connection, reason):
            self.call = (connection, reason)

    device = Device()
    link = SimpleNamespace(device=device)
    link.disconnect = Connection.disconnect.__get__(link)
    assert asyncio.run(disconnect_link(link, "left"))
    assert device.call == (link, hci.HCI_REMOTE_USER_TERMINATED_CONNECTION_ERROR)


def test_disconnect_failure_is_not_silent(caplog):
    link = SimpleNamespace(disconnect=AsyncMock(side_effect=TimeoutError()))
    with caplog.at_level(logging.WARNING):
        assert not asyncio.run(disconnect_link(link, "right"))
    assert "BLE disconnect not confirmed" in caplog.text


def test_idle_release_then_wake_on_new_advertising_burst():
    hub = Hub(AppConfig(idle_sleep_minutes=5, idle_disconnect_minutes=10))
    clock = [0.]
    hub.clock = lambda: clock[0]
    address = "aa:bb:cc:dd:ee:01"
    hub.attach(address, Model.RIGHT, interval_ms=7.5, latency=0,
               supervision_ms=2000, dle_tx_octets=251, mtu=247)
    hub.controllers[address].last_activity = 0.
    clock[0] = 300
    hub.poll_idle()
    assert hub.controllers[address].idle_sleeping
    assert hub.link_paused(address)
    hub.detach(address, "Idle sleep")
    assert hub.take_link_release(address)
    assert hub.controllers[address].idle_sleeping
    for i in range(20):
        clock[0] += 0.5
        assert not hub.idle_reconnect_allowed(address, advertisement=True)
    assert hub.idle_reconnect_allowed("aa:bb:cc:dd:ee:02")
    clock[0] += 4
    assert not hub.idle_reconnect_allowed(address)
    assert hub.idle_reconnect_allowed(address, advertisement=True)
    assert hub.idle_reconnect_allowed(address)


def test_second_timer_clears_sleeping_hand_with_no_more_reports():
    hub = Hub(AppConfig(idle_sleep_minutes=5, idle_disconnect_minutes=10))
    clock = [0.]
    hub.clock = lambda: clock[0]
    address = "aa:bb:cc:dd:ee:01/P"
    hub.attach(address, Model.RIGHT, interval_ms=7.5, latency=0,
               supervision_ms=2000, dle_tx_octets=251, mtu=247)
    hub.controllers[address].last_activity = 0.
    clock[0] = 300
    hub.poll_idle()
    hub.detach(address, "sleep")
    hub.take_link_release(address)
    assert hub.controllers[address].idle_sleeping
    clock[0] = 599
    hub.poll_idle()
    assert not hub.link_paused(address)
    clock[0] = 600
    hub.poll_idle()
    assert hub.take_link_release(address)
    assert address not in hub.controllers
    assert hub.idle_reconnect_allowed(address[:-2], advertisement=True)


def test_card_reset_preserves_bond_and_other_hand():
    hub = Hub(AppConfig())
    a,b = "aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"
    released = []
    hub.on_link_release = released.append
    for address, model in [(a,Model.RIGHT),(b,Model.LEFT)]:
        hub.attach(address, model, interval_ms=7.5, latency=0,
                   supervision_ms=2000, dle_tx_octets=251, mtu=247)
        hub.cfg.remembered[address] = model.value
    previous = hub.controllers[a]
    hub.release_link(a)
    hub.release_link(a)
    assert released == [a]
    hub.detach(a,"Session reset")
    assert hub.take_link_release(a)
    assert a not in hub.controllers and a not in hub._outbox
    assert hub.controllers[b].connected and not hub.link_paused(b)
    assert hub.cfg.remembered[a] == Model.RIGHT.value
    assert hub.idle_reconnect_allowed(a, advertisement=True)
    assert hub.idle_reconnect_allowed(a, sync=True)
    hub.attach(a, Model.RIGHT, interval_ms=7.5, latency=0,
               supervision_ms=2000, dle_tx_octets=251, mtu=247)
    assert hub.controllers[a] is not previous


def test_stalled_guard_cancellation_only_resets_one_hand():
    from joycon2link.ble.radio import release_session
    from joycon2link.ble.address import guard_key

    async def run():
        a, b = "aa:bb:cc:dd:ee:01/P", "aa:bb:cc:dd:ee:02/P"
        hub = Hub(AppConfig())
        for addr, model in ((a, Model.RIGHT), (b, Model.LEFT)):
            hub.attach(addr, model, interval_ms=7.5, latency=0,
                       supervision_ms=2000, dle_tx_octets=251, mtu=247)
        guards = {guard_key(addr): asyncio.create_task(asyncio.Event().wait()) for addr in (a,b)}
        busy = {guard_key(addr): addr for addr in (a,b)}
        hub.on_link_release = lambda addr: release_session(hub, guards, busy, addr, grace=0)
        old, survivor = guards.values()
        hub.release_link(a)
        await asyncio.wait_for(asyncio.gather(old, return_exceptions=True), 1)
        assert old.cancelled() and not survivor.done()
        assert list(guards) == list(busy) == [guard_key(b)]
        assert set(hub.controllers) == {b} and hub.controllers[b].connected
        assert not hub.link_paused(a)
        survivor.cancel()
        await asyncio.gather(survivor, return_exceptions=True)
    asyncio.run(run())


def test_sleep_reset_soak():
    from joycon2link.ble.radio import release_session
    from joycon2link.ble.address import guard_key

    async def run():
        hub = Hub(AppConfig(idle_sleep_minutes=5, idle_disconnect_minutes=10))
        now = [0.]
        hub.clock = lambda: now[0]
        address = "aa:bb:cc:dd:ee:01/P"
        key = guard_key(address)
        guards, busy = {}, {}
        hub.on_link_release = lambda addr: release_session(hub, guards, busy, addr, grace=0)
        def attach():
            hub.attach(address, Model.RIGHT, interval_ms=7.5, latency=0,
                       supervision_ms=2000, dle_tx_octets=251, mtu=247)
            hub.controllers[address].last_activity = now[0]
        for i in range(1000):
            attach()
            guards[key] = task = asyncio.create_task(asyncio.Event().wait())
            busy[key] = address
            now[0] += 300
            hub.poll_idle()
            await asyncio.gather(task, return_exceptions=True)
            assert not guards and not busy and hub.controllers[address].idle_sleeping
            assert not hub.idle_reconnect_allowed(address, advertisement=True)
            if i % 2:
                now[0] += 300
                hub.poll_idle()
                assert address not in hub.controllers
            now[0] += 5
            assert hub.idle_reconnect_allowed(address, advertisement=True, sync=i%3==0)
            attach()
            hub.release_link(address)
            assert not hub.controllers and not hub._paused_links and not hub._full_release
            assert not hub._idle_disconnected and not hub._outbox and not hub._rumble
        assert len(asyncio.all_tasks()) == 1
    asyncio.run(run())


def test_feedback_is_bounded_and_cleared_on_detach():
    hub = Hub(AppConfig())
    hub.attach("a", Model.LEFT, interval_ms=7.5, latency=0,
               supervision_ms=2000, dle_tx_octets=251, mtu=247)
    for n in range(2000):
        hub._feedback_one("a","led",n)
    assert len(hub._outbox["a"]) == 64
    hub.detach("a","sleep")
    hub._feedback_all("led", 1)
    assert not hub._outbox


def test_week_off_then_wake_with_pairing_and_no_stale_state():
    from joycon2link.ble.radio import release_session
    from joycon2link.ble.address import guard_key
    from test_hub_and_link import _report
    address = "aa:bb:cc:dd:ee:01/P"
    cfg = AppConfig(idle_sleep_minutes=5, idle_disconnect_minutes=10)
    cfg.remembered[address.lower()] = Model.RIGHT.value
    hub = Hub(cfg)
    clock = [0.]
    hub.clock = lambda: clock[0]
    hub.on_link_release = lambda addr: release_session(hub, {}, {}, addr)
    for gap in (8*3600, 7*24*3600):
        hub.attach(address, Model.RIGHT, interval_ms=7.5, latency=0,
                   supervision_ms=2000, dle_tx_octets=251, mtu=247)
        hub.on_report(address, _report(0))
        clock[0] += 300
        hub.poll_idle()
        assert hub.controllers[address].idle_sleeping
        clock[0] += 300
        hub.poll_idle()
        assert not hub.controllers
        assert cfg.remembered[address.lower()] == Model.RIGHT.value
        clock[0] += gap
        assert hub.idle_reconnect_allowed(address, advertisement=True)
        assert guard_key(address) not in hub._idle_disconnected
        hub.attach(address, Model.RIGHT, interval_ms=7.5, latency=0,
                   supervision_ms=2000, dle_tx_octets=251, mtu=247)
        hub.on_report(address, _report(8))
        assert hub.controllers[address].has_input and hub.controllers[address].last_buttons == 8
        hub.release_link(address)
        assert not hub.controllers and hub.idle_reconnect_allowed(address, sync=True)


def test_transport_cancellation_retries_but_user_cancel_stops():
    from joycon2link.ble.radio import run_link_session

    async def run():
        lost = asyncio.get_running_loop().create_future()
        lost.cancel()
        try:
            await run_link_session(lost)
        except ConnectionError:
            pass
        else:
            raise AssertionError("link loss must reach normal retry handling")
        task = asyncio.create_task(run_link_session(asyncio.Event().wait()))
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
    asyncio.run(run())


def test_guard_cleanup_allows_next_wake_and_preserves_other_hand():
    from joycon2link.ble.radio import track_guard, guard_conflict

    async def run():
        guards, busy = {}, {}
        left, right = "AA:BB:CC:DD:EE:01/P", "AA:BB:CC:DD:EE:02/P"

        def start(address):
            task = asyncio.create_task(asyncio.Event().wait())
            track_guard(guards, busy, address, task)
            return task

        other = start(right)
        for _ in range(100):
            lost = start(left)
            lost.cancel()
            await asyncio.gather(lost, return_exceptions=True)
            assert guard_conflict(busy, left) is None
            assert guard_conflict(busy, right) == right and not other.done()
        stale = start(left)
        stale.cancel()
        replacement = start(left)
        await asyncio.gather(stale, return_exceptions=True)
        assert guard_conflict(busy, left) == left
        replacement.cancel()
        other.cancel()
        await asyncio.gather(replacement, other, return_exceptions=True)
        assert not guards and not busy
    asyncio.run(run())


