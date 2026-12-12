"""Send physical Joy-Con reports to Lichii's local Direct receiver."""

import socket
import struct
import time

from joycon2link.protocol.ids import ACCEL_LSB_PER_G, GYRO_DPS_PER_LSB


_PACKET = struct.Struct("<4sBBBBQI8f")
_OPTICAL_PACKET = struct.Struct("<4sBBBBHH")
_ENDPOINT = ("127.0.0.1", 26771)
_ZERO = (0.0, 0.0, 0.0)


class LichiiDirect:
    def __init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setblocking(False)
        self._mask = 0
        self._expires = 0.0
        self._next_poll = 0.0

    def requested(self, side: int) -> bool:
        now = time.monotonic()
        if now >= self._next_poll:
            self._next_poll = now + 0.003
            for _ in range(16):
                try:
                    data, sender = self._socket.recvfrom(32)
                except OSError:
                    break
                if sender == _ENDPOINT and len(data) == 6 and data[:5] == b"J2LQ\x01" and data[5] <= 3:
                    self._mask, self._expires = data[5], now + 0.25
        return now < self._expires and bool(self._mask & (1 << side))

    def send(
        self,
        side: int,
        buttons: int = 0,
        stick: tuple[float, float] = (0.0, 0.0),
        accel: tuple[int, int, int] | None = None,
        gyro: tuple[int, int, int] | None = None,
        *,
        connected: bool = True,
    ) -> None:
        flags = int(connected)
        rates = gravity = _ZERO
        if connected and accel is not None and gyro is not None:
            flags |= 2
            # Match the body basis implied by the hardware-checked default
            # DSU axis mapping and Lichii's DSU receiver. Use physical units.
            rates = tuple(value * GYRO_DPS_PER_LSB / 360.0 for value in gyro)
            gravity = tuple(-value / ACCEL_LSB_PER_G for value in accel)
        packet = _PACKET.pack(
            b"J2LK", 1, side, flags, 0, time.monotonic_ns() // 1000, buttons,
            stick[0], -stick[1], *rates, *gravity,
        )
        self._send(packet)

    def send_optical(self, side: int, x: int, y: int, *, on_surface: bool) -> None:
        self._send(_OPTICAL_PACKET.pack(b"J2LM", 1, side, int(on_surface), 0, x, y))

    def _send(self, packet: bytes) -> None:
        try:
            self._socket.sendto(packet, _ENDPOINT)
        except OSError:
            # Discard transient UDP errors so Direct never interrupts input.
            pass
