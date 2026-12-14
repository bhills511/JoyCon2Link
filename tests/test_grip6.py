"""Grip Preview 6: Steam-friendly hiding and the virtual Xbox pad policy."""

import json
import os
import time

from joycon2link.config import AppConfig, load_config
from joycon2link.hub import Hub
from joycon2link.input import hidhide_auto
from joycon2link.input.hidhide_auto import SETUP_NEEDED, HidHideManager, is_joycon_instance
from joycon2link.output.steam_watch import SteamWatch, virtual_pad_allowed
from joycon2link.protocol.ids import Model
from joycon2link.setup.hidhide_helper import HELPER_PS1, INSTALL_PS1, RUN_HIDDEN_VBS

LEFT = r"HID\VID_057E&PID_2067&MI_00\8&1A2B3C&0&0000"
RIGHT = r"HID\VID_057E&PID_2066&MI_00\8&4D5E6F&0&0000"


class FakeSystem:
    """Stands in for schtasks + the elevated helper."""

    def __init__(self, base, *, task=True, answer=True, hidden=(LEFT, RIGHT), ok=True):
        self.base = base
        self.task = task
        self.answer = answer
        self.hidden = list(hidden)
        self.ok = ok
        self.calls = []
        self.requests = []

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        if argv[:2] == ["schtasks", "/query"]:
            return (0 if self.task else 1), ""
        if argv[:2] == ["schtasks", "/run"] or argv[0] == "powershell.exe":
            req = json.loads((self.base / "request.json").read_text(encoding="utf-8"))
            self.requests.append(req)
            if self.answer:
                hidden = self.hidden if req["action"] == "apply" else []
                (self.base / "result.json").write_text(
                    json.dumps({"id": req["id"], "ok": self.ok, "message": "fake", "hidden": hidden}),
                    encoding="utf-8")
            return 0, ""
        return 1, "unexpected"


def manager(tmp_path, system=None, **kw):
    cfg = kw.pop("cfg", None) or AppConfig()
    system = system or FakeSystem(tmp_path / "state")
    m = HidHideManager(cfg, runner=system, elevated=kw.pop("elevated", False), platform="win32",
                       exe=r"C:\JC2L\JoyCon2Link.exe", base=tmp_path / "state",
                       saved=tmp_path / "saved.json", cli=kw.pop("cli", True), sleep=lambda s: None, **kw)
    return m, system


def test_joycon_instance_paths_match_only_switch2_controllers():
    assert is_joycon_instance(LEFT) and is_joycon_instance(RIGHT)
    assert is_joycon_instance(r"HID\{00001124-0000-1000-8000-00805f9b34fb}_VID&0002057E_PID&2069\9&1")
    assert not is_joycon_instance(r"HID\VID_057E&PID_2009&MI_00\8&1")  # Switch 1 Pro Controller
    assert not is_joycon_instance(r"HID\VID_045E&PID_028E\1")
    assert not is_joycon_instance("")


def test_defaults_hide_on_and_pad_auto():
    cfg = AppConfig()
    assert cfg.hide_joycons is True
    assert cfg.virtual_with_direct == "auto"
    assert cfg.direct_virtual is False


def test_config_round_trip_and_legacy_direct_virtual(tmp_path):
    from joycon2link.config import dump_config

    path = tmp_path / "c.toml"
    cfg = AppConfig()
    cfg.hide_joycons = False
    cfg.virtual_with_direct = "off"
    path.write_text(dump_config(cfg), encoding="utf-8")
    back = load_config(path)
    assert back.hide_joycons is False and back.virtual_with_direct == "off"
    old = tmp_path / "old.toml"
    old.write_text("[players]\ndirect_virtual = true\n", encoding="utf-8")
    assert load_config(old).virtual_with_direct == "on"
    old.write_text("[players]\nvirtual_with_direct = \"bogus\"\n", encoding="utf-8")
    assert load_config(old).virtual_with_direct == "auto"
    old.write_text("[hid]\n", encoding="utf-8")
    assert load_config(old).hide_joycons is True


def test_apply_through_the_task_hides_and_reports(tmp_path):
    m, system = manager(tmp_path, steam=lambda: True)
    seen = []
    m.on_status = seen.append
    assert m.apply()
    assert ["schtasks", "/run", "/tn", hidhide_auto.TASK_FULL] in system.calls
    req = system.requests[-1]
    assert req["action"] == "apply" and req["exe"].endswith("JoyCon2Link.exe") and req["restart_new"] is True
    assert m.applied and m.hidden == [LEFT, RIGHT]
    assert m.status.startswith("hidden from other apps (2 Joy-Con node(s)")
    assert seen == [m.status]


def test_needs_one_time_setup_without_task(tmp_path):
    m, system = manager(tmp_path, FakeSystem(tmp_path / "state", task=False))
    assert not m.apply()
    assert m.status == SETUP_NEEDED
    assert system.requests == []


def test_hidhide_missing_and_setting_off(tmp_path):
    m, system = manager(tmp_path, cli=False)
    assert not m.apply()
    assert "HidHide is not installed" in m.status
    cfg = AppConfig()
    cfg.hide_joycons = False
    m, system = manager(tmp_path, cfg=cfg)
    assert not m.apply()
    assert m.status == "not hidden: setting is off" and system.calls == []


