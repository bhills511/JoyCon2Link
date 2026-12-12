"""Parse Switch 2 LE manufacturer data.

The AD structure's manufacturer payload is company id 0x0553 followed by the
bytes documented in ndeadly's bluetooth_interface.md. joycon2android quotes the
same bytes with the company id already removed; both forms are accepted.
"""

from __future__ import annotations

from dataclasses import dataclass

from joycon2link.protocol.ids import NINTENDO_COMPANY_ID, NINTENDO_VENDOR_ID, Model, model_from_product


@dataclass(frozen=True)
class AdvertInfo:
    model: Model
    product_id: int
    vendor_id: int
    host_address: bytes
    wake: bool

    @property
    def sync_advertisement(self) -> bool:
        """True when the stored host address is empty.

        A button press on a controller paired to a Switch advertises that
        console's address and will not accept this PC. Holding SYNC clears the
        field. That is the advertisement we connect to.
        """

        return self.host_address == b"\x00" * 6


def manufacturer_from_ad(ad: bytes) -> bytes | None:
    """Return the manufacturer AD payload (type 0xFF), company id included."""

    index = 0
    while index + 1 < len(ad):
        length = ad[index]
        if length == 0:
            break
        end = index + 1 + length
        if end > len(ad):
            break
        if ad[index + 1] == 0xFF:
            return bytes(ad[index + 2 : end])
        index = end
    return None


def parse_manufacturer(payload: bytes) -> AdvertInfo | None:
    """payload is either the full manufacturer AD value or the bytes after the company id."""

    data = bytes(payload)
    if len(data) >= 2 and int.from_bytes(data[:2], "little") == NINTENDO_COMPANY_ID:
        data = data[2:]
    # Need vendor (2) + product (2) starting at offset 3, plus the address at 0x0A.
    if len(data) < 0x10:
        return None
    if data[0] != 0x01 or data[2] != 0x03:
        return None
    vendor = int.from_bytes(data[3:5], "little")
    product = int.from_bytes(data[5:7], "little")
    if vendor != NINTENDO_VENDOR_ID:
        return None
    model = model_from_product(product)
    if model is None:
        return None
    host = bytes(data[0x0A:0x10])
    wake = data[0x09] == 0x81
    return AdvertInfo(
        model=model,
        product_id=product,
        vendor_id=vendor,
        host_address=host,
        wake=wake,
    )
