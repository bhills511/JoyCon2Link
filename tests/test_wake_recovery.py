import asyncio
from joycon2link.ble.radio import WakeSpacing, WakeRetries, setup_retry_delay


def test_failed_open_frees_waiting_hand():
    async def run():
        gate = WakeSpacing()
        token = gate.opened("aa:bb:cc:dd:ee:01/P", 1)
        waiting = asyncio.create_task(gate.wait(3.25, asyncio.Event()))
        await asyncio.sleep(0)
        assert not waiting.done()
        gate.ended(token)
        await asyncio.wait_for(waiting, 0.5)
        assert gate.delay("aa:bb:cc:dd:ee:02/P", 1.1) == 0
        assert len(asyncio.all_tasks()) == 1
    asyncio.run(run())


def test_old_disconnect_does_not_release_new_link():
    gate = WakeSpacing()
    first = gate.opened("aa:bb:cc:dd:ee:01/P", 1)
    other = gate.opened("aa:bb:cc:dd:ee:02/P", 5)
    gate.ended(first)
    assert not other.is_set()
    assert gate.delay("aa:bb:cc:dd:ee:01/P", 5.25) == 3


def test_only_matching_retry_wakes():
    async def run():
        retry = WakeRetries()
        left = asyncio.create_task(retry.wait(15))
        right = asyncio.create_task(retry.wait(15))
        await asyncio.sleep(0)
        retry.signal(left)
        retry.signal(left)
        assert await asyncio.wait_for(left, 0.5)
        assert not right.done()
        right.cancel()
        await asyncio.gather(right, return_exceptions=True)
        assert not retry.pending
        retry.signal(right)
        assert not await retry.wait(0.01)
        assert not retry.pending
    asyncio.run(run())


def test_one_fast_retry_only_after_failed_setup():
    assert setup_retry_delay(2, True, False) == 0.25
    assert setup_retry_delay(2, False, False) == 2
    assert setup_retry_delay(4, True, True) == 4
    assert setup_retry_delay(0.1, True, False) == 0.1


def test_spacing_stops_cleanly():
    async def run():
        gate = WakeSpacing()
        stop = asyncio.Event()
        stop.set()
        await asyncio.wait_for(gate.wait(3.25, stop), 0.5)
        assert len(asyncio.all_tasks()) == 1
    asyncio.run(run())
