"""Saved grip profiles and the hold-to-switch gesture, through the hub."""

from __future__ import annotations

import pathlib
import types

import pytest

from joycon2link.config import load_config, save_config
from joycon2link.hub import Hub
from joycon2link.input.mode_gesture import ModeGesture
from joycon2link.protocol import report as report_mod
from joycon2link.protocol.ids import Model
from joycon2link.protocol.report import Button


def fake_report(buttons: int) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        buttons=buttons,
        counter=1,
        battery_mv=4000,
        charging_state="full",
        left_stick=None,
        right_stick=None,
        accel=None,
        gyro=None,
        mouse=None,
    )


def make_hub(tmp_path: pathlib.Path) -> Hub:
    cfg = load_config(None)
    cfg.config_path = tmp_path / "joycon2link.toml"
    hub = Hub(cfg)
    hub.attach(
        "ac:00:00:00:00:01",
        Model.LEFT,
        interval_ms=15,
        latency=1,
        supervision_ms=500,
        dle_tx_octets=None,
        mtu=None,
    )
    return hub


def test_gesture_fires_once_per_hold() -> None:
    gesture = ModeGesture(1.0, "sl+sr")
    down = int(Button.SL_L | Button.SR_L)
    assert gesture.feed(down, 0.0) is False
    assert gesture.feed(down, 0.5) is False
    assert gesture.feed(down, 1.0) is True
    assert gesture.feed(down, 2.0) is False
    assert gesture.feed(0, 2.1) is False
    assert gesture.feed(down, 3.0) is False


def test_profile_carries_the_grip(tmp_path: pathlib.Path) -> None:
    from joycon2link.ble.address import canonical_key

    hub = make_hub(tmp_path)
    key = canonical_key("ac:00:00:00:00:01")
    hub.cfg.modes = {key: "sideways"}
    hub.cfg.sideways_l = "ccw"
    hub.save_profile("kart")
    assert hub.cfg.profiles["kart"]["left"] == "sideways"

    hub.cfg.modes = {key: "single"}
    hub.apply_profile("kart")
    assert hub.cfg.modes[key] == "sideways"

    hub.apply_profile("dual")
    assert hub.cfg.modes[key] == "dual"


def test_profile_round_trip(tmp_path: pathlib.Path) -> None:
    hub = make_hub(tmp_path)
    hub.cfg.player_layout = "dual"
    hub.cfg.sideways_r = "cw"
    hub.cfg.steer_r = "yaw"
    hub.cfg.steer_invert_r = True
    hub.save_profile("kart")
    assert hub.cfg.active_profile == "kart"
    saved = hub.cfg.profiles["kart"]
    assert saved["turn_r"] == "cw"
    assert saved["steer_r"] == "yaw"
    assert saved["invert_r"] is True

    hub.cfg.sideways_r = "auto"
    hub.cfg.steer_r = "roll"
    hub.cfg.steer_invert_r = False
    assert hub.apply_profile("kart") == "Kart"
    assert hub.cfg.sideways_r == "cw"
    assert hub.cfg.steer_r == "yaw"
    assert hub.cfg.steer_invert_r is True

    assert hub.toggle_game_mode() == "Dual"
    assert hub.cfg.active_profile == ""
    assert hub.toggle_game_mode() == "Kart"
    assert hub.cfg.active_profile == "kart"


def test_profile_survives_a_save_and_load(tmp_path: pathlib.Path) -> None:
    hub = make_hub(tmp_path)
    hub.cfg.sideways_r = "ccw"
    hub.save_profile("kart")
    save_config(hub.cfg.config_path, hub.cfg)
    again = load_config(hub.cfg.config_path)
    assert again.active_profile == "kart"
    assert again.profiles["kart"]["turn_r"] == "ccw"
    assert again.mode_hold_s == hub.cfg.mode_hold_s


def test_hold_switches_grip(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = make_hub(tmp_path)
    hub.cfg.player_layout = "dual"
    hub.mode_gesture.hold_s = 1.0
    hub.save_profile("kart")
    hub.cfg.active_profile = ""
    hub.cfg.player_layout = "dual"

    down = int(Button.SL_L | Button.SR_L)
    monkeypatch.setattr(report_mod, "parse_input_report", lambda *a, **k: fake_report(down))
    monkeypatch.setattr("joycon2link.hub.parse_input_report", lambda *a, **k: fake_report(down))

    hub.on_report("ac:00:00:00:00:01", b"\x00", host_time=30.0)
    hub.on_report("ac:00:00:00:00:01", b"\x00", host_time=30.4)
    assert hub.cfg.active_profile == ""
    hub.on_report("ac:00:00:00:00:01", b"\x00", host_time=31.2)
    assert hub.cfg.active_profile == "kart"
