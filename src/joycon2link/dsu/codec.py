"""Cemuhook UDP codec, protocol version 1001.

Layout follows https://v1993.github.io/cemuhook-protocol/ and the absolute
offsets cross-checked by the PadForge DSU write-up. CRC32 is zlib's CRC of
the whole packet with bytes 8-11 zeroed, stored little-endian.

A pad packet is 100 bytes: 16-byte header, 4-byte type, 80 bytes of pad data.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

MAGIC_SERVER = b"DSUS"
MAGIC_CLIENT = b"DSUC"
PROTOCOL_VERSION = 1001

TYPE_VERSION = 0x100000
TYPE_INFO = 0x100001
TYPE_DATA = 0x100002
TYPE_MOTORS = 0x110001
TYPE_RUMBLE = 0x110002

# Slot state / model / connection, from the spec.
STATE_DISCONNECTED = 0
STATE_CONNECTED = 2
MODEL_FULL_GYRO = 2
MODEL_PARTIAL = 1
MODEL_NONE = 0
CONN_BLUETOOTH = 2

# Button byte 0, high bit first: Left, Down, Right, Up, Options, R3, L3, Share.
BTN_LEFT = 0x80
BTN_DOWN = 0x40
BTN_RIGHT = 0x20
BTN_UP = 0x10
BTN_OPTIONS = 0x08
BTN_R3 = 0x04
BTN_L3 = 0x02
BTN_SHARE = 0x01
# Button byte 1: Y, B, A, X, R1, L1, R2, L2.
BTN_Y = 0x80
BTN_B = 0x40
BTN_A = 0x20
BTN_X = 0x10
BTN_R1 = 0x08
BTN_L1 = 0x04
BTN_R2 = 0x02
BTN_L2 = 0x01

REG_ALL = 0
REG_SLOT = 1
REG_MAC = 2

PAD_PACKET_LEN = 100


@dataclass
class PadSample:
    slot: int
    connected: bool
    mac: bytes
    battery: int
    packet_number: int
    buttons0: int = 0
    buttons1: int = 0
    home: int = 0
    touch: int = 0
    left_x: int = 128
    left_y: int = 128
    right_x: int = 128
    right_y: int = 128
    analog_dpad: tuple[int, int, int, int] = (0, 0, 0, 0)
    analog_face: tuple[int, int, int, int, int, int, int, int] = (0, 0, 0, 0, 0, 0, 0, 0)
    timestamp_us: int = 0
    accel: tuple[float, float, float] = (0.0, 0.0, 0.0)
    pitch: float = 0.0
    yaw: float = 0.0
    roll: float = 0.0
    model: int = MODEL_FULL_GYRO


def crc32(packet: bytes) -> int:
    return zlib.crc32(packet) & 0xFFFFFFFF


def _header(body: bytes, server_id: int) -> bytes:
    packet = bytearray(16 + len(body))
    packet[0:4] = MAGIC_SERVER
    struct.pack_into("<H", packet, 4, PROTOCOL_VERSION)
    struct.pack_into("<H", packet, 6, len(body))
    struct.pack_into("<I", packet, 12, server_id & 0xFFFFFFFF)
    packet[16:] = body
    struct.pack_into("<I", packet, 8, crc32(packet))
    return bytes(packet)


def _shared(slot: int, connected: bool, mac: bytes, battery: int, model: int) -> bytes:
    raw = bytearray(11)
    raw[0] = slot & 0xFF
    raw[1] = STATE_CONNECTED if connected else STATE_DISCONNECTED
    raw[2] = model if connected else MODEL_NONE
    raw[3] = CONN_BLUETOOTH if connected else 0
    mac_bytes = bytes(mac[:6]).ljust(6, b"\x00")
    raw[4:10] = mac_bytes
    raw[10] = battery & 0xFF
    return bytes(raw)


def encode_version(server_id: int, version: int = PROTOCOL_VERSION) -> bytes:
    body = struct.pack("<IH", TYPE_VERSION, version)
    return _header(body, server_id)


def encode_info(
    server_id: int,
    slot: int,
    *,
    connected: bool,
    mac: bytes = b"\x00" * 6,
    battery: int = 0,
    model: int = MODEL_FULL_GYRO,
) -> bytes:
    shared = _shared(slot, connected, mac, battery, model)
    body = struct.pack("<I", TYPE_INFO) + shared + b"\x00"
    return _header(body, server_id)


def encode_pad(server_id: int, sample: PadSample) -> bytes:
    shared = _shared(
        sample.slot, sample.connected, sample.mac, sample.battery, sample.model
    )
    rest = bytearray(69)
    rest[0] = 1 if sample.connected else 0
    struct.pack_into("<I", rest, 1, sample.packet_number & 0xFFFFFFFF)
    rest[5] = sample.buttons0 & 0xFF
    rest[6] = sample.buttons1 & 0xFF
    rest[7] = 1 if sample.home else 0
    rest[8] = 1 if sample.touch else 0
    rest[9] = sample.left_x & 0xFF
    rest[10] = sample.left_y & 0xFF
    rest[11] = sample.right_x & 0xFF
    rest[12] = sample.right_y & 0xFF
    for index, value in enumerate(sample.analog_dpad):
        rest[13 + index] = value & 0xFF
    for index, value in enumerate(sample.analog_face):
        rest[17 + index] = value & 0xFF
    # Touch blocks stay zero (12 bytes at offset 25).
    struct.pack_into("<q", rest, 37, sample.timestamp_us)
    struct.pack_into("<fff", rest, 45, *sample.accel)
    struct.pack_into("<fff", rest, 57, sample.pitch, sample.yaw, sample.roll)
    body = struct.pack("<I", TYPE_DATA) + shared + bytes(rest)
    packet = _header(body, server_id)
    if len(packet) != PAD_PACKET_LEN:
        raise RuntimeError(f"pad packet is {len(packet)} bytes, expected {PAD_PACKET_LEN}")
    return packet


@dataclass
class Decoded:
    magic: bytes
    version: int
    length: int
    crc: int
    crc_ok: bool
    server_id: int
    msg_type: int
    payload: bytes


def decode(packet: bytes) -> Decoded:
    if len(packet) < 20:
        raise ValueError("packet shorter than header + type")
    magic = bytes(packet[0:4])
    version, length, crc, server_id, msg_type = struct.unpack_from("<HHIII", packet, 4)
    zeroed = bytearray(packet)
    zeroed[8:12] = b"\x00\x00\x00\x00"
    expect = min(16 + length, len(packet))
    crc_ok = crc32(bytes(zeroed[:expect])) == crc
    return Decoded(
        magic=magic,
        version=version,
        length=length,
        crc=crc,
        crc_ok=crc_ok,
        server_id=server_id,
        msg_type=msg_type,
        payload=bytes(packet[20:expect]),
    )


def decode_pad(packet: bytes) -> PadSample:
    decoded = decode(packet)
    if not decoded.crc_ok:
        raise ValueError("bad CRC")
    if decoded.msg_type != TYPE_DATA:
        raise ValueError(f"not a pad packet: {decoded.msg_type:#x}")
    data = decoded.payload
    if len(data) < 80:
        raise ValueError("pad payload truncated")
    slot = data[0]
    state = data[1]
    model = data[2]
    mac = data[4:10]
    battery = data[10]
    connected_flag = data[11]
    packet_number = struct.unpack_from("<I", data, 12)[0]
    buttons0, buttons1 = data[16], data[17]
    home, touch = data[18], data[19]
    sticks = data[20:24]
    # Payload offsets: shared header is 11 bytes, then the pad body.
    # Absolute byte = 20 + payload offset. Timestamp is absolute 68.
    timestamp = struct.unpack_from("<q", data, 48)[0]
    ax, ay, az = struct.unpack_from("<fff", data, 56)
    pitch, yaw, roll = struct.unpack_from("<fff", data, 68)
    return PadSample(
        slot=slot,
        connected=state == STATE_CONNECTED and connected_flag == 1,
        mac=mac,
        battery=battery,
        packet_number=packet_number,
        buttons0=buttons0,
        buttons1=buttons1,
        home=home,
        touch=touch,
        left_x=sticks[0],
        left_y=sticks[1],
        right_x=sticks[2],
        right_y=sticks[3],
        timestamp_us=timestamp,
        accel=(ax, ay, az),
        pitch=pitch,
        yaw=yaw,
        roll=roll,
        model=model,
    )


@dataclass
class ClientRequest:
    msg_type: int
    slots: list[int] = field(default_factory=list)
    register_flags: int = 0
    slot: int = 0
    mac: bytes = b"\x00" * 6
    rumble_motor: int = 0
    rumble_intensity: int = 0


def decode_request(packet: bytes) -> ClientRequest | None:
    if len(packet) < 16 or packet[0:4] != MAGIC_CLIENT:
        return None
    try:
        decoded = decode(packet)
    except ValueError:
        return None
    if not decoded.crc_ok:
        return None
    payload = decoded.payload
    if decoded.msg_type == TYPE_VERSION:
        return ClientRequest(msg_type=TYPE_VERSION)
    if decoded.msg_type == TYPE_INFO and len(payload) >= 4:
        count = struct.unpack_from("<i", payload, 0)[0]
        count = max(0, min(4, count))
        slots = [payload[4 + i] for i in range(min(count, len(payload) - 4))]
        return ClientRequest(msg_type=TYPE_INFO, slots=slots)
    if decoded.msg_type == TYPE_DATA and len(payload) >= 8:
        return ClientRequest(
            msg_type=TYPE_DATA,
            register_flags=payload[0],
            slot=payload[1],
            mac=payload[2:8],
        )
    if decoded.msg_type == TYPE_RUMBLE and len(payload) >= 10:
        return ClientRequest(
            msg_type=TYPE_RUMBLE,
            register_flags=payload[0],
            slot=payload[1],
            mac=payload[2:8],
            rumble_motor=payload[8],
            rumble_intensity=payload[9],
        )
    if decoded.msg_type == TYPE_MOTORS and len(payload) >= 8:
        return ClientRequest(
            msg_type=TYPE_MOTORS,
            register_flags=payload[0],
            slot=payload[1],
            mac=payload[2:8],
        )
    return ClientRequest(msg_type=decoded.msg_type)
