import math

from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.output.sideways import remap_sideways_buttons, sideways_stick
from joycon2link.protocol.ids import Model
from joycon2link.protocol.motion import convert_motion
from joycon2link.protocol.report import Button


def _near(value, expected, tol=1e-6):
    assert math.isclose(value, expected, abs_tol=tol), (value, expected)


def test_stick_rotates_opposite_ways_and_rail_push_is_up():
    # Right grip is 90° clockwise: +x (away from the rail) becomes down.
    right_x, right_y = sideways_stick(Model.RIGHT, 1.0, 0.0)
    _near(right_x, 0.0)
    _near(right_y, -1.0)
    # Push toward the right rail (-x) is up on the horizontal pad.
    toward_rail_r = sideways_stick(Model.RIGHT, -1.0, 0.0)
    _near(toward_rail_r[0], 0.0)
    _near(toward_rail_r[1], 1.0)
    # Left grip is the opposite turn. +x points at its rail, so +x is up.
    toward_rail_l = sideways_stick(Model.LEFT, 1.0, 0.0)
    _near(toward_rail_l[0], 0.0)
    _near(toward_rail_l[1], 1.0)
    assert sideways_stick(Model.LEFT, 0.0, 1.0) != sideways_stick(Model.RIGHT, 0.0, 1.0)


def test_face_buttons_and_rails_follow_the_grip():
    assert remap_sideways_buttons(Model.RIGHT, Button.Y) == Button.X
    assert remap_sideways_buttons(Model.RIGHT, Button.X) == Button.A
    assert remap_sideways_buttons(Model.RIGHT, Button.A) == Button.B
    assert remap_sideways_buttons(Model.RIGHT, Button.B) == Button.Y
    # Clockwise turn: SL (north end of the rail) becomes the right bumper.
    assert remap_sideways_buttons(Model.RIGHT, Button.SL_R) == Button.R
    assert remap_sideways_buttons(Model.RIGHT, Button.SR_R) == Button.L
    assert remap_sideways_buttons(Model.RIGHT, Button.ZR) == Button.ZR

    left = remap_sideways_buttons(
        Model.LEFT, Button.UP | Button.DOWN | Button.LEFT | Button.RIGHT | Button.SL_L | Button.SR_L
    )
    assert left & Button.Y  # up -> west of the new diamond
    assert left & Button.A  # down -> east
    assert left & Button.B  # left -> south
    assert left & Button.X  # right -> north
    assert left & Button.L and left & Button.R
    assert Button.UP not in left


def test_sideways_motion_makes_rail_up_look_like_tip_up_and_flat_stay_flat():
    # Right, rail up: body accel -X. After -90° this is tip-up, wire z=+1.
    rail_up_r = convert_motion((-4096, 0, 0), (0, 0, 0), sideways_quarter=-1)
    _near(rail_up_r.accel_g[2], 1.0)
    _near(rail_up_r.accel_g[1], 0.0)
    flat_r = convert_motion((0, 0, 4096), (0, 0, 0), sideways_quarter=-1)
    _near(flat_r.accel_g[1], -1.0)
    _near(flat_r.accel_g[0], 0.0)
    # Left, rail up: body accel +X, +90°.
    rail_up_l = convert_motion((4096, 0, 0), (0, 0, 0), sideways_quarter=1)
    _near(rail_up_l.accel_g[2], 1.0)
    flat_l = convert_motion((0, 0, 4096), (0, 0, 0), sideways_quarter=1)
    _near(flat_l.accel_g[1], -1.0)


def _report(buttons=0, left=(2048, 2048), right=(2048, 2048), accel=(0, 0, 4096), counter=1):
    data = bytearray(64)
    data[0:4] = counter.to_bytes(4, "little")
    data[4:8] = int(buttons).to_bytes(4, "little")

    def stick(x, y):
        value = (x & 0xFFF) | ((y & 0xFFF) << 12)
        return value.to_bytes(3, "little")

    data[0x0A:0x0D] = stick(*left)
    data[0x0D:0x10] = stick(*right)
    for index, value in enumerate(accel):
        data[0x30 + 2 * index : 0x32 + 2 * index] = int(value).to_bytes(2, "little", signed=True)
    return bytes(data)


def _attach(hub, address, model):
    hub.attach(address, model, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)


