"""Switch 2 pseudo out-of-band host pairing, GATT command 0x15.

A console is not a BLE bond. It runs this four-step handshake over the
command characteristic, writing its own address and a derived LTK into the
controller, and the controller then accepts that host only. That is why a
woken controller advertises the address it is bonded to and why SYNC is
needed to move it to another host.

Step 1 sends the host address twice, little-endian on the wire. Step 2 trades
16-byte public keys; the LTK is their XOR. Step 3 sends that LTK as the
challenge, step 4 commits it. About 800 ms in total.

Address bytes here are wire order: Bumble's Address gives them that way.
"""

from __future__ import annotations

CMD_BLUETOOTH_PAIRING = 0x15
SUBCMD_EXCHANGE_ADDRESSES = 0x01
SUBCMD_CONFIRM_LTK = 0x02
SUBCMD_FINALISE = 0x03
SUBCMD_EXCHANGE_KEYS = 0x04

# The console's fixed public key. The controller answers with its own, and the
# long-term key is the XOR of the two.
HOST_PUBLIC_KEY = bytes.fromhex("3503e92982877124bea80c664615834b")


def _frame(subcommand: int, payload: bytes) -> bytes:
    return bytes(
        [CMD_BLUETOOTH_PAIRING, 0x91, 0x01, subcommand, 0x00, len(payload), 0x00, 0x00]
    ) + bytes(payload)


def exchange_addresses(host: bytes) -> bytes:
    """Step 1. `host` is the adapter's own address in wire order, six bytes."""

    if len(host) != 6:
        raise ValueError("host address must be six bytes")
    return _frame(SUBCMD_EXCHANGE_ADDRESSES, b"\x00\x02" + bytes(host) + bytes(host))


def exchange_keys(key: bytes = HOST_PUBLIC_KEY) -> bytes:
    """Step 2. The controller replies with its half of the key pair."""

    if len(key) != 16:
        raise ValueError("public key must be 16 bytes")
    return _frame(SUBCMD_EXCHANGE_KEYS, b"\x00" + key)


def derive_ltk(controller_key: bytes) -> bytes:
    if len(controller_key) != 16:
        raise ValueError("controller key must be 16 bytes")
    return bytes(left ^ right for left, right in zip(HOST_PUBLIC_KEY, controller_key))


def confirm_ltk(ltk: bytes) -> bytes:
    """Step 3. Same 16 bytes the controller derived, sent back as a challenge."""

    if len(ltk) != 16:
        raise ValueError("LTK must be 16 bytes")
    return _frame(SUBCMD_CONFIRM_LTK, b"\x00" + ltk)


def finalise() -> bytes:
    """Step 4. Commits the host address and LTK to the controller's flash."""

    return _frame(SUBCMD_FINALISE, b"\x00")


def _tail(frame: bytes, size: int) -> bytes | None:
    if not frame or len(frame) < size + 4:
        return None
    if frame[0] != CMD_BLUETOOTH_PAIRING:
        return None
    payload = bytes(frame[-size:])
    if payload == bytes(size):
        return None
    return payload


def parse_controller_key(frame: bytes) -> bytes | None:
    """The controller's 16 public key bytes, taken from the end of its reply."""

    return _tail(frame, 16)


def parse_controller_address(frame: bytes) -> bytes | None:
    """The controller's own address, in wire order, from the end of step 1's reply."""

    return _tail(frame, 6)


def display_address(wire: bytes) -> str:
    return ":".join(f"{byte:02X}" for byte in reversed(bytes(wire)))
