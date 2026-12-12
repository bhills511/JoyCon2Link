"""GATT command payloads for the common (non-console) session.

These are the two feature-select writes joycon2android sends, plus player LED
and a stored vibration sample. Command 0x15 (pairing persistence) is
intentionally not implemented: a bad 0x15 write can replace the Switch's
pairing entry.
"""

from __future__ import annotations

# Header: CMD | 0x91 | 0x01 | SUB | 0x00 | LEN | 0x00 | 0x00 | DATA...
_GAP = 0.5


def feature_mask(mask: int, *, activate: bool) -> bytes:
    sub = 0x04 if activate else 0x02
    return bytes(
        [
            0x0C,
            0x91,
            0x01,
            sub,
            0x00,
            0x04,
            0x00,
            0x00,
            mask & 0xFF,
            0x00,
            0x00,
            0x00,
        ]
    )


def player_leds(mask: int) -> bytes:
    """Low nibble lights P1-P4 solid (0x01, 0x02, 0x04, 0x08)."""

    return bytes(
        [
            0x09,
            0x91,
            0x01,
            0x07,
            0x00,
            0x08,
            0x00,
            0x00,
            mask & 0xFF,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
        ]
    )


def enable_grip_buttons() -> bytes:
    """Enable GL/GR using command 0x08, subcommand 0x02, on the BLE channel."""
    return bytes.fromhex("08 91 01 02 00 04 00 00 01 00 00 00")


def vibration_sample(sample: int) -> bytes:
    return bytes([0x0A, 0x91, 0x01, 0x02, 0x00, 0x04, 0x00, 0x00, sample & 0xFF, 0x00, 0x00, 0x00])


def report_rate_descriptor() -> bytes:
    """Value the console writes to descriptor 679d5510-... before notifications."""

    return bytes([0x85, 0x00])


def session_writes(*, led_mask: int, rumble_sample: int | None) -> list[bytes]:
    """Ordered command writes. Index 0 is the mask, index 1 is the activate.

    The caller waits feature_gap_s between 0 and 1. Nothing here is command 0x15.
    """

    writes = [feature_mask(0xFF, activate=False), feature_mask(0xFF, activate=True)]
    writes.append(player_leds(led_mask))
    if rumble_sample is not None:
        writes.append(vibration_sample(rumble_sample))
    return writes


def assert_no_pairing_write(payload: bytes) -> None:
    if payload and payload[0] == 0x15:
        raise RuntimeError("refusing to send pairing command 0x15")


FEATURE_GAP_S = _GAP
