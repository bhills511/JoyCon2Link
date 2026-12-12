"""HD rumble group encoding.

Bit layout from joycon2android docs/protocol.md, which cites SDL's
SDL_hidapi_switch2.c and Nadeflore/switch2-controllers. Frequencies are the
SDL pair. Full-scale amplitude is SDL's 29000 cap expressed in a 10-bit field:
29000 >> 6 = 453, i.e. 0x1C5. The earlier 0x060 was 21% of that, so every
rumble this program sent was about 4.7x quieter than a real pad asks for.

UNVERIFIED on hardware in this project.
"""

from __future__ import annotations

HF_FREQ = 0x187
LF_FREQ = 0x112
FULL_AMPLITUDE = 0x1C5


def pack_subframe(high_freq: int, high_amp: int, low_freq: int, low_amp: int) -> bytes:
    value = (
        (high_freq & 0x3FF)
        | ((high_amp & 0x3FF) << 10)
        | ((low_freq & 0x3FF) << 20)
        | ((low_amp & 0x3FF) << 30)
    )
    return value.to_bytes(5, "little")


def unpack_subframe(raw: bytes) -> tuple[int, int, int, int]:
    value = int.from_bytes(raw[:5], "little")
    return (
        value & 0x3FF,
        (value >> 10) & 0x3FF,
        (value >> 20) & 0x3FF,
        (value >> 30) & 0x3FF,
    )


def amplitude_from_byte(level: int, full: int = FULL_AMPLITUDE) -> int:
    level = max(0, min(255, level))
    return (level * full) // 255


def rumble_steps(kind: str) -> list[tuple[float, int]]:
    """Seconds-from-start and 10-bit amplitude. tick, accept, and reject differ.

    UNVERIFIED on a Joy-Con 2. The HD rumble bytes are the public layout;
    whether this controller plays them has to be checked on hardware.
    """

    soft = FULL_AMPLITUDE // 3
    firm = FULL_AMPLITUDE
    if kind == "mouse_toggle":
        amplitude = FULL_AMPLITUDE // 5
        return [(0.0, amplitude), (0.012, amplitude), (0.024, amplitude), (0.036, amplitude), (0.048, 0)]
    if kind == "tick":
        return [(0.0, soft), (0.09, 0)]
    if kind == "accept":
        return [(0.0, firm // 2), (0.18, 0)]
    if kind == "reject":
        return [(0.0, firm), (0.1, 0), (0.2, firm), (0.3, 0), (0.4, firm), (0.58, 0)]
    return [(0.0, 0)]


def level_steps(level: int, hold_s: float = 0.2) -> list[tuple[float, int]]:
    """A game's rumble strength, held briefly and then stopped.

    DSU rumble arrives as a level, not as one of the app's own patterns, so the
    level maps straight onto amplitude and the tail returns to zero.
    """

    return [(0.0, amplitude_from_byte(level)), (max(0.05, hold_s), 0)]


def encode_rumble_packet(counter: int, amplitude: int, *, pro: bool = False) -> bytes:
    """One vibration write, laid out the way SDL's Switch 2 driver does it.

    Byte 0 identifies the controller (0x01 Joy-Con, 0x02 Pro), byte 1 carries
    the group header with a counter nibble that must change on every write, and
    a single 5-byte HD frame follows. The actuator plays the last frame it was
    given, so the sender repeats this every ~12 ms to keep it going.
    """

    frame = pack_subframe(HF_FREQ, amplitude, LF_FREQ, amplitude)
    head = bytes([0x02 if pro else 0x01, 0x50 | (counter & 0x0F)])
    return head + frame + bytes(10)