def test_elevated_runs_helper_directly(tmp_path):
    m, system = manager(tmp_path, elevated=True)
    assert m.apply()
    ps = [c for c in system.calls if c[0] == "powershell.exe"]
    assert ps and "-File" in ps[0] and ps[0][ps[0].index("-StateDir") + 1] == str(tmp_path / "state")
    assert (tmp_path / "state" / "hidhide-helper.ps1").read_text(encoding="utf-8") == HELPER_PS1
    assert not any(c[:2] == ["schtasks", "/run"] for c in system.calls)


def test_helper_timeout_and_failure_are_reported(tmp_path):
    m, _ = manager(tmp_path, FakeSystem(tmp_path / "state", answer=False))
    m.RESULT_TIMEOUT_S = 0.05
    assert not m.apply()
    assert m.status == "not hidden: helper did not answer in time"
    m, _ = manager(tmp_path, FakeSystem(tmp_path / "state", ok=False))
    assert not m.apply() and m.status == "not hidden: fake" and not m.applied


def test_restore_only_when_something_to_undo(tmp_path):
    m, system = manager(tmp_path)
    assert m.restore()
    assert system.calls == []
    m.apply()
    assert m.restore()
    assert system.requests[-1]["action"] == "restore"
    assert not m.applied and m.status.startswith("not hidden: HidHide restored")


def test_crash_residue_is_restored_on_start_when_off(tmp_path):
    cfg = AppConfig()
    cfg.hide_joycons = False
    m, system = manager(tmp_path, cfg=cfg)
    (tmp_path / "saved.json").write_text("{}", encoding="utf-8")
    m.startup()
    assert [r["action"] for r in system.requests] == ["restore"]


def test_startup_applies_and_shutdown_restores(tmp_path):
    m, system = manager(tmp_path)
    m.startup()
    m.shutdown()
    assert [r["action"] for r in system.requests] == ["apply", "restore"]


def test_reenumeration_is_debounced(tmp_path):
    m, system = manager(tmp_path)
    m.DEBOUNCE_S = 0.05
    for _ in range(5):
        m.schedule_apply(Model.LEFT)
    time.sleep(0.4)
    assert [r["action"] for r in system.requests] == ["apply"]


def test_hub_calls_enumeration_hook_on_new_usb_hand_only():
    hub = Hub(AppConfig())
    seen = []
    hub.on_grip_enumerated = seen.append
    hub.usb_seen(Model.LEFT, True)
    hub.usb_seen(Model.LEFT, True)
    hub.usb_seen(Model.LEFT, False)
    hub.usb_seen(Model.LEFT, True)
    assert seen == [Model.LEFT, Model.LEFT]


def test_helper_script_is_narrow_and_restores_only_its_changes():
    assert "VID_057E&PID_(2066|2067|2069|2073)" in HELPER_PS1
    assert "'joycon2link.exe', 'python.exe', 'pythonw.exe'" in HELPER_PS1
    assert "-notcontains $p) { Invoke-Cli @('--dev-unhide'" in HELPER_PS1
    assert "-notcontains $a) { Invoke-Cli @('--app-unreg'" in HELPER_PS1
    assert "--dev-all" in HELPER_PS1 and '-join "`n"' in HELPER_PS1
    assert "-RunLevel Highest" in INSTALL_PS1 and "JoyCon2Link\\HidHide" in INSTALL_PS1
    assert "hidhide-helper.ps1" in RUN_HIDDEN_VBS


def test_virtual_pad_policy_matrix():
    assert virtual_pad_allowed(False, "off", False)  # no Lichii Direct: always a pad
    assert virtual_pad_allowed(True, "on", False)
    assert not virtual_pad_allowed(True, "off", True)
    assert virtual_pad_allowed(True, "auto", True)
    assert not virtual_pad_allowed(True, "auto", False)


def test_steam_watch_follows_probe():
    state = [False]
    w = SteamWatch(probe=lambda: state[0], interval_s=0.02).start()
    assert w.running is False
    state[0] = True
    time.sleep(0.2)
    assert w.running is True
    w.stop()


def test_settings_page_hide_toggle_and_pad_mode(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QWidget

    from joycon2link.ui.gui import SettingsPage

    class Owner(QWidget):
        def apply_layout_hotkey(self):
            pass

        def _close_settings(self):
            pass

    class Cloak:
        status = SETUP_NEEDED
        enabled = []

        def set_enabled(self, value):
            self.enabled.append(value)

    app = QApplication.instance() or QApplication([])
    cfg = AppConfig()
    cfg.config_path = tmp_path / "joycon2link.toml"
    hub = Hub(cfg)
    hub.cloak = Cloak()
    page = SettingsPage(hub, Owner())
    assert page.hide_joycons.text() == "Hide Joy-Cons from other apps (Steam-friendly)"
    assert page.hide_joycons.isChecked()
    assert page.virtual_mode.currentData() == "auto"
    assert "setup needed" in page.hide_status.text()
    page.hide_joycons.setChecked(False)
    page.virtual_mode.setCurrentIndex(page.virtual_mode.findData("on"))
    page._save()
    assert hub.cloak.enabled == [False]
    back = load_config(cfg.config_path)
    assert back.hide_joycons is False and back.virtual_with_direct == "on" and back.direct_virtual is True
