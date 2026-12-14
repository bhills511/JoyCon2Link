"""Grip Preview 8: helper release matching, release budget, USB init after a release."""

import json
import os
import re
import shutil
import subprocess
import tempfile

import pytest

from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.input import grip_cmd
from joycon2link.input.grip_cmd import GripBulk, led_command, start_output
from joycon2link.input.grip_usb import GripWatcher
from joycon2link.input.hidhide_auto import HELPER_VERSION, HidHideManager
from joycon2link.protocol.ids import PRODUCT_LEFT, PRODUCT_RIGHT, Model
from joycon2link.setup.hidhide_helper import HELPER_PS1, INSTALL_PS1, RUN_HIDDEN_VBS

LEFT_MI01 = r"USB\VID_057E&PID_2067&MI_01\8&4DDE51B&0&0001"
RIGHT_MI01 = r"USB\VID_057E&PID_2066&MI_01\8&313C37B1&0&0001"
NODES = [LEFT_MI01, RIGHT_MI01,
         r"USB\VID_057E&PID_2066&MI_00\8&313C37B1&0&0000",
         r"HID\VID_057E&PID_2066&MI_00\9&15292423&0&0000",
         r"USB\VID_057E&PID_2068\6&20D6D90&0&3",
         r"USB\VID_057E&PID_2009&MI_01\1&2&3"]


# ---- helper script: PowerShell syntax and matching ---------------------------------

def test_helper_matches_vendor_nodes_without_regex_escapes():
    assert "-match '^USB" not in HELPER_PS1
    assert "$vendorPrefix = 'USB" + chr(92) + "VID_057E&PID_'" in HELPER_PS1
    assert "$vendorMid = '&MI_01" + chr(92) + "'" in HELPER_PS1
    assert "'dryrun_release'" in HELPER_PS1 and "'dryrun_scripts'" in HELPER_PS1
    release = HELPER_PS1.split("'release_vendor' {")[1].split("'dryrun_release'")[0]
    assert "Get-VendorTargets" in release and "/restart-device" in release
    assert "MI_00" not in release


def _powershell():
    for name in ("pwsh", "powershell"):
        found = shutil.which(name)
        if found:
            return found
    return None


@pytest.mark.skipif(_powershell() is None, reason="PowerShell not installed")
def test_helper_scripts_parse_and_match_real_style_instance_ids():
    ps = _powershell()
    with tempfile.TemporaryDirectory() as folder:
        for name, text in (("helper.ps1", HELPER_PS1), ("install.ps1", INSTALL_PS1)):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
                fh.write(text)
        parse = ("$bad=0; foreach ($f in 'helper.ps1','install.ps1') { $e=$null; "
                 "[System.Management.Automation.Language.Parser]::ParseFile((Join-Path '%s' $f),[ref]$null,[ref]$e) | Out-Null; "
                 "$bad += @($e).Count; $e | ForEach-Object { $_.Message } }; 'PARSE ' + $bad" % folder.replace("'", "''"))
        out = subprocess.run([ps, "-NoProfile", "-Command", parse], capture_output=True, text=True, timeout=60).stdout
        assert "PARSE 0" in out, out
        # load the helper's function definitions only, then feed sample ids
        body = "$StateDir = '.'\n" + re.sub(r"(?m)^param\(.*$", "", HELPER_PS1.split("$id = ''")[0])
        script = body + "\nforeach ($n in @(%s)) { $r = Get-VendorPid $n; 'PID ' + $n + ' = ' + $r }\n" % (
            ", ".join("'" + n.replace("'", "''") + "'" for n in NODES))
        path = os.path.join(folder, "match.ps1")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(script)
        done = subprocess.run([ps, "-NoProfile", "-File", path], capture_output=True, text=True, timeout=60)
        text = done.stdout + done.stderr
        assert "PID " + LEFT_MI01 + " = 8295" in text, text
        assert "PID " + RIGHT_MI01 + " = 8294" in text, text
        for other in NODES[2:4] + NODES[4:5]:
            assert "PID " + other + " = \n" in text + "\n" or "PID " + other + " = " + os.linesep in text + os.linesep, (other, text)
            # a Switch 1 product id is recognised as a vendor node but never a release target (allow list)
            script2 = body + "\n'ALLOWED ' + (@(Get-VendorTargets @(0x2009, 0x2066, 0x2067)) -join ' | ')\n'TARGETS ' + (@(Get-VendorTargets @(0x2067)) -join ' | ')\n"
            path2 = os.path.join(folder, "targets.ps1")
            # the sample list has no real devices: feed Get-PnpDevice a stub
            stub = "function Get-PnpDevice { param([switch]$PresentOnly, $ErrorAction) @(%s) | ForEach-Object { [pscustomobject]@{ InstanceId = $_ } } }\n" % (
                ", ".join("'" + n + "'" for n in NODES))
            with open(path2, "w", encoding="utf-8") as fh:
                fh.write(body + "\n" + stub + script2[len(body):])
            done2 = subprocess.run([ps, "-NoProfile", "-File", path2], capture_output=True, text=True, timeout=60)
            text2 = done2.stdout + done2.stderr
            assert "ALLOWED " + LEFT_MI01 + " | " + RIGHT_MI01 in text2, text2
            assert "TARGETS " + LEFT_MI01 in text2 and "2009" not in text2.split("TARGETS")[1], text2


