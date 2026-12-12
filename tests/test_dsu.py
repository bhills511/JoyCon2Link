"""Cemuhook packets, checked against the v1993 layout and a live UDP client."""

import asyncio
import socket
import struct
import zlib

from joycon2link.dsu.codec import (
    BTN_A,
    BTN_Y,
    MAGIC_CLIENT,
    MAGIC_SERVER,
    PAD_PACKET_LEN,
    PROTOCOL_VERSION,
    TYPE_DATA,
    TYPE_INFO,
    TYPE_VERSION,
    PadSample,
    decode,
    decode_pad,
    encode_info,
    encode_pad,
    encode_version,
)
from joycon2link.dsu.server import DsuServer
from joycon2link.output.merge import HandPair, dsu_from_hand
from joycon2link.protocol.ids import Model
from joycon2link.protocol.motion import MotionSample
from joycon2link.protocol.report import Button


def _client(body: bytes, client_id: int = 7) -> bytes:
    packet = bytearray(16 + len(body))
    packet[0:4] = MAGIC_CLIENT
    struct.pack_into("<H", packet, 4, PROTOCOL_VERSION)
    struct.pack_into("<H", packet, 6, len(body))
    struct.pack_into("<I", packet, 12, client_id)
    packet[16:] = body
    struct.pack_into("<I", packet, 8, zlib.crc32(bytes(packet)) & 0xFFFFFFFF)
    return bytes(packet)


def _sample(slot: int, pitch: float) -> PadSample:
    return PadSample(
        slot=slot,
        connected=True,
        mac=bytes.fromhex("aabbccddeeff"),
        battery=0x05,
        packet_number=1,
        buttons0=0,
        buttons1=BTN_A,
        home=1,
        left_x=128,
        left_y=200,
        right_x=10,
        right_y=128,
        timestamp_us=123456789,
        accel=(0.0, -1.0, 0.25),
        pitch=pitch,
        yaw=-2.5,
        roll=0.5,
    )


def test_pad_packet_matches_the_spec_layout():
    packet = encode_pad(0x11223344, _sample(0, 12.5))
    assert len(packet) == PAD_PACKET_LEN == 100
    assert packet[0:4] == MAGIC_SERVER
    assert struct.unpack_from("<H", packet, 4)[0] == 1001
    assert struct.unpack_from("<H", packet, 6)[0] == 84  # bytes after the 16-byte header
    decoded = decode(packet)
    assert decoded.crc_ok
    assert decoded.msg_type == TYPE_DATA
    # Absolute offsets from the cemuhook spec / PadForge map.
    assert packet[20] == 0  # slot
    assert packet[21] == 2  # connected
    assert packet[22] == 2  # full gyro
    assert packet[23] == 2  # bluetooth
    assert packet[24:30] == bytes.fromhex("aabbccddeeff")
    assert packet[32:36] == (1).to_bytes(4, "little")
    assert packet[37] == BTN_A
    assert packet[40] == 128 and packet[41] == 200
    assert struct.unpack_from("<q", packet, 68)[0] == 123456789
    ax, ay, az = struct.unpack_from("<fff", packet, 76)
    pitch, yaw, roll = struct.unpack_from("<fff", packet, 88)
    assert (ax, ay, az) == (0.0, -1.0, 0.25)
    assert (pitch, yaw, roll) == (12.5, -2.5, 0.5)
    roundtrip = decode_pad(packet)
    assert roundtrip.slot == 0
    assert roundtrip.pitch == 12.5
    assert roundtrip.home == 1
    assert roundtrip.connected


def test_crc_covers_the_zeroed_field():
    packet = encode_version(5)
    tampered = bytearray(packet)
    tampered[8] ^= 0xFF
    assert not decode(bytes(tampered)).crc_ok
    info = encode_info(5, 1, connected=False)
    assert len(info) == 32
    assert decode(info).crc_ok
    assert decode(info).msg_type == TYPE_INFO


def test_nintendo_a_is_the_dsu_a_bit_by_label():
    # Spec byte 1, high bit first, is Y, B, A, X. Nintendo B (south) is the bit named A.
    hand = HandPair(
        model=Model.RIGHT,
        buttons=int(Button.B | Button.X),
        left_stick=(0.0, 0.0),
        right_stick=(0.0, 1.0),
        motion=MotionSample((0.0, -1.0, 0.0), 0.0, 0.0, 0.0),
        mac=b"\x11\x22\x33\x44\x55\x66",
        battery=0x04,
    )
    sample = dsu_from_hand(hand, slot=0, timestamp_us=1)
    assert sample.buttons1 & BTN_A
    assert sample.buttons1 & BTN_Y
    assert sample.right_y == 255
    # A lone right Joy-Con also fills the left stick of its own DSU slot.
    assert sample.left_y == 255


