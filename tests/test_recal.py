import math

from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.input.recal import RecalGesture, clamp_hold
from joycon2link.protocol.ids import Model
from joycon2link.protocol.orient import apply_rotation, rotation_from_to
from joycon2link.protocol.report import Button
from joycon2link.protocol.rumble import rumble_steps


def _near(value, expected, tol=0.05):
    assert math.isclose(value, expected, abs_tol=tol), (value, expected)


def test_hold_threshold_suppresses_only_after_it_and_a_release_cancels():
    gesture = RecalGesture(hold_s=2.0, which="capture", countdown_s=3.0, sample_s=1.0)
    first = gesture.update(0.0, True, False, {})
    assert gesture.phase == "holding"
    assert first.suppress_capture is False
    early = gesture.update(1.9, False, False, {})
    assert gesture.phase == "idle"
    assert early.notice == ""
    gesture.update(2.0, True, False, {})
    assert gesture.phase == "holding"
    crossed = gesture.update(4.0, True, False, {})
    assert gesture.phase == "countdown"
    assert crossed.suppress_capture is True
    assert crossed.suppress_c is False
    assert crossed.rumble == "tick"
    assert "3" in crossed.notice or "Recalibrate" in crossed.notice
    # Letting go does not cancel the countdown.
    assert gesture.update(4.2, False, False, {}).phase == "countdown"


def test_passthrough_keeps_the_button_and_both_needs_both():
    passthrough = RecalGesture(hold_s=0.5, which="either", passthrough=True, countdown_s=3)
    passthrough.update(0.0, True, False, {})
    event = passthrough.update(0.5, True, False, {})
    assert event.phase == "countdown"
    assert event.suppress_capture is False
    both = RecalGesture(hold_s=0.5, which="both")
    assert both.update(0.0, True, False, {}).phase == "idle"
    both.update(0.0, True, True, {})
    assert both.update(0.5, True, True, {}).phase == "countdown"
    assert both.update(0.5, True, True, {}).suppress_capture is True
    assert clamp_hold(0.1) == 0.5
    assert clamp_hold(9) == 5.0


def test_still_sample_accepts_and_motion_rejects():
    still = ((0.2, -0.1, 0.05), (0.0, -1.0, 0.0))
    gesture = RecalGesture(hold_s=0.5, countdown_s=1.0, sample_s=1.0, min_samples=4)
    gesture.force_countdown(0.0)
    gesture.update(1.0, False, False, {"left": still})
    assert gesture.phase == "sampling"
    accepted = None
    for step in range(1, 8):
        event = gesture.update(1.0 + step * 0.2, False, False, {"left": still})
        if event.rumble == "accept":
            accepted = event
    assert accepted is not None and accepted.biases is not None and accepted.aligns is not None
    _near(accepted.biases["left"][0], 0.2, 1e-6)
    _near(accepted.aligns["left"][1], -1.0, 1e-6)

    shaken = RecalGesture(hold_s=0.5, countdown_s=1.0, sample_s=0.5, min_samples=2)
    shaken.force_countdown(0.0)
    moved = ((40.0, 0.0, 0.0), (0.0, -1.0, 0.0))
    shaken.update(1.0, False, False, {"left": moved})
    rejected = shaken.update(1.6, False, False, {"left": moved})
    assert rejected.rumble == "reject"
    assert rejected.biases is None
    assert "not changed" in rejected.notice.lower() or "Moved" in rejected.notice


def test_flat_alignment_and_rumble_patterns():
    matrix = rotation_from_to((0.0, 0.0, 1.0), (0.0, -1.0, 0.0))
    aligned = apply_rotation(matrix, (0.0, 0.0, 1.0))
    _near(aligned[0], 0.0)
    _near(aligned[1], -1.0)
    _near(aligned[2], 0.0)
    same = apply_rotation(rotation_from_to((0.0, -1.0, 0.02), (0.0, -1.0, 0.0)), (0.0, -1.0, 0.02))
    _near(same[1], -1.0)
    assert len(rumble_steps("reject")) > len(rumble_steps("tick"))
    assert rumble_steps("tick")[-1][1] == 0
    assert rumble_steps("reject")[0][1] > rumble_steps("tick")[0][1]