def test_split_mode_gives_each_joycon_its_own_pad_and_slot():
    cfg = AppConfig()
    hub = Hub(cfg)
    right = "aa:bb:cc:dd:ee:01"
    left = "aa:bb:cc:dd:ee:02"
    _attach(hub, right, Model.RIGHT)
    _attach(hub, left, Model.LEFT)
    hub.set_mode(right, "sideways")
    hub.set_mode(left, "sideways")
    hub.on_report(right, _report(int(Button.A | Button.SR_R), accel=(-4096, 0, 0), counter=1), host_time=0.0)
    hub.on_report(left, _report(int(Button.UP), accel=(0, 0, 4096), counter=1), host_time=0.01)
    _gen, pad, samples = hub.take_output()
    extras = hub.extra_pads()
    assert hub.combined_active is False
    assert not pad.pressed_names()
    states = list(extras.values())
    assert len(states) == 2
    # Right A becomes B. Left Up becomes Y. They must not share a pad.
    assert sum(bool(state.b) for state in states) == 1
    assert sum(bool(state.y) for state in states) == 1
    assert all(not (state.b and state.y) for state in states)
    # SR on the right is the left bumper of that pad only.
    assert sum(bool(state.l) for state in states) == 1
    assert set(samples) == {0, 1}
    right_sample = samples[0]
    _near(right_sample.accel[2], 1.0, 0.05)
    _near(samples[1].accel[1], -1.0, 0.05)
    # The sideways stick is the left stick. The right stick of that slot stays neutral.
    assert right_sample.right_x == 128
    assert right_sample.right_y == 128


def test_one_sideways_joycon_does_not_merge_into_the_dual_hand():
    hub = Hub(AppConfig())
    right = "aa:bb:cc:dd:ee:01"
    left = "aa:bb:cc:dd:ee:02"
    _attach(hub, right, Model.RIGHT)
    _attach(hub, left, Model.LEFT)
    hub.set_mode(left, "sideways")
    hub.on_report(right, _report(int(Button.A), counter=1), host_time=0.0)
    hub.on_report(left, _report(int(Button.DOWN), counter=1), host_time=0.01)
    _gen, pad, samples = hub.take_output()
    assert hub.combined_active is True
    assert pad.a and not pad.b
    extras = hub.extra_pads()
    assert len(extras) == 1
    solo = next(iter(extras.values()))
    assert solo.a and not solo.b  # down becomes A on the left grip
    assert 0 in samples and 1 in samples


def test_each_side_can_turn_another_quarter():
    from joycon2link.output.sideways import extra_quarter, remap_sideways_buttons, sideways_stick

    # Console grip is the default and must not move.
    assert extra_quarter("auto") == 0
    assert sideways_stick(Model.RIGHT, 0.0, 1.0, extra_quarter("auto")) == (1.0, 0.0)
    assert sideways_stick(Model.LEFT, 0.0, 1.0, extra_quarter("auto")) == (-1.0, 0.0)

    # One more quarter turn puts a right Joy-Con's stick "away" back on up.
    assert sideways_stick(Model.RIGHT, 0.0, 1.0, extra_quarter("cw")) == (0.0, 1.0)
    assert sideways_stick(Model.RIGHT, 0.0, 1.0, extra_quarter("ccw")) == (-0.0, -1.0)

    # The face cluster follows the stick: A starts east, so it lands south with
    # the console grip, west with one more clockwise turn, and stays east with one back.
    assert remap_sideways_buttons(Model.RIGHT, Button.A, 0) & Button.B
    assert remap_sideways_buttons(Model.RIGHT, Button.A, 1) & Button.Y
    assert remap_sideways_buttons(Model.RIGHT, Button.A, -1) & Button.A


def test_sideways_turn_is_saved_per_side(tmp_path):
    from joycon2link.config import AppConfig, dump_config, load_config

    cfg = AppConfig()
    cfg.sideways_l = "ccw"
    cfg.sideways_r = "cw"
    path = tmp_path / "joycon2link.toml"
    path.write_text(dump_config(cfg), encoding="utf-8")
    loaded = load_config(path)
    assert loaded.sideways_l == "ccw"
    assert loaded.sideways_r == "cw"
    bad = tmp_path / "bad.toml"
    bad.write_text('[sideways]\nl_turn = "sideways"\nr_turn = "cw"\n', encoding="utf-8")
    assert load_config(bad).sideways_l == "auto"


def test_steering_axis_moves_the_chosen_component_onto_roll():
    from joycon2link.output.sideways import steer_axis

    assert steer_axis((1.0, 2.0, 3.0), "roll") == (1.0, 2.0, 3.0)
    assert steer_axis((1.0, 2.0, 3.0), "pitch") == (3.0, 2.0, 1.0)
    assert steer_axis((1.0, 2.0, 3.0), "yaw") == (1.0, 3.0, 2.0)
    assert steer_axis((1.0, 2.0, 3.0), "pitch", True) == (3.0, 2.0, -1.0)


