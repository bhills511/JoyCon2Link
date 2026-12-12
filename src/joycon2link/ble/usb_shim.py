"""Let Bumble open the T2UB when only the Bluetooth interfaces are ours.

Bumble claims the SCO interface as well as the ACL interface. BLE does not
use SCO. If Zadig replaced MI_00 and Windows still owns MI_01, that claim
throws and the whole open fails. We probe MI_01 first and, if it cannot be
claimed, tell Bumble there is no SCO interface.

The Wi-Fi function is vendor-class, so Bumble never selects it. This shim
does not claim MI_02.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

_INSTALLED = False


def prepare_sco(device, acl_interface, sco_interface):
    """Return the SCO interface when it can be claimed, else None.

    The ACL interface is left for Bumble. A failed SCO claim is not fatal.
    """

    if sco_interface is None:
        return None
    number = sco_interface.getNumber()
    acl_number = acl_interface.getNumber()
    if number == acl_number:
        return sco_interface
    try:
        device.claimInterface(number)
        device.releaseInterface(number)
    except Exception as exc:  # USBError, access denied: Windows still owns MI_01
        log.warning(
            "Bluetooth SCO interface %s is not ours (%s). Continuing with HCI only. "
            "BLE does not need SCO. If connect fails, also bind WinUSB to MI_01 "
            "and leave MI_02 (Wi-Fi) alone.",
            number,
            exc,
        )
        return None
    return sco_interface


def install_optional_sco_claim() -> None:
    """Wrap Bumble's USB transport constructor. Safe to call more than once."""

    global _INSTALLED
    if _INSTALLED:
        return
    from bumble.transport import usb as usb_mod

    original = usb_mod.UsbTransport.__init__

    def wrapped(self, context, device, acl_interface, sco_interface, source, sink):
        sco_interface = prepare_sco(device, acl_interface, sco_interface)
        original(self, context, device, acl_interface, sco_interface, source, sink)

    usb_mod.UsbTransport.__init__ = wrapped  # type: ignore[method-assign]
    _INSTALLED = True
