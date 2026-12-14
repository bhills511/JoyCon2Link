from joycon2link.input.grip_usb import common, usb_hand
from joycon2link.hub import Hub, AppConfig, Model
from joycon2link.protocol.report import Button


def attach(hub, address, side, source):
    hub.attach(address, side, source=source, interval_ms=None, latency=None,
               supervision_ms=None, dle_tx_octets=None, mtu=None)


def test_only_usb_gamepads():
    info = dict(vendor_id=0x057e, bus_type=1, interface_number=0, usage_page=1, usage=5)
    assert usb_hand(dict(info, product_id=0x2067)) == Model.LEFT
    assert usb_hand(dict(info, product_id=0x2066)) == Model.RIGHT
    assert usb_hand(dict(info, product_id=0x2068)) is None
    assert usb_hand(dict(info, product_id=0x2066, bus_type=2)) is None
    assert common(b'\x05' + bytes(61)) is None
    assert common(b'\x07' + bytes(63)) is None


def test_wired_handoff_keeps_other_side():
    hub = Hub(AppConfig())
    releases = []
    hub.on_link_release = releases.append
    for side in (Model.LEFT, Model.RIGHT):
        attach(hub, side.value, side, "ble")
        hub.on_report(side.value, bytes(63))
    assert all(c['grip_connection'] == 'Wireless grip' for c in hub.snapshot().controllers)
    attach(hub, 'USB-left', Model.LEFT, 'usb')
    assert releases == ['left']
    assert hub.usb_active(Model.LEFT) and not hub.usb_active(Model.RIGHT)
    assert hub.controllers['right'].connected
    assert hub.take_link_release('left')
    packet = bytearray(64)
    packet[0] = 5
    packet[5:9] = int(Button.UP | Button.GL).to_bytes(4, 'little')
    hub.on_report('USB-left', common(packet))
    assert hub.controllers['USB-left'].last_buttons == Button.UP | Button.GL
    assert sum(c['grip_connection'] == 'USB grip' for c in hub.snapshot().controllers) == 1
    hub.detach('USB-left', 'unplug')
    assert not hub.usb_active(Model.LEFT)
    attach(hub, 'left', Model.LEFT, 'ble')
    assert hub.controllers['left'].connected


def test_usb_pending_gates_ble_until_report_or_grace():
    hub = Hub(AppConfig())
    now = [100.0]
    hub.clock = lambda: now[0]
    assert not hub.usb_blocks_ble(Model.LEFT)
    hub.usb_seen(Model.LEFT, True)
    assert hub.usb_pending(Model.LEFT) and hub.usb_blocks_ble(Model.LEFT)
    assert not hub.usb_blocks_ble(Model.RIGHT)
    now[0] += hub.USB_GRACE_S + .1          # enumerated but never streams: wireless allowed again
    assert not hub.usb_blocks_ble(Model.LEFT)
    hub.usb_seen(Model.LEFT, False)
    hub.usb_seen(Model.LEFT, True)          # replug restarts the grace window
    assert hub.usb_pending(Model.LEFT)
    attach(hub, 'USB-left', Model.LEFT, 'usb')
    assert not hub.usb_pending(Model.LEFT) and hub.usb_active(Model.LEFT)
    hub.detach('USB-left', 'unplug')
    hub.usb_seen(Model.LEFT, False)
    assert hub.usb_blocks_ble(Model.LEFT)       # settling: not yet a confirmed unplug
    now[0] += hub.UNPLUG_SETTLE_S
    assert hub.poll_unplugged() == [Model.LEFT]
    assert not hub.usb_blocks_ble(Model.LEFT)


def test_watcher_presence_transitions():
    hub = Hub(AppConfig())
    from joycon2link.input.grip_usb import GripWatcher
    w = GripWatcher(hub)
    w.sync_presence({Model.LEFT, Model.RIGHT})
    assert hub.usb_pending(Model.LEFT) and hub.usb_pending(Model.RIGHT)
    w.sync_presence({Model.RIGHT})
    assert not hub.usb_pending(Model.LEFT) and hub.usb_pending(Model.RIGHT)
