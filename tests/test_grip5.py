"""Grip Preview 5: one-hand-at-a-time grip removal (ZiK's 18:23-18:28 test)."""
import asyncio

from joycon2link.ble import radio
from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.input.grip_usb import GripWatcher, common
from joycon2link.protocol.ids import Model


def attach(hub, address, side, source):
    hub.attach(address, side, source=source, interval_ms=None, latency=None,
               supervision_ms=None, dle_tx_octets=None, mtu=None)


def clocked():
    hub = Hub(AppConfig())
    now = [100.0]
    hub.clock = lambda: now[0]
    return hub, now


# ---- unplug settle: a re-enumeration glitch is not an unplug ------------------

def test_reenumeration_inside_settle_window_stays_on_usb():
    hub, now = clocked()
    searched = []
    hub.on_wireless_search = searched.append
    hub.usb_seen(Model.LEFT, True)
    hub.usb_seen(Model.LEFT, False)
    assert hub.usb_settling(Model.LEFT) and hub.usb_blocks_ble(Model.LEFT)
    now[0] += hub.UNPLUG_SETTLE_S / 2
    assert hub.poll_unplugged() == []
    hub.usb_seen(Model.LEFT, True)                   # back before the window ran out
    now[0] += hub.UNPLUG_SETTLE_S
    assert hub.poll_unplugged() == []
    assert searched == [] and not hub.usb_settling(Model.LEFT)


def test_only_the_hand_whose_interface_is_gone_goes_wireless():
    hub, now = clocked()
    searched = []
    hub.on_wireless_search = searched.append
    w = GripWatcher(hub)
    w.sync_presence({Model.LEFT, Model.RIGHT})
    w.sync_presence({Model.RIGHT})                   # left pulled, right stays seated
    now[0] += hub.UNPLUG_SETTLE_S
    assert hub.poll_unplugged() == [Model.LEFT]
    assert searched == [Model.LEFT]
    assert hub.usb_blocks_ble(Model.RIGHT) and not hub.usb_blocks_ble(Model.LEFT)


def test_both_interfaces_gone_confirms_both_after_settle():
    hub, now = clocked()
    searched = []
    hub.on_wireless_search = searched.append
    w = GripWatcher(hub)
    w.sync_presence({Model.LEFT, Model.RIGHT})
    w.sync_presence(set())
    assert searched == []
    now[0] += hub.UNPLUG_SETTLE_S
    assert sorted(m.value for m in hub.poll_unplugged()) == ["left", "right"]
    assert sorted(m.value for m in searched) == ["left", "right"]


# ---- USB hold never cancels a loop that is inside connect_le -------------------

class Task:
    def __init__(self, done=False):
        self._done = done

    def done(self):
        return self._done


def test_usb_hold_defers_loops_mid_connect():
    guards = {"l": Task(), "r": Task(), "r2": Task(), "old": Task(done=True)}
    models = {"l": Model.LEFT, "r": Model.RIGHT, "r2": Model.RIGHT, "old": Model.RIGHT}
    cancel, defer = radio.plan_usb_hold(guards, models, {"r"}, set(), Model.RIGHT)
    assert cancel == ["r2"] and defer == ["r"]
    cancel, defer = radio.plan_usb_hold(guards, models, set(), {"l"}, Model.LEFT)
    assert cancel == [] and defer == []              # live session: release_link handles it


# ---- a cancelled connect is cancelled at the controller ------------------------

class FakeDevice:
    def __init__(self, result="link"):
        self.loop_future = None
        self.cancelled = 0
        self.commands = []
        self.result = result
        self.is_le_connecting = False

    async def connect(self):
        self.is_le_connecting = True
        self.loop_future = asyncio.get_running_loop().create_future()
        try:
            return await self.loop_future
        finally:
            self.is_le_connecting = False

    async def cancel_connection(self):
        self.cancelled += 1
        if self.result == "link":
            self.loop_future.set_result(FakeLink())
        else:
            self.loop_future.set_exception(ConnectionError("cancelled"))

    async def send_command(self, command):
        self.commands.append(type(command).__name__)


class FakeLink:
    disconnected = 0

    async def disconnect(self):
        FakeLink.disconnected += 1


def run_cancelled(device):
    async def main():
        task = asyncio.ensure_future(radio.dial_shielded(device, device.connect, "AA"))
        await asyncio.sleep(0.01)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            return "cancelled"
    return asyncio.run(main())


def test_cancelled_dial_cancels_the_create_and_drops_a_late_link():
    FakeLink.disconnected = 0
    device = FakeDevice(result="link")
    assert run_cancelled(device) == "cancelled"
    assert device.cancelled == 1 and FakeLink.disconnected == 1


def test_cancelled_dial_without_link():
    FakeLink.disconnected = 0
    device = FakeDevice(result="error")
    assert run_cancelled(device) == "cancelled"
    assert device.cancelled == 1 and FakeLink.disconnected == 0


def test_dial_returns_the_connection_normally():
    device = FakeDevice()

    async def main():
        task = asyncio.ensure_future(radio.dial_shielded(device, device.connect, "AA"))
        await asyncio.sleep(0.01)
        device.loop_future.set_result("conn")
        return await task
    assert asyncio.run(main()) == "conn"


class HciError(Exception):
    def __init__(self, code):
        self.error_code = code


def test_command_disallowed_is_detected_and_cleared():
    assert radio.is_command_disallowed(HciError(0x0C))
    assert not radio.is_command_disallowed(HciError(0x02))
    assert not radio.is_command_disallowed(TimeoutError())
    device = FakeDevice()
    assert asyncio.run(radio.clear_pending_create(device, "AA"))
    assert device.commands == ["HCI_LE_Create_Connection_Cancel_Command"]


# ---- DSU keeps one slot per USB hand -----------------------------------------

def test_two_usb_hands_publish_two_motion_slots():
    hub = Hub(AppConfig())
    packet = bytearray(64)
    packet[0] = 5
    for side in (Model.LEFT, Model.RIGHT):
        attach(hub, "USB-" + side.value, side, "usb")
    hub.on_report("USB-left", common(packet))
    assert len(hub.take_output()[2]) == 1
    hub.on_report("USB-right", common(packet))
    assert len(hub.take_output()[2]) == 2
    hub.detach("USB-left", "USB disconnected")
    assert len(hub.take_output()[2]) == 1
    attach(hub, "USB-left", Model.LEFT, "usb")
    hub.on_report("USB-left", common(packet))
    assert len(hub.take_output()[2]) == 2
