"""Pick the USB dongle the low-latency radio is allowed to drive.

Known-good chip: Realtek RTL8761B / RTL8761BU. The TP-Link UB500
(2357:0604) and generic 8761BU boards (0bda:8771) are in that family.
Bumble already knows 2357:0604 and loads rtl8761bu_fw.bin for it.

The Archer T2UB Nano is an RTL8821CU (2357:013c, 0bda:c820, and the other
8821CU ids below). That chip did not sustain a Joy-Con 2 link here, so
auto-detect skips it. An explicit select still opens it and says why.

Taking a dongle onto WinUSB removes it from Windows Bluetooth. Mice and
headphones on that radio stop until the vendor driver is put back.
"""

from __future__ import annotations

from dataclasses import dataclass, field


HCI_CLASS = (0xE0, 0x01, 0x01)

# Match the USB ID, not a product name. These IDs are in Bumble's RTL8761BUV table.
TESTED_ID = "2357:0604"
ADAPTERS = {
    TESTED_ID: "TP-Link UB500",
    "0b05:190e": "ASUS USB-BT500",
    "7392:c611": "Edimax BT-8500",
    "0bda:8771": "Generic Realtek RTL8761BU",
}


def adapter_label(usb_id: str) -> str:
    status = "Confirmed" if usb_id == TESTED_ID else "Unconfirmed"
    return f"{ADAPTERS[usb_id]} ({usb_id}) - {status}"


# Auto-detect order. RTL8761BU first; that is the chip that held 7.5 ms.
KNOWN_GOOD_IDS: tuple[tuple[int, int], ...] = (
    (0x2357, 0x0604),  # TP-Link UB500, RTL8761BU
    (0x0BDA, 0x8771),  # generic RTL8761BU
)

# RTL8821CU boards. Explicit select still works. Auto does not pick them.
T2UB_IDS: tuple[tuple[int, int], ...] = (
    (0x2357, 0x013C),
    (0x0BDA, 0xC820),
    (0x0BDA, 0xB820),
    (0x0BDA, 0xC82A),
)
UNSUITABLE_IDS: tuple[tuple[int, int], ...] = T2UB_IDS

UNSUITABLE_NOTE = (
    "This is an RTL8821CU (Archer T2UB class). That chip did not keep a "
    "Joy-Con 2 link. Prefer an RTL8761BU such as the TP-Link UB500 (2357:0604)."
)

# Kept so older callers can ask. The 8761BU is no longer refused.
DENIED_IDS: frozenset[tuple[int, int]] = frozenset()

DENIED_REASON = UNSUITABLE_NOTE


@dataclass(frozen=True)
class UsbIface:
    number: int
    interface_class: int
    subclass: int
    protocol: int

    @property
    def is_hci(self) -> bool:
        return (self.interface_class, self.subclass, self.protocol) == HCI_CLASS

    @property
    def is_vendor(self) -> bool:
        return self.interface_class == 0xFF


@dataclass(frozen=True)
class UsbDev:
    index: int
    vendor_id: int
    product_id: int
    manufacturer: str = ""
    product: str = ""
    interfaces: tuple[UsbIface, ...] = ()

    @property
    def vidpid(self) -> tuple[int, int]:
        return (self.vendor_id, self.product_id)

    @property
    def id_text(self) -> str:
        return f"{self.vendor_id:04x}:{self.product_id:04x}"

    def hci_interfaces(self) -> tuple[UsbIface, ...]:
        return tuple(iface for iface in self.interfaces if iface.is_hci)

    def vendor_interfaces(self) -> tuple[UsbIface, ...]:
        return tuple(iface for iface in self.interfaces if iface.is_vendor)


@dataclass(frozen=True)
class DongleChoice:
    device: UsbDev
    moniker: str
    notes: tuple[str, ...] = field(default_factory=tuple)


class DongleSelectionError(RuntimeError):
    pass


def parse_vidpid(text: str) -> tuple[int, int]:
    cleaned = text.strip().lower().replace("usb:", "")
    if ":" not in cleaned:
        raise ValueError(f"expected vid:pid, got {text!r}")
    vid_s, pid_s = cleaned.split(":", 1)
    pid_s = pid_s.split("/")[0].split("#")[0]
    return int(vid_s, 16), int(pid_s, 16)


def transport_moniker(target: str, *, force_rtk: bool = True) -> str:
    """Bumble USB moniker. target is '0', 'usb:1', or '2357:013c'."""

    text = target.strip()
    driver = "[driver=rtk]" if force_rtk else ""
    if text.lower().startswith("usb:"):
        text = text[4:]
    return f"usb:{driver}{text}"


def _notes_for(device: UsbDev) -> tuple[str, ...]:
    notes: list[str] = []
    hci = device.hci_interfaces()
    vendor = device.vendor_interfaces()
    if hci:
        numbers = ", ".join(f"MI_{iface.number:02d}" for iface in hci)
        notes.append(f"Bluetooth HCI interface(s): {numbers}.")
    if vendor:
        numbers = ", ".join(f"MI_{iface.number:02d}" for iface in vendor)
        notes.append(
            f"Vendor interface(s) {numbers} look like the T2UB Wi-Fi function. "
            "This tool does not claim them. If Wi-Fi died, WinUSB was applied "
            "to MI_02; revert that interface only."
        )
    if not hci and device.interfaces:
        notes.append(
            "No Bluetooth HCI interface (class E0/01/01) is visible. "
            "WinUSB is probably on the Wi-Fi function instead of MI_00."
        )
    return tuple(notes)


