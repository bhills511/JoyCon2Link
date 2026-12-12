"""DSU rumble has to reach the pads, and has to stop when the game goes quiet."""

from __future__ import annotations

from joycon2link.config import AppConfig
from joycon2link.hub import RUMBLE_HOLD_S, Hub
from joycon2link.protocol.ids import Model
from joycon2link.protocol.rumble import FULL_AMPLITUDE, amplitude_from_byte, level_steps

LEFT = "aa:bb:cc:dd:ee:02"
RIGHT = "aa:bb:cc:dd:ee:01"


def _hub(modes: dict[str, str] | None = None, layout: str = "l_p1") -> Hub:
    now = {"t": 100.0}
    cfg = AppConfig()
    cfg.player_layout = layout
    cfg.modes = modes or {}
    hub = Hub(cfg)
    for address, model in ((LEFT, Model.LEFT), (RIGHT, Model.RIGHT)):
        hub.attach(
            address,
            model,
            interval_ms=7.5,
            latency=0,
            supervision_ms=2000,
            dle_tx_octets=251,
            mtu=247,
        )
    hub.clock = lambda: now["t"]
    hub._publish(1.0)
    return hub


def _reports(hub: Hub, now: float = 1.0) -> None:
    body = bytearray(64)
    body[0:4] = (1).to_bytes(4, "little")
    hub.on_report(LEFT, bytes(body), host_time=now)
    hub.on_report(RIGHT, bytes(body), host_time=now)


def test_rumble_reaches_only_the_hand_on_that_slot() -> None:
    hub = _hub({LEFT: "sideways", RIGHT: "sideways"})
    _reports(hub)
    assert hub.controllers[LEFT].dsu_slot == 0
    assert hub.controllers[RIGHT].dsu_slot == 1

    hub.apply_rumble(0, 1, 200)
    left = [payload for kind, payload in hub.drain_feedback(LEFT) if kind == "rumble"]
    right = [payload for kind, payload in hub.drain_feedback(RIGHT) if kind == "rumble"]
    assert left == [200]
    assert right == []


def test_dual_pair_hands_both_get_the_shared_pad_rumble() -> None:
    hub = _hub(layout="dual")
    _reports(hub)
    assert hub.combined_active
    slot = hub.controllers[RIGHT].dsu_slot

    hub.apply_rumble(slot, 0, 120)
    assert [p for k, p in hub.drain_feedback(LEFT) if k == "rumble"] == [120]
    assert [p for k, p in hub.drain_feedback(RIGHT) if k == "rumble"] == [120]


def test_silence_stops_the_motor_once() -> None:
    hub = _hub({LEFT: "sideways", RIGHT: "sideways"})
    _reports(hub)
    hub.apply_rumble(0, 1, 255)
    hub.drain_feedback(LEFT)

    hub.clock = lambda: 100.0 + RUMBLE_HOLD_S + 0.01
    _reports(hub, 1.0)
    stops = [p for k, p in hub.drain_feedback(LEFT) if k == "rumble"]
    assert stops == [0]
    hub.clock = lambda: 100.0 + 2 * RUMBLE_HOLD_S
    _reports(hub, 1.0)
    assert [p for k, p in hub.drain_feedback(LEFT) if k == "rumble"] == []


def test_rumble_level_maps_to_amplitude() -> None:
    assert amplitude_from_byte(255) == FULL_AMPLITUDE
    assert amplitude_from_byte(0) == 0
    steps = level_steps(255)
    assert steps[0][1] == FULL_AMPLITUDE
    assert steps[-1][1] == 0


def test_dual_pair_ignores_rail_buttons_but_single_mode_keeps_them():
    from joycon2link.protocol.report import Button

    hub = _hub(layout="dual")
    hub.on_report(RIGHT, _report_bits(int(Button.SL_R | Button.SR_R)), host_time=1.0)
    hub.on_report(LEFT, _report_bits(int(Button.SL_L)), host_time=1.0)
    hub._publish(1.0)
    assert hub.pad.l is False and hub.pad.r is False

    solo = _hub({LEFT: "single", RIGHT: "single"})
    solo.on_report(LEFT, _report_bits(int(Button.SL_L)), host_time=1.0)
    solo._publish(1.0)
    from joycon2link.ble.address import canonical_key

    assert solo._device_pads[canonical_key(LEFT)].l is True


def _report_bits(bits: int) -> bytes:
    body = bytearray(64)
    body[0:4] = (1).to_bytes(4, "little")
    body[4:8] = bits.to_bytes(4, "little")
    return bytes(body)


