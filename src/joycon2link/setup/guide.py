"""Plain-language setup copy and dongle classification.

The wizard and the tests share this text so the USB ids and the warnings
cannot drift apart. Driver replacement is not automated: binding WinUSB to
the wrong interface takes away Wi-Fi or the PC's only Bluetooth radio.
"""

from __future__ import annotations

from pathlib import Path

from joycon2link.ble.dongles import ADAPTERS, TESTED_ID, UNSUITABLE_IDS, UsbDev

ZADIG_URL = "https://zadig.akeo.ie/"
VIGEM_URL = "https://github.com/nefarius/ViGEmBus/releases"
HIDHIDE_URL = "https://github.com/nefarius/HidHide/releases"

DISCLAIMER = (
    "JoyCon2Link is an independent project. It is not affiliated with, "
    "endorsed by, or supported by Nintendo. Controller names are used only "
    "to say which hardware the program talks to."
)

PATHS = (
    (
        "bumble",
        "Low latency, dedicated dongle",
        "Joy-Con 2 at a 7.5 ms link. Needs a supported USB Bluetooth dongle "
        "and Zadig. That dongle stops being normal Windows Bluetooth.",
    ),
    (
        "winrt",
        "Windows Bluetooth, no Zadig",
        "Joy-Con 2 through the normal Windows Bluetooth stack. No driver "
        "replacement. The link is slower and the input is choppier, because "
        "Windows 10 will not let an app request 7.5 ms.",
    ),
    (
        "hid",
        "Pads you already pair in Windows",
        "DualShock 4, DualSense, Switch Pro, and most other pads. Pair them "
        "in Windows Settings. No Zadig and no dedicated dongle. This path "
        "does not speak Joy-Con 2 Bluetooth.",
    ),
)

ZADIG_STEPS = (
    "Plug in only the dongle you mean to dedicate. Unplug other Bluetooth adapters until this is done.",
    "Download Zadig from zadig.akeo.ie and open it.",
    "Menu Options, then List All Devices.",
    "Match the selected adapter ID exactly. TP-Link UB500 uses 2357 0604. Stop if you cannot identify it.",
    "Reject 2357 013C and 0BDA C820. Those are RTL8821CU boards, and that chip did not work.",
    "Reject anything named 802.11, Wireless LAN, or USB Composite Device. Those are Wi-Fi or the parent device.",
    "The driver box on the right must say WinUSB. Click Replace Driver and wait until it finishes.",
    "The dongle will disappear from Windows Bluetooth. Headphones and mice that used it stop until you revert.",
)

REVERT_STEPS = (
    "Open Device Manager, then View, then Devices by connection.",
    "Find the dongle. Right-click the entry whose driver is WinUSB and whose hardware ID matches the adapter you set up.",
    "Uninstall device. Check Delete the driver software for this device.",
    "Unplug the dongle, wait five seconds, plug it back in.",
    "Windows should load the vendor Bluetooth driver again. If it does not, install the adapter's driver package and reboot once.",
)

KNOWN_GOOD_TEXT = (
    "Confirmed at 7.5 ms: TP-Link UB500 (2357:0604). "
    "Unconfirmed: ASUS USB-BT500 (0b05:190e), Edimax BT-8500 (7392:c611) and generic RTL8761BU (0bda:8771). "
    "The RTL8821CU (Archer T2UB Nano, 2357:013C or 0BDA:C820) did not work."
)


def classify_dongle(device: UsbDev) -> str:
    if device.id_text in ADAPTERS and device.id_text != TESTED_ID:
        return "unconfirmed " + ADAPTERS[device.id_text]
    if device.id_text == TESTED_ID:
        if device.interfaces and not device.hci_interfaces():
            return "known-good, but no Bluetooth interface is visible"
        return "known-good RTL8761BU"
    if device.vidpid in UNSUITABLE_IDS:
        return "RTL8821CU, did not work"
    return "not a known radio"


def firmware_report(directory: Path) -> tuple[bool, str]:
    """The RTL8761BU blobs are the ones the known-good dongle loads."""

    fw = directory / "rtl8761bu_fw.bin"
    cfg = directory / "rtl8761bu_config.bin"
    if fw.is_file() and cfg.is_file() and fw.stat().st_size > 1000:
        return True, f"Firmware is present ({fw.name}, {fw.stat().st_size} bytes)."
    return (
        False,
        "rtl8761bu_fw.bin or rtl8761bu_config.bin is missing. "
        "Run: python scripts/download_firmware.py",
    )


def vigem_advice() -> str:
    return (
        "Virtual Xbox pads need ViGEmBus, installed once from "
        f"{VIGEM_URL}. Without it, emulators still get motion over the UDP server, "
        "but games will not see an Xbox controller."
    )
