"""Best-effort USB bulk commands for a Joy-Con 2 hand seated in the grip.

Each hand is a composite USB device. Interface 0 is HID (input reports) and
interface 1 is a vendor interface (bulk OUT 0x02, bulk IN 0x82) where the
controller takes the same commands as over Bluetooth with transport byte 0x00.

Another program (for example Steam Input) may hold interface 1. WinUSB lets
one process open it, so this can fail with an access error. That is reported
and is never fatal: the HID reader still decodes the default 0x07/0x08 report.
Command 0x15 (pairing) is never sent.
"""

from __future__ import annotations

import logging
import time

from joycon2link.protocol.ids import NINTENDO_VENDOR_ID, PRODUCT_LEFT, PRODUCT_RIGHT, Model

log = logging.getLogger(__name__)

BULK_INTERFACE = 1
BULK_OUT = 0x02
BULK_IN = 0x82
_PRODUCT = {Model.LEFT: PRODUCT_LEFT, Model.RIGHT: PRODUCT_RIGHT}


def _usb(sub_cmd: int, command: int, data: bytes) -> bytes:
    return bytes([command, 0x91, 0x00, sub_cmd, 0x00, len(data), 0x00, 0x00]) + data


def select_common_report() -> bytes:
    """Command 0x03 sub 0x0A: stream input report 0x05."""
    return _usb(0x0A, 0x03, bytes([0x05, 0, 0, 0]))


def feature_commands() -> list[bytes]:
    """The same feature select and enable JoyCon2Link sends over Bluetooth."""
    return [_usb(0x02, 0x0C, bytes([0xFF, 0, 0, 0])), _usb(0x04, 0x0C, bytes([0xFF, 0, 0, 0]))]


def command_list() -> list[bytes]:
    commands = [select_common_report(), *feature_commands()]
    for item in commands:
        if item[0] == 0x15:
            raise RuntimeError("refusing to send pairing command 0x15")
    return commands


def select_common(model: Model, usb_module=None, gap_s: float = 0.2) -> str:
    """Ask one hand to stream report 0x05. Returns a short status for the log."""

    try:
        if usb_module is None:
            from bumble.transport.usb import load_libusb

            load_libusb()
            import usb1 as usb_module
    except Exception as exc:
        return f"libusb unavailable ({exc})"
    try:
        with usb_module.USBContext() as context:
            for device in context.getDeviceList(skip_on_error=True):
                if (device.getVendorID() != NINTENDO_VENDOR_ID
                        or device.getProductID() != _PRODUCT[model]):
                    continue
                try:
                    handle = device.open()
                except Exception as exc:
                    return f"vendor interface busy or not openable ({exc})"
                with handle:
                    handle.claimInterface(BULK_INTERFACE)
                    try:
                        for payload in command_list():
                            handle.bulkWrite(BULK_OUT, payload, 500)
                            time.sleep(gap_s)
                    finally:
                        handle.releaseInterface(BULK_INTERFACE)
                return "sent select-0x05 and feature enable"
    except Exception as exc:
        return f"failed ({exc})"
    return "device not found"