def choose_dongle(
    devices: list[UsbDev],
    select: str = "auto",
    *,
    force_rtk: bool = True,
    allow_denied: bool = False,
) -> DongleChoice:
    """Pick one device and the Bumble moniker that opens it.

    select:
      auto            first RTL8761BU id that is present
      usb:N / N       Nth device in `devices` (0-based, as listed)
      vid:pid         that id, including an RTL8821CU if you really mean it
    """

    spec = select.strip().lower()
    if spec in {"", "auto"}:
        return _choose_auto(devices, force_rtk=force_rtk, allow_denied=allow_denied)

    if spec.startswith("usb:"):
        rest = spec[4:]
        if rest.isdigit():
            return _choose_index(devices, int(rest), force_rtk=force_rtk, allow_denied=allow_denied)
        vid, pid = parse_vidpid(rest)
        return _choose_id(devices, vid, pid, force_rtk=force_rtk, allow_denied=allow_denied)

    if spec.isdigit():
        return _choose_index(devices, int(spec), force_rtk=force_rtk, allow_denied=allow_denied)

    vid, pid = parse_vidpid(spec)
    return _choose_id(devices, vid, pid, force_rtk=force_rtk, allow_denied=allow_denied)


def _guard(device: UsbDev, allow_denied: bool) -> None:
    if device.vidpid in DENIED_IDS and not allow_denied:
        raise DongleSelectionError(f"{device.id_text}: {DENIED_REASON}")


def _choose_index(
    devices: list[UsbDev], index: int, *, force_rtk: bool, allow_denied: bool
) -> DongleChoice:
    matches = [device for device in devices if device.index == index]
    if not matches:
        raise DongleSelectionError(
            f"No USB device with index {index}. Use --list-usb to see indexes."
        )
    device = matches[0]
    _guard(device, allow_denied)
    if device.interfaces and not device.hci_interfaces():
        raise DongleSelectionError(
            f"{device.id_text} has no Bluetooth HCI interface. " + " ".join(_notes_for(device))
        )
    return DongleChoice(
        device=device,
        moniker=transport_moniker(str(index), force_rtk=force_rtk),
        notes=_notes_for(device),
    )


def _choose_id(
    devices: list[UsbDev],
    vid: int,
    pid: int,
    *,
    force_rtk: bool,
    allow_denied: bool,
) -> DongleChoice:
    if (vid, pid) in DENIED_IDS and not allow_denied:
        raise DongleSelectionError(f"{vid:04x}:{pid:04x}: {DENIED_REASON}")
    matches = [device for device in devices if device.vidpid == (vid, pid)]
    if not matches:
        raise DongleSelectionError(
            f"USB {vid:04x}:{pid:04x} is not in the WinUSB device list. "
            "Bind the dongle's Bluetooth interface with Zadig (WinUSB). "
            "An RTL8761BU such as the TP-Link UB500 is the known-good chip."
        )
    device = matches[0]
    if device.interfaces and not device.hci_interfaces():
        raise DongleSelectionError(
            f"{device.id_text} has no Bluetooth HCI interface. " + " ".join(_notes_for(device))
        )
    notes = _notes_for(device)
    if device.vidpid in UNSUITABLE_IDS:
        notes = (UNSUITABLE_NOTE, *notes)
    return DongleChoice(
        device=device,
        moniker=transport_moniker(f"{vid:04x}:{pid:04x}", force_rtk=force_rtk),
        notes=notes,
    )


def _choose_auto(
    devices: list[UsbDev], *, force_rtk: bool, allow_denied: bool
) -> DongleChoice:
    for vid, pid in KNOWN_GOOD_IDS:
        matches = [device for device in devices if device.vidpid == (vid, pid)]
        if not matches:
            continue
        device = matches[0]
        if device.interfaces and not device.hci_interfaces():
            continue
        return _choose_id(devices, vid, pid, force_rtk=force_rtk, allow_denied=allow_denied)
    unsuitable = [
        device
        for device in devices
        if device.vidpid in UNSUITABLE_IDS and (not device.interfaces or device.hci_interfaces())
    ]
    if unsuitable:
        raise DongleSelectionError(
            f"Only an RTL8821CU is visible ({unsuitable[0].id_text}). "
            + UNSUITABLE_NOTE
            + " Bind WinUSB to the 8761BU, not this adapter."
        )
    raise DongleSelectionError(
        "No RTL8761BU dongle found (looked for 2357:0604 and 0bda:8771). "
        "Plug in a TP-Link UB500 or another 8761BU and bind WinUSB to its "
        "Bluetooth interface with Zadig. The RTL8821CU did not work."
    )


def describe_devices(devices: list[UsbDev]) -> str:
    if not devices:
        return "No USB devices were enumerated."
    lines = []
    for device in devices:
        flag = ""
        if device.id_text in ADAPTERS:
            flag = "  " + adapter_label(device.id_text)
        elif device.vidpid in UNSUITABLE_IDS:
            flag = "  RTL8821CU (did not work)"
        ifaces = ", ".join(
            f"MI_{iface.number:02d}:{iface.interface_class:02x}/{iface.subclass:02x}/{iface.protocol:02x}"
            for iface in device.interfaces
        ) or "no interfaces reported"
        name = " ".join(part for part in (device.manufacturer, device.product) if part)
        lines.append(
            f"[{device.index}] {device.id_text}  {name}{flag}\n    {ifaces}"
        )
    return "\n".join(lines)
