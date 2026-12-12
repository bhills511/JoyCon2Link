"""Cemuhook server on 127.0.0.1.

Each slot is delivered only to clients that subscribed to it, or to clients
that subscribed to every controller. Dolphin overwrites its pad with every
datagram and ignores the slot byte, so a client that asked for one slot must
not also receive the other hand.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from dataclasses import dataclass, field

from joycon2link.dsu.codec import (
    MODEL_FULL_GYRO,
    TYPE_DATA,
    TYPE_INFO,
    TYPE_MOTORS,
    TYPE_RUMBLE,
    TYPE_VERSION,
    ClientRequest,
    PadSample,
    decode_request,
    encode_info,
    encode_pad,
    encode_version,
)

log = logging.getLogger(__name__)


@dataclass
class _Client:
    addr: tuple
    last: float
    all_slots: bool = False
    slots: set[int] = field(default_factory=set)
    macs: set[bytes] = field(default_factory=set)
    counters: dict[int, int] = field(default_factory=dict)

    def wants(self, slot: int, mac: bytes) -> bool:
        if self.all_slots:
            return True
        if slot in self.slots:
            return True
        return mac in self.macs and any(mac)


SIO_UDP_CONNRESET = 0x9800000C


def disable_udp_reset(sock) -> bool:
    """Windows only: stop ICMP port-unreachable from failing this socket.

    A client that closes mid-push makes the next recvfrom raise WSAECONNRESET.
    On the Proactor loop that kills the datagram reader for every client and
    the server goes deaf while still bound. Python 3.14 does not expose the
    ioctl as a socket constant, so it is issued through WSAIoctl directly, with
    the SOCKET as a pointer because a c_ulong would truncate it on 64-bit.
    """

    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        value = wintypes.BOOL(False)
        returned = wintypes.DWORD(0)
        ws2_32 = ctypes.WinDLL("ws2_32", use_last_error=True)
        ws2_32.WSAIoctl.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        rc = ws2_32.WSAIoctl(
            ctypes.c_void_p(int(sock.fileno())),
            SIO_UDP_CONNRESET,
            ctypes.byref(value),
            ctypes.sizeof(value),
            None,
            0,
            ctypes.byref(returned),
            None,
            None,
        )
        if rc == 0:
            return True
        log.warning("SIO_UDP_CONNRESET failed: %s", ctypes.get_last_error())
    except Exception as exc:  # pragma: no cover - Windows only
        log.warning("SIO_UDP_CONNRESET unavailable: %s", exc)
    return False


class DsuServer:
    def __init__(
        self,
        host: str,
        port: int,
        server_id: int,
        timeout_s: float = 5.0,
        on_rumble=None,
    ) -> None:
        self.host = host
        self.port = port
        self.server_id = server_id & 0xFFFFFFFF
        self.timeout_s = timeout_s
        self.transport: asyncio.DatagramTransport | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._factory = None
        self.clients: dict[tuple, _Client] = {}
        self.latest: dict[int, PadSample] = {}
        self.rumble: dict[int, tuple[int, int]] = {}
        self.on_rumble = on_rumble

    async def start(self) -> int:
        loop = asyncio.get_running_loop()

        def factory():
            return _Protocol(self)

        import socket as _socket
        sock = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        sock.bind((self.host, self.port))
        disable_udp_reset(sock)
        sock.setblocking(False)
        self._loop = loop
        self._factory = factory
        transport, _protocol = await loop.create_datagram_endpoint(factory, sock=sock)
        self.transport = transport
        sockname = transport.get_extra_info("sockname")
        bound = int(sockname[1]) if sockname else self.port
        self.port = bound
        log.info("DSU listening on %s:%s", self.host, bound)
        return bound

    def close(self) -> None:
        if self.transport is not None:
            self.transport.close()
            self.transport = None

    def handle(self, data: bytes, addr: tuple) -> None:
        request = decode_request(data)
        if request is None:
            return
        now = time.monotonic()
        client = self.clients.get(addr)
        if client is None:
            client = _Client(addr=addr, last=now)
            self.clients[addr] = client
        client.last = now
        self._apply(client, request)
        self._reply(client, request)

    def publish(self, samples: dict[int, PadSample]) -> None:
        """Publish the current slots while preserving client registrations."""
        self.latest = samples.copy()
        for sample in samples.values():
            self.push(sample)

    def push(self, sample: PadSample) -> None:
        """Send one pad packet to every client currently subscribed to the slot."""

        self.latest[sample.slot] = sample
        self._expire()
        if self.transport is None:
            return
        for client in tuple(self.clients.values()):
            if client.wants(sample.slot, sample.mac):
                self._send_pad(client, sample)

    def _apply(self, client: _Client, request: ClientRequest) -> None:
        if request.msg_type != TYPE_DATA and request.msg_type != TYPE_RUMBLE:
            return
        flags = request.register_flags
        if flags == 0:
            client.all_slots = True
            return
        if flags & 1:
            client.slots.add(request.slot & 0xFF)
        if flags & 2:
            client.macs.add(bytes(request.mac[:6]))
        if request.msg_type == TYPE_RUMBLE:
            slot = request.slot if (flags & 1) else 0
            self.rumble[slot] = (request.rumble_motor, request.rumble_intensity)
            if self.on_rumble is not None:
                try:
                    self.on_rumble(slot, request.rumble_motor, request.rumble_intensity)
                except Exception:
                    logging.getLogger(__name__).warning("rumble bridge failed", exc_info=True)

    def _reply(self, client: _Client, request: ClientRequest) -> None:
        if self.transport is None:
            return
        if request.msg_type == TYPE_VERSION:
            self.transport.sendto(encode_version(self.server_id), client.addr)
            return
        if request.msg_type == TYPE_INFO:
            slots = request.slots or [0, 1, 2, 3]
            for slot in slots:
                sample = self.latest.get(slot)
                if sample is None or not sample.connected:
                    packet = encode_info(self.server_id, slot, connected=False)
                else:
                    packet = encode_info(
                        self.server_id,
                        slot,
                        connected=True,
                        mac=sample.mac,
                        battery=sample.battery,
                        model=sample.model,
                    )
                self.transport.sendto(packet, client.addr)
            return
        if request.msg_type == TYPE_MOTORS:
            # Two motors on a Joy-Con pair slot, reported as a connected pad
            # would be. A short info-like reply is enough for clients that ask.
            sample = self.latest.get(request.slot)
            packet = encode_info(
                self.server_id,
                request.slot,
                connected=bool(sample and sample.connected),
                mac=sample.mac if sample else b"\x00" * 6,
                battery=sample.battery if sample else 0,
                model=MODEL_FULL_GYRO,
            )
            self.transport.sendto(packet, client.addr)

    def _send_pad(self, client: _Client, sample: PadSample) -> None:
        number = client.counters.get(sample.slot, 0) + 1
        client.counters[sample.slot] = number & 0xFFFFFFFF
        outgoing = PadSample(**{**sample.__dict__, "packet_number": number})
        assert self.transport is not None
        try:
            self.transport.sendto(encode_pad(self.server_id, outgoing), client.addr)
        except OSError as exc:
            # The client's port is gone. Forget it rather than failing the loop.
            log.info("dropping DSU client %s: %s", client.addr, exc)
            self.clients.pop(client.addr, None)

    def _expire(self) -> None:
        now = time.monotonic()
        stale = [
            addr
            for addr, client in self.clients.items()
            if now - client.last > self.timeout_s
        ]
        for addr in stale:
            del self.clients[addr]


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, server: DsuServer) -> None:
        self.server = server

    def error_received(self, exc: Exception) -> None:
        log.debug("DSU socket error ignored: %s", exc)

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        self.server.handle(data, addr)