def test_live_client_gets_only_its_slot():
    asyncio.run(_live_client())


def test_publish_clears_disconnected_slot_and_keeps_subscription():
    server = DsuServer("127.0.0.1", 0, server_id=42)

    class Transport:
        def sendto(self, packet, addr):
            packets.append(packet)

    packets = []
    server.transport = Transport()
    addr = ("127.0.0.1", 12345)
    subscribe = _client(struct.pack("<I", TYPE_DATA) + bytes([1, 0]) + bytes(6))
    info = _client(struct.pack("<IiB", TYPE_INFO, 1, 0))
    server.handle(subscribe, addr)
    server.publish({0: _sample(0, 3.0), 1: _sample(1, 9.0)})
    assert decode_pad(packets[-1]).pitch == 3.0
    server.publish({1: _sample(1, 9.0)})
    assert len(packets) == 1
    server.handle(info, addr)
    assert packets[-1][21] == 0
    server.publish({0: _sample(0, 5.0)})
    reconnected = decode_pad(packets[-1])
    assert reconnected.pitch == 5.0
    assert reconnected.packet_number == 2


async def _live_client() -> None:
    server = DsuServer("127.0.0.1", 0, server_id=42, timeout_s=2.0)
    port = await server.start()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(1.0)
        subscribe = _client(struct.pack("<I", TYPE_DATA) + bytes([0x01, 0x00]) + b"\x00" * 6)
        info = _client(struct.pack("<i", 1) + bytes([0]) + struct.pack("<I", 0)[:0])
        # Info body is type + int32 count + slot bytes. Rebuild it explicitly.
        info = _client(struct.pack("<Ii", TYPE_INFO, 1) + bytes([0]))
        version = _client(struct.pack("<I", TYPE_VERSION))
        sock.sendto(version, ("127.0.0.1", port))
        await asyncio.sleep(0.05)
        data, _addr = sock.recvfrom(128)
        decoded = decode(data)
        assert decoded.crc_ok and decoded.msg_type == TYPE_VERSION
        assert struct.unpack_from("<H", decoded.payload, 0)[0] == 1001

        sock.sendto(info, ("127.0.0.1", port))
        await asyncio.sleep(0.05)
        data, _addr = sock.recvfrom(128)
        assert decode(data).msg_type == TYPE_INFO
        assert data[20] == 0  # slot echoed
        assert data[21] == 0  # not connected yet

        sock.sendto(subscribe, ("127.0.0.1", port))
        await asyncio.sleep(0.05)
        server.push(_sample(0, 3.0))
        server.push(_sample(1, 9.0))
        first, _addr = sock.recvfrom(128)
        pad = decode_pad(first)
        assert pad.slot == 0
        assert pad.pitch == 3.0
        sock.settimeout(0.2)
        try:
            extra, _addr = sock.recvfrom(128)
        except socket.timeout:
            extra = b""
        assert extra == b"" or decode_pad(extra).slot == 0
    finally:
        server.close()
        sock.close()


def test_udp_reset_is_disabled_on_windows():
    import sys
    from joycon2link.dsu.server import disable_udp_reset

    if sys.platform != "win32":
        assert disable_udp_reset(None) is False
        return
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        assert disable_udp_reset(sock) is True
    finally:
        sock.close()


def test_a_dead_client_is_dropped_instead_of_raising():
    from joycon2link.dsu.codec import PadSample
    from joycon2link.dsu.server import DsuServer

    class Transport:
        def sendto(self, _data, _addr):
            raise OSError(10054, "connection reset")

    server = DsuServer("127.0.0.1", 0, server_id=1)
    server.transport = Transport()
    client = __import__("joycon2link.dsu.server", fromlist=["_Client"])._Client(("127.0.0.1", 9), 0.0)
    server.clients[client.addr] = client
    sample = PadSample(slot=0, connected=True, mac=b"\xaa" * 6, battery=5, packet_number=1,
                       buttons0=0, buttons1=0, home=1, left_x=128, left_y=128, right_x=128,
                       right_y=128, timestamp_us=1, accel=(0.0, -1.0, 0.0), pitch=0.0, yaw=0.0, roll=0.0)
    server._send_pad(client, sample)
    assert server.clients == {}
