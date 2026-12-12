"""One Joy-Con held upright is its own player, nothing turned."""

from __future__ import annotations

import math

from joycon2link.config import AppConfig, mode_for
from joycon2link.hub import Hub
from joycon2link.protocol.ids import Model
from joycon2link.protocol.leds import PLAYER_MASKS, assign_players
from joycon2link.protocol.report import Button


LEFT = "aa:bb:cc:dd:ee:02"
RIGHT = "aa:bb:cc:dd:ee:01"


def _hub(layout: str = "l_p1", modes: tuple[str, str] = ("single", "single")) -> Hub:
    cfg = AppConfig()
    cfg.player_layout = layout
    cfg.modes = {LEFT: modes[0], RIGHT: modes[1]}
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
    return hub


def _report(buttons: int, left=(0.0, 0.0), right=(0.0, 0.0)) -> bytes:
    data = bytearray(64)
    data[0:4] = (1).to_bytes(4, "little")
    data[4:8] = buttons.to_bytes(4, "little")
    data[8:10] = (2048 + int(left[0] * 1500)).to_bytes(2, "little")
    data[10:12] = (2048 + int(left[1] * 1500)).to_bytes(2, "little")
    data[12:14] = (2048 + int(right[0] * 1500)).to_bytes(2, "little")
    data[14:16] = (2048 + int(right[1] * 1500)).to_bytes(2, "little")
    return bytes(data)


def test_single_mode_is_a_saved_mode() -> None:
    cfg = AppConfig()
    cfg.modes = {RIGHT: "single"}
    assert mode_for(cfg, RIGHT) == "single"
    # Anything unknown still falls back to dual.
    cfg.modes = {RIGHT: "upright"}
    assert mode_for(cfg, RIGHT) == "dual"


def test_upright_joycon_keeps_its_own_stick_and_buttons() -> None:
    hub = _hub()
    hub.on_report(RIGHT, _report(int(Button.Y)), host_time=1.0)
    hub.on_report(LEFT, _report(int(Button.UP)), host_time=1.0)
    hub._publish(1.0)
    right = hub.controllers[RIGHT]
    right.last_right = (0.5, 0.0)
    assert hub._is_solo(right)
    hand = hub._solo_hand(right)
    # The physical stick is the pad's left stick, unrotated.
    assert math.isclose(hand.left_stick[0], 0.5, abs_tol=0.15)
    assert math.isclose(hand.left_stick[1], 0.0, abs_tol=0.15)
    assert hand.right_stick == (0.0, 0.0)
    # Y stays Y: the face cluster is not turned into another position.
    assert Button(hand.buttons) & Button.Y
    assert not Button(hand.buttons) & Button.B


def test_two_upright_joycons_get_their_own_slots() -> None:
    hub = _hub()
    hub.on_report(LEFT, _report(int(Button.A)), host_time=1.0)
    hub.on_report(RIGHT, _report(int(Button.A)), host_time=1.0)
    hub._publish(1.0)
    assert hub.controllers[LEFT].dsu_slot == 0
    assert hub.controllers[RIGHT].dsu_slot == 1
    assert set(hub.samples) == {0, 1}
    assert len(hub.pad_reasons()) == 2


def test_upright_mode_does_not_mirror_or_turn_motion() -> None:
    hub = _hub(modes=("single", "single"))
    hub.on_report(RIGHT, _report(0), host_time=1.0)
    hub._publish(1.0)
    live = hub.controllers[RIGHT]
    assert hub._quarter_for_locked(live) == 0
    # No steering permutation in an upright grip.
    wire = live.last_motion
    if wire is not None:
        assert hub._steer_locked(live, wire) == wire


def test_upright_joycons_take_separate_player_lamps() -> None:
    masks = assign_players([(LEFT, "left", "single"), (RIGHT, "right", "single")])
    assert masks[LEFT] != masks[RIGHT]
    hub = _hub()
    hub.on_report(LEFT, _report(0), host_time=1.0)
    hub.on_report(RIGHT, _report(0), host_time=1.0)
    hub._publish(1.0)
    plan = hub.led_plan()
    assert plan[LEFT] == PLAYER_MASKS[0]  # left owns slot 0 under l_p1
    assert plan[RIGHT] == PLAYER_MASKS[1]
    # A dual pair still shares player 1.
    shared = assign_players([(LEFT, "left", "dual"), (RIGHT, "right", "dual")])
    assert shared[LEFT] == shared[RIGHT] == PLAYER_MASKS[0]


def test_rail_buttons_reach_the_pad_as_bumpers() -> None:
    from joycon2link.output.pad import PadState, _or_button

    for bit, expect in ((Button.SL_L, "l"), (Button.SR_L, "r"), (Button.SL_R, "l"), (Button.SR_R, "r")):
        state = PadState()
        _or_button(state, bit, model_is_left=False, model_is_right=False)
        names = state.pressed_names()
        assert expect in names, (bit, names)
        assert not (names - {expect})
