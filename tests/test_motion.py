import math

from joycon2link.protocol.gyro_cal import GyroCalibrator
from joycon2link.protocol.ids import ACCEL_LSB_PER_G, GYRO_DPS_PER_LSB
from joycon2link.protocol.motion import MotionConfig, convert_motion, rotate_z
from joycon2link.protocol.sticks import StickCalibrator, stick_byte


def test_flat_face_up_is_negative_y():
    sample = convert_motion((0, 0, 4096), (0, 0, 0))
    assert sample.accel_g[0] == 0
    assert sample.accel_g[1] == -1
    assert sample.accel_g[2] == 0


def test_nose_up_is_negative_z():
    # Raw -Y. Hardware tip-up is the opposite sample (raw +Y, wire z = +1).
    # This vector is that pose inverted: wire Z goes to -1.
    sample = convert_motion((0, -4096, 0), (0, 0, 0))
    assert sample.accel_g == (0.0, 0.0, -1.0)


def test_hardware_tip_up_is_positive_z():
    # Joy-Con 2, tip up: the accelerometer reads +Y and the wire reads z=+1.
    sample = convert_motion((0, 4096, 0), (0, 0, 0))
    assert sample.accel_g == (0.0, 0.0, 1.0)


def test_gravity_toward_controller_right_is_positive_left_axis():
    sample = convert_motion((-4096, 0, 0), (0, 0, 0))
    assert sample.accel_g == (1.0, 0.0, 0.0)


def test_one_g_scale_and_gyro_scale():
    sample = convert_motion((0, 0, int(ACCEL_LSB_PER_G)), (1000, 0, 0))
    assert sample.accel_g[1] == -1
    # Pseudovector map: pitch = +gyro X.
    assert math.isclose(sample.pitch_dps, 1000 * GYRO_DPS_PER_LSB)


def test_gyro_gain_scales_rate():
    plain = convert_motion((0, 0, 4096), (0, 2000, 0))
    gained = convert_motion((0, 0, 4096), (0, 2000, 0), MotionConfig(gyro_gain=2.0))
    assert math.isclose(gained.roll_dps, plain.roll_dps * 2)


def test_bias_is_removed_before_the_wire_map():
    bias = (1.0, 0.0, 0.0)
    sample = convert_motion((0, 0, 4096), (0, 0, 0), gyro_bias_dps=bias)
    # Body gyro X of 0 minus bias 1 °/s, pitch takes +X, so pitch is -1.
    assert math.isclose(sample.pitch_dps, -1.0)


def test_sideways_quarter_turns_preserve_magnitude_and_invert():
    vector = (0.2, -0.4, 0.9)
    turned = rotate_z(vector, 1)
    assert math.isclose(math.dist((0, 0, 0), turned), math.dist((0, 0, 0), vector))
    assert rotate_z(turned, -1) == vector
    assert rotate_z(vector, 4) == vector


def test_sideways_changes_a_single_hand():
    upright = convert_motion((4096, 0, 0), (0, 0, 0), sideways_quarter=0)
    turned = convert_motion((4096, 0, 0), (0, 0, 0), sideways_quarter=1)
    assert upright.accel_g != turned.accel_g


def test_gyro_calibrator_locks_after_a_still_window():
    cal = GyroCalibrator(window=240, threshold_dps=2.4)
    for _ in range(239):
        assert not cal.ready
        cal.correct((0.4, -0.2, 0.1))
    corrected = cal.correct((0.4, -0.2, 0.1))
    assert cal.ready
    assert math.isclose(corrected[0], 0.0, abs_tol=1e-9)
    # A real flick clears the window and does not adopt that sample as bias.
    flicked = cal.correct((40.0, 0.0, 0.0))
    assert flicked[0] > 30
    assert len(cal._samples) == 0


def test_stick_centre_and_full_scale():
    cal = StickCalibrator(seed_span=1000, deadzone=0.0, rim=0.0, still_samples=5, still_spread=80)
    for _ in range(5):
        assert cal.apply(2000, 2100) == (0.0, 0.0) or cal.center is None
    assert cal.center == (2000, 2100)
    right, up = cal.apply(3000, 2100)
    assert math.isclose(right, 1.0)
    assert up == 0.0
    assert stick_byte(0.0) == 128
    assert stick_byte(1.0) == 255
    assert stick_byte(-1.0) == 0
