"""Grip Preview 9: focus-aware hand-off between Lichii Direct and the Xbox pad."""

from pathlib import Path

from joycon2link.config import AppConfig, load_config, save_config
from joycon2link.output import focus as f
from joycon2link.output.pad import PadState

HOME, CAPTURE, A = f.HOME, f.CAPTURE, 0x00000008


class Rig:
    def __init__(self, exe="Lichii-Direct-JC2L-Grip9.exe", steam=True):
        self.t = 100.0
        self.exe = exe
        self.steam = steam
        self.h = f.FocusHandoff(steam=lambda: self.steam, foreground=lambda: self.exe,
                                clock=lambda: self.t)
        self.h.poll(force=True)

    def step(self, dt):
        self.t += dt

    def right(self, buttons):
        self.h.observe(1, buttons)

    def left(self, buttons):
        self.h.observe(0, buttons)

    def focus(self, exe):
        self.exe = exe
        self.step(1.0)
        self.h.poll()


def full():
    return PadState(a=True, home=False, left_stick=(0.5, -0.5), zr=True)


def test_lichii_name_matching():
    for name in ("lichii.exe", "Lichii-Direct-MotionPreview6-Current.exe", "LICHII-DIRECT.EXE",
                 r"C:\Games\Lichii\Lichii-Direct-JC2L-Grip9.exe"):
        assert f.is_lichii_exe(name)
    for name in (None, "", "steam.exe", "steamwebhelper.exe", "eden.exe", "mylichii.exe"):
        assert not f.is_lichii_exe(name)


def test_handoff_only_with_direct():
    assert f.handoff_active(True, True)
    assert not f.handoff_active(True, False)
    assert not f.handoff_active(False, True)


def test_lichii_in_front_direct_live_pad_idle():
    rig = Rig()
    assert rig.h.route == f.ROUTE_LICHII
    assert rig.h.direct_live()
    assert rig.h.direct_buttons(A) == A
    assert rig.h.filter_pad(full()) == PadState()


def test_other_window_pad_live_direct_neutral():
    rig = Rig(exe="steamwebhelper.exe")
    assert rig.h.route == f.ROUTE_PAD
    assert rig.h.direct_buttons(A) is None
    state = full()
    assert rig.h.filter_pad(state) is state
    combined, devices = rig.h.filter_targets(state, {"x": state})
    assert combined is state and devices["x"] is state


def test_home_tap_sends_guide_and_opens_overlay_then_back():
    rig = Rig()
    rig.right(HOME)
    # Home itself never reaches Lichii while Steam runs, and no Guide yet while held.
    assert rig.h.direct_buttons(HOME | A) == A
    assert not rig.h.filter_pad(PadState(home=True)).home
    rig.step(0.1)
    rig.right(0)
    assert rig.h.route == f.ROUTE_OVERLAY
    assert rig.h.filter_pad(full()).home
    assert rig.h.filter_pad(full()).a  # overlay can be navigated with the full pad
    assert rig.h.direct_buttons(A) is None
    rig.step(f.GUIDE_TAP_S + 0.01)
    assert not rig.h.filter_pad(full()).home
    rig.right(HOME)
    assert not rig.h.filter_pad(PadState(home=True)).home  # held Home is not a raw Guide
    rig.step(0.1)
    rig.right(0)
    assert rig.h.route == f.ROUTE_LICHII
    assert rig.h.filter_pad(full()).home  # the Guide tap that closes the overlay
    assert not rig.h.filter_pad(full()).a
    assert rig.h.direct_buttons(A) == A


def test_long_home_returns_to_lichii_without_guide():
    rig = Rig()
    rig.right(HOME); rig.step(0.1); rig.right(0)
    rig.step(1.0)
    assert rig.h.route == f.ROUTE_OVERLAY
    rig.right(HOME); rig.step(f.HOME_LONG_S + 0.1); rig.right(0)
    assert rig.h.route == f.ROUTE_LICHII
    assert not rig.h.guide_active()
    # Long press from Lichii itself does nothing.
    rig.right(HOME); rig.step(f.HOME_LONG_S + 0.1); rig.right(0)
    assert rig.h.route == f.ROUTE_LICHII and not rig.h.guide_active()


def test_capture_home_is_switch_home_in_lichii():
    rig = Rig()
    rig.left(CAPTURE)
    rig.right(HOME)
    assert rig.h.direct_buttons(HOME | CAPTURE) == HOME
    rig.step(0.1)
    rig.right(0)
    assert rig.h.route == f.ROUTE_LICHII and not rig.h.guide_active()


def test_without_steam_home_goes_to_lichii():
    rig = Rig(steam=False)
    rig.right(HOME); rig.step(0.1)
    assert rig.h.direct_buttons(HOME) == HOME
    rig.right(0)
    assert rig.h.route == f.ROUTE_LICHII and not rig.h.guide_active()


def test_overlay_ends_on_focus_change_and_steam_exit():
    rig = Rig()
    rig.right(HOME); rig.step(0.1); rig.right(0)
    assert rig.h.route == f.ROUTE_OVERLAY
    rig.focus("explorer.exe")
    assert rig.h.route == f.ROUTE_PAD
    rig.focus("lichii.exe")
    assert rig.h.route == f.ROUTE_LICHII
    rig.right(HOME); rig.step(0.1); rig.right(0)
    assert rig.h.route == f.ROUTE_OVERLAY
    rig.steam = False
    rig.right(0)
    assert rig.h.route == f.ROUTE_LICHII


def test_guide_lands_on_combined_pad_only():
    rig = Rig()
    rig.right(HOME); rig.step(0.1); rig.right(0)
    rig.focus("lichii.exe")  # same window: overlay state is kept
    rig.t -= 1.0
    combined, devices = rig.h.filter_targets(full(), {"solo": full()})
    assert combined.home and not devices["solo"].home
    _, devices = rig.h.filter_targets(None, {"solo": full()})
    assert devices["solo"].home


def test_foreground_poll_is_throttled():
    calls = []
    h = f.FocusHandoff(foreground=lambda: calls.append(1) or "lichii.exe", clock=lambda: 5.0)
    for _ in range(50):
        h.observe(1, 0)
    assert len(calls) == 1


def test_config_round_trip(tmp_path):
    assert AppConfig().focus_handoff is True
    path = tmp_path / "settings.toml"
    save_config(path, AppConfig(focus_handoff=False))
    assert load_config(path).focus_handoff is False
    save_config(path, AppConfig())
    assert load_config(path).focus_handoff is True


def test_app_and_hub_are_wired():
    src = Path(__file__).resolve().parents[1] / "src" / "joycon2link"
    app = (src / "app.py").read_text()
    hub = (src / "hub.py").read_text()
    assert "focus.filter_targets(combined, devices)" in app
    assert "handoff_active(cfg.focus_handoff, direct_active)" in app
    assert "focus.direct_buttons(buttons)" in hub
    assert "self.focus.direct_live()" in hub


def test_hub_sends_neutral_direct_when_other_window(monkeypatch):
    from unittest.mock import Mock
    from joycon2link.hub import Hub
    hub = Hub(AppConfig())
    hub.direct = Mock()
    rig = Rig(exe="explorer.exe")
    hub.focus = rig.h
    assert hub.focus.direct_buttons(A) is None