# ---- release budget ----------------------------------------------------------------

class World:
    def __init__(self, holder=(PRODUCT_LEFT,)):
        self.log, self.holder = [], {p: True for p in holder}
        self.devices = [Dev(self, p) for p in (PRODUCT_LEFT, PRODUCT_RIGHT)]

    def USBContext(self):
        return self

    def open(self):
        pass

    def close(self):
        pass

    def getDeviceList(self, skip_on_error=True):
        return self.devices


class Dev:
    def __init__(self, world, pid):
        self.world, self.pid = world, pid

    def getVendorID(self):
        return 0x057E

    def getProductID(self):
        return self.pid

    def open(self):
        if self.world.holder.get(self.pid):
            raise OSError("LIBUSB_ERROR_ACCESS [-3]")
        return Handle(self.world.log, self.pid)


class Handle:
    def __init__(self, log, side):
        self.log, self.side = log, side

    def claimInterface(self, n):
        pass

    def releaseInterface(self, n):
        pass

    def bulkWrite(self, ep, data, timeout):
        self.log.append(bytes(data))

    def bulkRead(self, ep, n, timeout):
        raise OSError("timeout")

    def close(self):
        pass


def test_failed_release_attempts_do_not_spend_the_budget_and_retry_soon():
    world = World()
    now = [100.0]
    asked = []
    b = GripBulk(world, gap_s=0, release=lambda side: asked.append(now[0]) or False,
                 clock=lambda: now[0], sleep=lambda s: None)
    for _ in range(10):                       # helper old / broken: every attempt fails
        b.open(Model.LEFT)
        now[0] += b.RELEASE_RETRY_S + 0.1
    assert len(asked) == 10                   # none of them counted against RELEASE_MAX
    assert b._released_n.get(Model.LEFT, 0) == 0
    # the helper is fixed now: the next try releases and opens
    b.release = lambda side: world.holder.clear() or True
    ok, _ = b.open(Model.LEFT)
    assert ok and Model.LEFT in b.fresh


def test_successful_releases_are_still_capped():
    world = World()
    now = [100.0]
    asked = []
    b = GripBulk(world, gap_s=0, release=lambda side: asked.append(1) or True,   # released but still busy
                 clock=lambda: now[0], sleep=lambda s: None)
    for _ in range(8):
        b.open(Model.LEFT)
        now[0] += b.RELEASE_COOLDOWN_S + 1
    assert len(asked) == b.RELEASE_MAX
    b.reset_release(Model.LEFT)
    b.open(Model.LEFT)
    assert len(asked) == b.RELEASE_MAX + 1


