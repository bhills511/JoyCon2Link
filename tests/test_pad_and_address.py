from joycon2link.ble.address import canonical_key, remembered_peers, split_address
from joycon2link.config import AppConfig, mode_for
from joycon2link.hub import Hub
from joycon2link.output.pad import PadState
from joycon2link.output.vigem import VirtualPads
from joycon2link.protocol.ids import Model


def test_remembered_reconnect_prefers_the_recorded_address_type():
    mac = "c8:91:43:9f:41:4f"
    for entries in ({mac: "right", f"{mac}/p": "right"}, {f"{mac}/p": "right", mac: "right"}):
        assert remembered_peers(entries) == ([(mac, "public", "right")], [])


def _attach(hub, address, model):
    hub.attach(
        address, model, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247
    )


def test_suffix_parses_and_a_bad_entry_is_skipped():
    mac, kind = split_address("C8:91:43:9F:41:4F/P")
    assert mac == "c8:91:43:9f:41:4f"
    assert kind == "public"
    assert split_address("c8:91:43:9f:41:4f/r")[1] == "random"
    assert split_address("c8:91:43:9f:41:4f") == ("c8:91:43:9f:41:4f", None)
    assert canonical_key("C8:91:43:9F:41:4F/P") == "c8:91:43:9f:41:4f/p"
    good, skipped = remembered_peers(
        {
            "c8:91:43:9f:41:4f/p": "right",
            "aa:bb:cc:dd:ee:02": "left",
            "not-an-address/p": "right",
            "11:22:33:44:55:66/p": "nope",
        }
    )
    assert ("c8:91:43:9f:41:4f", "public", "right") in good
    assert ("aa:bb:cc:dd:ee:02", "random", "left") in good
    assert len(skipped) == 2
    cfg = AppConfig()
    cfg.modes["c8:91:43:9f:41:4f/p"] = "sideways"
    assert mode_for(cfg, "C8:91:43:9F:41:4F/P") == "sideways"
    assert mode_for(cfg, "c8:91:43:9f:41:4f") == "sideways"


def test_dual_pair_is_one_combined_pad_and_sideways_replaces():
    hub = Hub(AppConfig())
    right = "c8:91:43:9f:41:4f/p"
    left = "c8:91:43:9f:41:50/p"
    _attach(hub, right, Model.RIGHT)
    _attach(hub, left, Model.LEFT)
    hub.on_report(right, _buttons(0), host_time=0.0)
    hub.on_report(left, _buttons(0), host_time=0.01)
    combined, devices = hub.gamepad_targets()
    assert combined is not None
    assert devices == {}
    assert hub.combined_active

    hub.set_mode(left, "sideways")
    combined, devices = hub.gamepad_targets()
    assert combined is not None
    assert list(devices) == [canonical_key(left)]
    hub.set_mode(left, "dual")
    combined, devices = hub.gamepad_targets()
    assert combined is not None and devices == {}

    hub.set_mode(left, "sideways")
    hub.set_mode(right, "sideways")
    combined, devices = hub.gamepad_targets()
    assert combined is None
    assert set(devices) == {canonical_key(left), canonical_key(right)}
    hub.detach(left, "link lost")
    _combined, devices = hub.gamepad_targets()
    assert list(devices) == [canonical_key(right)]
    _attach(hub, left, Model.LEFT)
    hub.on_report(left, _buttons(0), host_time=0.2)
    _combined, devices = hub.gamepad_targets()
    assert set(devices) == {canonical_key(left), canonical_key(right)}


def test_virtual_targets_are_reused_and_removed():
    created: list[str] = []

    class Fake:
        def __init__(self, label: str) -> None:
            self.label = label
            self.removed = False
            created.append(label)

        def unplug(self) -> None:
            self.removed = True

        def press_button(self, _code) -> None:
            return None

        def release_button(self, _code) -> None:
            return None

        def left_joystick_float(self, _x, _y) -> None:
            return None

        def right_joystick_float(self, _x, _y) -> None:
            return None

        def left_trigger_float(self, _v) -> None:
            return None

        def right_trigger_float(self, _v) -> None:
            return None

        def update(self) -> None:
            return None

    def factory(label: str):
        return [("xbox360", Fake(label))]

    pads = VirtualPads("xbox360", factory=factory)
    moment = {"t": 0.0}
    pads.clock = lambda: moment["t"]
    pads.sync(PadState(), {})
    assert created == ["combined"]
    pads.sync(PadState(), {"left": PadState(a=True)})
    assert created == ["combined", "left"]
    same = created[:]
    pads.sync(PadState(), {"left": PadState(a=True)})
    assert created == same
    left_pad = pads._devices["left"][0][1]
    combined_pad = pads._combined[0][1]
    # A controller that blinks out keeps its pad for the grace window, so a
    # game bound to a pad number does not quietly start reading the other hand.
    moment["t"] = 10.0
    pads.sync(None, {})
    assert not left_pad.removed and not combined_pad.removed
    assert pads._combined is not None
    assert "left" in pads._devices
    moment["t"] = 1000.0
    pads.sync(None, {})
    assert left_pad.removed and combined_pad.removed
    assert pads._combined is None
    assert pads._devices == {}


def _buttons(bits: int) -> bytes:
    data = bytearray(64)
    data[0:4] = (1).to_bytes(4, "little")
    data[4:8] = bits.to_bytes(4, "little")
    return bytes(data)