def test_hub_steers_a_sideways_pad_on_the_chosen_axis():
    from joycon2link.config import AppConfig
    from joycon2link.hub import Hub
    from joycon2link.protocol.ids import Model

    def report(left=(2048, 2048), right=(2048, 2048), gyro=(0, 0, 0)):
        data = bytearray(64)
        data[0:4] = (1).to_bytes(4, "little")

        def stick(x, y):
            return ((x & 0xFFF) | ((y & 0xFFF) << 12)).to_bytes(3, "little")

        data[0x0A:0x0D] = stick(*left)
        data[0x0D:0x10] = stick(*right)
        for index, value in enumerate(gyro):
            data[0x36 + 2 * index : 0x38 + 2 * index] = int(value).to_bytes(2, "little", signed=True)
        return bytes(data)

    address = "c8:91:43:9f:f2:32/p"
    # The stick's raw Y rate lands on pitch by default. Choosing "pitch" as the
    # steering axis moves it onto roll, which is where emulators steer from.
    for axis, checker in (("roll", lambda s: s.pitch), ("pitch", lambda s: s.roll)):
        cfg = AppConfig()
        cfg.modes[address] = "sideways"
        cfg.steer_l = axis
        hub = Hub(cfg)
        hub.attach(address, Model.LEFT, interval_ms=7.5, latency=0, supervision_ms=2000,
                   dle_tx_octets=251, mtu=247)
        # Let the gyro bias lock on a still pad, then spin one raw axis.
        for index in range(40):
            hub.on_report(address, report(gyro=(0, 0, 0)), host_time=index * 0.0075)
        for index in range(3):
            hub.on_report(address, report(gyro=(0, 3000, 0)), host_time=1.0 + index * 0.0075)
        _gen, _pad, samples = hub.take_output()
        sample = next(iter(samples.values()))
        assert abs(checker(sample)) > 1.0, (axis, sample.pitch, sample.yaw, sample.roll)


def test_wheel_derivation_finds_the_axis_that_separates_left_from_right():
    from joycon2link.output.wheel import WheelPose, derive

    level = WheelPose((0.0, -1.0, 0.0), (0.0, 0.0, 0.0))
    # Held with the rail down: tilting left and right moves X, not Z.
    left = WheelPose((0.7, -0.7, 0.0), (0.0, 0.0, 0.0))
    right = WheelPose((-0.7, -0.7, 0.0), (0.0, 0.0, 0.0))
    reading = derive(level, left, right)
    assert reading is not None
    assert reading.axis == "pitch"
    assert reading.invert is False
    assert reading.swing > 1.0

    # The mirrored grip steers the other way round, and that is the flip.
    swapped = derive(level, right, left)
    assert swapped is not None and swapped.invert is True

    # A grip that pivots in the button plane lands on roll instead.
    spin_left = WheelPose((0.0, -0.7, 0.7), (0.0, 0.0, 0.0))
    spin_right = WheelPose((0.0, -0.7, -0.7), (0.0, 0.0, 0.0))
    assert derive(level, spin_left, spin_right).axis == "roll"

    # Three identical poses are not a measurement.
    assert derive(level, level, level) is None


def test_hold_gesture_fires_once_and_only_after_the_hold_time():
    from joycon2link.input.mode_gesture import ModeGesture
    from joycon2link.protocol.report import Button

    both = int(Button.SL_L | Button.SR_L)
    gesture = ModeGesture(hold_s=1.0)
    assert gesture.feed(both, 0.0) is False
    assert gesture.feed(both, 0.5) is False
    assert gesture.feed(both, 1.05) is True
    # Still held: no second switch until it comes back up.
    assert gesture.feed(both, 2.0) is False
    assert gesture.feed(0, 2.1) is False
    assert gesture.feed(both, 2.2) is False
    assert gesture.feed(both, 3.4) is True
    # The other rail works the same way.
    other = ModeGesture(hold_s=0.5)
    assert other.feed(int(Button.SL_R | Button.SR_R), 0.0) is False
    assert other.feed(int(Button.SL_R | Button.SR_R), 0.6) is True
    # One rail button alone is not the gesture.
    solo = ModeGesture(hold_s=0.5)
    assert solo.feed(int(Button.SL_L), 0.0) is False
    assert solo.feed(int(Button.SL_L), 1.0) is False
