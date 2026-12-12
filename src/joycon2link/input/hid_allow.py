"""Which HID devices the watcher may open.

ViGEmBus publishes the virtual Xbox 360 pad as HID 045e:028e ("Xbox 360
Controller for Windows") and a virtual DualShock 4 as 054c:05c4. Opening
those and turning each into another ViGEm pad multiplies devices forever.
Virtual pads are recognized by the device instance path (ViGEmBus, ROOT,
or the XInput `&IG_` node), never by Sony's VID alone. Every Microsoft
045e device is refused as well: that is both real Xbox hardware and the
spoofed ViGEm Xbox pad.
"""

from __future__ import annotations

MAX_HID_DEVICES = 8

MICROSOFT_VID = 0x045E

# Sony pads. 05c4 is also what a ViGEm DS4 claims, so the path check still applies.
SONY_VID = 0x054C
DS4_PIDS = {0x05C4, 0x09CC, 0x0BA0}
DUALSENSE_PIDS = {0x0CE6, 0x0DF2}

# Classic Switch HID. Switch 2 Pro and the NSO GameCube adapter are BLE
# product ids (0x2069, 0x2073), not confirmed USB HID product ids. Add those
# in [hid] allow if a capture shows a stable PID.
NINTENDO_VID = 0x057E
NINTENDO_PIDS = {
    0x2006,  # Joy-Con (L)
    0x2007,  # Joy-Con (R)
    0x2009,  # Pro Controller
    0x200E,  # Joy-Con charging grip
}

# Vendors whose USB ids are gamepads, including Switch mode.
# PowerA 20d6 and the older 24c6, HORI 0f0d, PDP 0e6f, 8BitDo 2dc8.
THIRD_PARTY_VIDS = {0x20D6, 0x24C6, 0x0F0D, 0x0E6F, 0x2DC8}


def parse_vidpid(text: str) -> tuple[int, int] | None:
    cleaned = text.strip().lower().replace("usb:", "")
    if ":" not in cleaned:
        return None
    vid_s, pid_s = cleaned.split(":", 1)
    try:
        return int(vid_s, 16), int(pid_s, 16)
    except ValueError:
        return None


def is_virtual_instance(path: str) -> bool:
    """True when this HID node is a virtual bus device, not a physical pad.

    hidapi's path is the device instance. ViGEm's parent is ROOT\\ViGEmBus.
    The HID interface itself usually contains `vigem`, `root#`, or the
    XInput collection `&ig_`. A physical DualShock or Pro path uses `mi_`
    or a bare collection and does not contain those markers.
    """

    text = path.replace("/", "\\").lower()
    markers = ("vigem", "nefarius", "root\\", "root#", "&ig_", "\\ig_")
    return any(marker in text for marker in markers)


def admit_hid(
    vendor: int,
    product: int,
    path: str,
    *,
    extra: tuple[tuple[int, int], ...] = (),
    already_open: int = 0,
) -> tuple[bool, str]:
    """Return (allowed, reason). Reason is empty when allowed."""

    if vendor == MICROSOFT_VID:
        return False, "Microsoft 045e (Xbox and ViGEm's spoofed Xbox pad)"
    if is_virtual_instance(path):
        return False, "virtual instance path (ViGEm / ROOT / XInput IG)"
    if already_open >= MAX_HID_DEVICES:
        return False, f"hard cap of {MAX_HID_DEVICES} HID pads"
    if (vendor, product) in extra:
        return True, ""
    if vendor == SONY_VID and product in DS4_PIDS | DUALSENSE_PIDS:
        return True, ""
    if vendor == NINTENDO_VID and product in NINTENDO_PIDS:
        return True, ""
    if vendor in THIRD_PARTY_VIDS:
        return True, ""
    return False, "not on the HID allow list"


def blocked_output_identity(key: str) -> bool:
    """True if this ViGEm device key is itself a pad we must not re-create."""

    text = key.strip().lower()
    if text.startswith("045e:") or ":045e:" in text:
        return True
    return is_virtual_instance(text)