def _report(buttons=0, accel=(0, 0, 4096), gyro=(0, 0, 0), counter=1):
    data = bytearray(64)
    data[0:4] = int(counter).to_bytes(4, "little")
    data[4:8] = int(buttons).to_bytes(4, "little")
    value = (2048 & 0xFFF) | ((2048 & 0xFFF) << 12)
    data[0x0A:0x10] = value.to_bytes(3, "little") * 2
    for index, axis in enumerate(accel):
        data[0x30 + 2 * index : 0x32 + 2 * index] = int(axis).to_bytes(2, "little", signed=True)
    for index, axis in enumerate(gyro):
        data[0x36 + 2 * index : 0x38 + 2 * index] = int(axis).to_bytes(2, "little", signed=True)
    return bytes(data)


def test_hub_hold_resets_bias_and_makes_the_pose_flat():
    cfg = AppConfig(recal_hold_s=0.5, recal_buttons="capture", recal_passthrough=False)
    hub = Hub(cfg)
    hub.gesture.countdown_s = 0.3
    hub.gesture.sample_s = 0.25
    hub.gesture.min_samples = 4
    clock = {"t": 0.0}
    hub.clock = lambda: clock["t"]
    address = "aa:bb:cc:dd:ee:02"
    hub.attach(
        address, Model.LEFT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247
    )
    counter = {"n": 1}

    def send(buttons, accel=(0, 4096, 0), gyro=(80, 0, 0)):
        hub.on_report(address, _report(buttons, accel, gyro, counter["n"]), host_time=clock["t"])
        counter["n"] += 1

    send(int(Button.CAPTURE))
    assert hub.take_output()[1].capture
    clock["t"] = 0.49
    send(int(Button.CAPTURE))
    assert hub.gesture.phase == "holding"
    assert hub.take_output()[1].capture
    clock["t"] = 0.5
    send(int(Button.CAPTURE))
    assert hub.gesture.phase == "countdown"
    assert not hub.take_output()[1].capture
    assert "Recalibrate" in hub.snapshot().notice
    assert ("rumble", "tick") in hub.feedback_log
    assert ("led", 0x0F) in hub.feedback_log
    clock["t"] = 0.8
    send(0)
    assert hub.gesture.phase == "sampling"
    for step in range(6):
        clock["t"] = 0.84 + step * 0.03
        send(0)
    clock["t"] = 1.2
    send(0)
    assert hub.gesture.phase == "idle"
    assert "flat" in hub.snapshot().notice.lower()
    assert ("rumble", "accept") in hub.feedback_log
    live = hub.controllers[address]
    assert live.gyro.ready
    assert live.orient is not None
    assert abs(live.gyro.bias[0]) > 1.0
    clock["t"] = 1.3
    send(0)
    motion = hub.controllers[address].last_motion
    assert motion is not None
    _near(motion.accel_g[0], 0.0)
    _near(motion.accel_g[1], -1.0)
    _near(motion.accel_g[2], 0.0)


def test_hub_rejects_a_moving_controller():
    hub = Hub(AppConfig(recal_buttons="c"))
    hub.gesture.countdown_s = 0.2
    hub.gesture.sample_s = 0.2
    hub.gesture.min_samples = 2
    clock = {"t": 0.0}
    hub.clock = lambda: clock["t"]
    address = "aa:bb:cc:dd:ee:01"
    hub.attach(
        address, Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247
    )
    hub.request_recal()
    assert hub.gesture.phase == "countdown"
    clock["t"] = 0.2
    hub.on_report(
        address,
        _report(0, accel=(0, 0, 4096), gyro=(20000, 0, 0), counter=1),
        host_time=0.2,
    )
    assert hub.gesture.phase == "sampling"
    clock["t"] = 0.5
    hub.on_report(
        address,
        _report(0, accel=(0, 0, 4096), gyro=(20000, 0, 0), counter=2),
        host_time=0.5,
    )
    assert hub.gesture.phase == "idle"
    assert "not changed" in hub.snapshot().notice.lower()
    assert ("rumble", "reject") in hub.feedback_log
    assert hub.controllers[address].orient is None