def test_pad_vibration_reaches_the_hands():
    """Games rumble the virtual pad, not DSU; that is the path that matters."""

    from joycon2link.ble.address import canonical_key

    hub = _hub({LEFT: "single", RIGHT: "single"})
    hub.apply_pad_rumble(canonical_key(LEFT), 180)
    assert [p for k, p in hub.drain_feedback(LEFT) if k == "rumble"] == [180]
    assert [p for k, p in hub.drain_feedback(RIGHT) if k == "rumble"] == []

    hub.apply_pad_rumble(canonical_key(LEFT), 184)
    assert [p for k, p in hub.drain_feedback(LEFT) if k == "rumble"] == []

    hub.apply_pad_rumble(canonical_key(LEFT), 0)
    assert [p for k, p in hub.drain_feedback(LEFT) if k == "rumble"] == [0]


def test_combined_pad_vibration_reaches_both_dual_hands():
    hub = _hub(layout="dual")
    hub.apply_pad_rumble("combined", 200)
    assert [p for k, p in hub.drain_feedback(LEFT) if k == "rumble"] == [200]
    assert [p for k, p in hub.drain_feedback(RIGHT) if k == "rumble"] == [200]


def test_lifted_mouse_does_not_strip_the_trigger():
    """A paused mouse used to clear ZL every other report and look like spam."""

    from joycon2link.protocol.report import Button

    hub = _hub({LEFT: "single", RIGHT: "single"})
    hub.cfg.mouse_enabled = {"aa:bb:cc:dd:ee:02": True}
    hub.cfg.mouse_suppress_clicks = True
    live = hub.controllers[LEFT]
    live.last_buttons = int(Button.ZL)
    live.mouse_tracker.push = lambda sample: type("D", (), {"dx": 1, "dy": 0, "lifted": True, "lod": 0})()
    hub.mouse_sink = lambda *args, **kwargs: None
    hub._drive_mouse(LEFT, object(), 1.0)
    assert hub._output_bits(live) & int(Button.ZL), "ZL survives while the mouse is lifted"


class _QuietSink:
    def move(self, *args, **kwargs):
        pass

    def button(self, *args, **kwargs):
        pass

    def wheel(self, *args, **kwargs):
        pass


def test_a_flickering_lift_flag_never_retriggers_a_held_trigger():
    """ZL held while the mouse sensor flickers must stay stripped, not spam."""

    from joycon2link.protocol.report import Button

    hub = _hub({LEFT: "single", RIGHT: "single"})
    hub.cfg.mouse_enabled = {"aa:bb:cc:dd:ee:02": True}
    hub.cfg.mouse_suppress_clicks = True
    hub.mouse_sink = _QuietSink()
    live = hub.controllers[LEFT]
    live.last_buttons = int(Button.ZL)
    seen = []
    for step in range(8):
        lifted = step % 2 == 1
        live.mouse_tracker.push = lambda sample, lifted=lifted: type(
            "D", (), {"dx": 1, "dy": 0, "lifted": lifted, "lod": 0}
        )()
        hub._drive_mouse(LEFT, object(), 1.0 + step * 0.0075)
        seen.append(bool(hub._output_bits(live) & int(Button.ZL)))
    assert seen == [False] * 8, seen
    hub.cfg.mouse_suppress_clicks = False
    hub._drive_mouse(LEFT, object(), 1.5)
    assert hub._output_bits(live) & int(Button.ZL)
    live.last_buttons = 0
    hub._drive_mouse(LEFT, object(), 2.0)
    assert not hub._output_bits(live) & int(Button.ZL)


def test_rumble_packet_matches_sdl_layout_and_scale():
    from joycon2link.protocol.rumble import (
        FULL_AMPLITUDE,
        amplitude_from_byte,
        encode_rumble_packet,
        unpack_subframe,
    )

    # SDL's 29000 cap in the 10-bit field.
    assert FULL_AMPLITUDE == 0x1C5 == 453
    assert amplitude_from_byte(255) == 453
    assert amplitude_from_byte(0) == 0

    packet = encode_rumble_packet(3, 453)
    assert len(packet) == 17
    assert packet[0] == 0x01, "Joy-Con report id"
    assert packet[1] == 0x53, "group header plus counter nibble"
    high_freq, high_amp, low_freq, low_amp = unpack_subframe(packet[2:7])
    assert high_amp == 453 and low_amp == 453
    assert packet[7:] == bytes(10), "one frame only, the rest zero"