def test_redock_resets_the_release_budget():
    hub = Hub(AppConfig())
    w = GripWatcher(hub)
    w.bulk = GripBulk(World(), gap_s=0, sleep=lambda s: None)
    w.bulk._released_n[Model.LEFT] = 3
    w.sync_presence({Model.LEFT})
    w.sync_presence(set())
    assert Model.LEFT not in w.bulk._released_n


# ---- USB init after a release ------------------------------------------------------

def test_init_hand_sends_select_features_and_start_output():
    world = World(holder=())
    b = GripBulk(world, gap_s=0, sleep=lambda s: None)
    assert b.init_hand(Model.RIGHT).startswith("sent select-0x05")
    assert world.log == [*grip_cmd.command_list(), start_output()]
    assert Model.RIGHT in b.init_sent
    assert all(c[0] != 0x15 for c in world.log)


def test_watcher_initialises_a_hand_that_was_released_from_another_program():
    world = World(holder=())
    hub = Hub(AppConfig())
    w = GripWatcher(hub)
    w.bulk = GripBulk(world, gap_s=0, sleep=lambda s: None)
    w.present = {Model.LEFT}
    hub.attach("USB-left", Model.LEFT, interval_ms=None, latency=None, supervision_ms=None,
               dle_tx_octets=None, mtu=None, source="usb")
    w._service(Model.LEFT)
    assert start_output() not in world.log          # opened freely: no extra init
    w.bulk.close(Model.LEFT)
    w.bulk.fresh.add(Model.LEFT)                    # as after a release + reopen
    w._service(Model.LEFT)
    assert world.log[-len(grip_cmd.command_list()) - 2:-1] == [*grip_cmd.command_list(), start_output()] or \
        start_output() in world.log
    assert world.log[-1] == led_command(hub.led_mask_for("USB-left"))
    assert Model.LEFT in w.bulk.init_sent


# ---- manager: helper version and setup re-run ---------------------------------------

class FakeSystem:
    def __init__(self, base, message):
        self.base, self.message = base, message

    def __call__(self, argv, timeout):
        if argv[:2] == ["schtasks", "/query"]:
            return 0, ""
        req = json.loads((self.base / "request.json").read_text(encoding="utf-8"))
        (self.base / "result.json").write_text(
            json.dumps({"id": req["id"], "ok": True, "message": self.message, "hidden": []}), encoding="utf-8")
        return 0, ""


def manager(tmp_path, message):
    return HidHideManager(AppConfig(), runner=FakeSystem(tmp_path / "state", message), elevated=False,
                          platform="win32", exe=r"C:\JC2L\JoyCon2Link.exe", base=tmp_path / "state",
                          saved=tmp_path / "s.json", cli=True, sleep=lambda s: None)


def test_old_helper_is_flagged_from_the_apply_answer_and_new_one_clears_it(tmp_path):
    m = manager(tmp_path, "hiding 2 Joy-Con HID node(s), 0 newly hidden")
    m.apply()
    assert m.update_needed and m.helper_version == 1
    m2 = manager(tmp_path, f"hiding 2 Joy-Con HID node(s), 0 newly hidden; helper version {HELPER_VERSION}")
    m2.update_needed = True
    m2.apply()
    assert not m2.update_needed and m2.helper_version == HELPER_VERSION


def test_grip7_regex_failure_flags_the_helper_update(tmp_path):
    system = FakeSystem(tmp_path / "state", "")
    m = manager(tmp_path, "")

    def failing(action, **extra):
        return False, 'helper failed: parsing "^USB\\VID_057E..." - Unrecognized escape sequence \\V.', []

    m.request = failing
    assert not m.release_vendor(PRODUCT_LEFT)
    assert m.update_needed
