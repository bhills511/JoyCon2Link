"""Send physical Joy-Con reports to Lichii's local Direct receiver."""

import socket
import struct
import time

from joycon2link.protocol.ids import ACCEL_LSB_PER_G, GYRO_DPS_PER_LSB


_PACKET = struct.Struct("<4sBBBBQI8f")
_ENDPOINT = ("127.0.0.1", 26771)
_ZERO = (0.0, 0.0, 0.0)


class LichiiDirect:
    def __init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setblocking(False)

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
        try:
            self._socket.sendto(packet, _ENDPOINT)
        except OSError:
            # Discard transient UDP errors so Direct never interrupts input.
            pass
