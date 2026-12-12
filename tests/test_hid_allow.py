from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.input.hid_allow import MAX_HID_DEVICES, admit_hid
from joycon2link.input.hid_watch import HidDevice, HidWatcher
from joycon2link.output.pad import PadState
from joycon2link.output.vigem import VirtualPads

DS4_PATH = r"\\?\hid#vid_054c&pid_09cc#8&1a2b3c&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
VIGEM_X360 = r"\\?\hid#vid_045e&pid_028e&ig_00#8&deadbeef&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
VIGEM_DS4 = r"\\?\hid#vid_054c&pid_05c4&ig_00#2&root#vigembus&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
PRO_PATH = r"\\?\hid#vid_057e&pid_2009&mi_00#7&aabb&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"


def _dev(path, vid, pid, serial, name) -> HidDevice:
    return HidDevice(path, vid, pid, serial, name)


def _ds4_report() -> bytes:
    data = bytearray(64)
    data[0] = 0x01
    data[5] = 0x08 | 0x20  # hat released, cross
    return bytes(data)


def test_vigem_x360_and_vigem_ds4_are_refused_and_real_pads_are_not():
    ok, reason = admit_hid(0x045E, 0x028E, VIGEM_X360)
    assert not ok and "045e" in reason
    ok, reason = admit_hid(0x054C, 0x05C4, VIGEM_DS4)
    assert not ok and "virtual" in reason
    # Same Sony id, physical path: allowed. VID alone must not reject a real DS4.
    ok, reason = admit_hid(0x054C, 0x09CC, DS4_PATH)
    assert ok and reason == ""
    ok, _reason = admit_hid(0x054C, 0x0CE6, DS4_PATH.replace("09cc", "0ce6"))
    assert ok
    ok, _reason = admit_hid(0x057E, 0x2009, PRO_PATH)
    assert ok
    ok, reason = admit_hid(0x1234, 0x5678, r"\\?\hid#vid_1234&pid_5678#1", extra=((0x1234, 0x5678),))
    assert ok
    ok, reason = admit_hid(0x1234, 0x5678, r"\\?\hid#vid_1234&pid_5678#1")
    assert not ok and "allow list" in reason
    # The old name heuristic. "controller" is not enough.
    ok, reason = admit_hid(
        0x045E,
        0x028E,
        r"\\?\hid#vid_045e&pid_028e#plain",
    )
    assert not ok


def test_enumeration_does_not_multiply_vigem_pads():
    hub = Hub(AppConfig())
    watcher = HidWatcher(hub.cfg, hub)
    real = _dev(DS4_PATH, 0x054C, 0x09CC, "wireless", "Wireless Controller")
    pro = _dev(PRO_PATH, 0x057E, 0x2009, "pro", "Pro Controller")
    vigem_x = _dev(VIGEM_X360, 0x045E, 0x028E, "01", "Xbox 360 Controller for Windows")
    vigem_ds4 = _dev(VIGEM_DS4, 0x054C, 0x05C4, "02", "Wireless Controller")
    report = _ds4_report()
    body = bytearray(64)
    body[0] = 0x30
    body[3] = 0x08

    def read(path: str) -> bytes:
        if "057e" in path:
            return bytes(body)
        return report

    found = [vigem_x, vigem_ds4, real, pro]
    watcher.poll_once(found, read)
    idents = {key for key in hub.gamepad_targets()[1]}
    assert not any(key.startswith("045e:") for key in idents)
    assert len(idents) == 2
    # A second wave of virtual pads must not be adopted.
    more = _dev(VIGEM_X360.replace("ig_00", "ig_01"), 0x045E, 0x028E, "03", "Xbox 360 Controller for Windows")
    watcher.poll_once(found + [more], read)
    idents = set(hub.gamepad_targets()[1])
    assert len(idents) == 2
    assert any("045e:028e" in line for line in watcher.skipped)
    assert any("virtual" in line for line in watcher.skipped)


def test_output_refuses_a_vigem_identity_and_caps_the_rest():
    created: list[str] = []

    class Fake:
        def unplug(self) -> None:
            return None

        def press_button(self, _c) -> None:
            return None

        def release_button(self, _c) -> None:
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
        created.append(label)
        return [("xbox360", Fake())]

    pads = VirtualPads("xbox360", factory=factory)
    devices = {f"054c:09cc:{index}": PadState() for index in range(MAX_HID_DEVICES + 3)}
    devices["045e:028e:01"] = PadState()
    devices[r"\\?\hid#vid_054c&pid_05c4&ig_00#vigem"] = PadState()
    pads.sync(None, devices)
    assert "045e:028e:01" not in created
    assert not any("vigem" in label for label in created)
    assert len(created) == MAX_HID_DEVICES
