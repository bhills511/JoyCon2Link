"""Joy-Con pair presets for a two-player emulator.

P1 is always DSU slot 0 and the first virtual pad created after a layout
change. P2 is slot 1 and the second pad. The preset does not edit emulator
config files; the user maps those two devices once.
"""

from __future__ import annotations

from dataclasses import dataclass

LAYOUT_DUAL = "dual"
LAYOUT_L_P1 = "l_p1"
LAYOUT_R_P1 = "r_p1"
LAYOUTS = (LAYOUT_DUAL, LAYOUT_L_P1, LAYOUT_R_P1)

LAYOUT_LABELS = {
    LAYOUT_DUAL: "Dual = P1",
    LAYOUT_L_P1: "L = P1, R = P2",
    LAYOUT_R_P1: "R = P1, L = P2",
}


def normalize_layout(value: str) -> str:
    text = str(value or "").strip().lower().replace(" ", "").replace("-", "_")
    aliases = {
        "dual": LAYOUT_DUAL,
        "dual_p1": LAYOUT_DUAL,
        "p1": LAYOUT_DUAL,
        "l_p1": LAYOUT_L_P1,
        "left": LAYOUT_L_P1,
        "l": LAYOUT_L_P1,
        "r_p1": LAYOUT_R_P1,
        "right": LAYOUT_R_P1,
        "r": LAYOUT_R_P1,
    }
    return aliases.get(text, LAYOUT_DUAL)


def layout_label(value: str) -> str:
    return LAYOUT_LABELS[normalize_layout(value)]


def next_layout(value: str) -> str:
    current = normalize_layout(value)
    index = LAYOUTS.index(current)
    return LAYOUTS[(index + 1) % len(LAYOUTS)]


def split_layout(value: str) -> bool:
    return normalize_layout(value) in {LAYOUT_L_P1, LAYOUT_R_P1}


@dataclass(frozen=True)
class PlayerSeat:
    player: int
    slot: int
    side: str
    address: str


def assign_seats(
    layout: str,
    *,
    left: str | None,
    right: str | None,
    dual_motion: str = "right",
) -> tuple[PlayerSeat, ...]:
    """Seats in creation order. Missing Joy-Cons are omitted, never renumbered.

    Dual keeps a single P1 seat for the merged pad. Motion is not folded into
    that seat: each Joy-Con keeps its own DSU slot (`dual_motion_slots`).
    Split layouts put each sideways Joy-Con on a fixed player, so L = P1 does
    not become pad 1 just because it connected first.
    """

    layout = normalize_layout(layout)
    motion = "left" if str(dual_motion).lower() == "left" else "right"
    if layout == LAYOUT_DUAL:
        address = left if motion == "left" else right
        if address is None:
            address = right if motion == "left" else left
        if address is None:
            return ()
        return (PlayerSeat(1, 0, "combined", address),)
    order = (("left", left, 1, 0), ("right", right, 2, 1))
    if layout == LAYOUT_R_P1:
        order = (("right", right, 1, 0), ("left", left, 2, 1))
    seats = []
    for side, address, player, slot in order:
        if address:
            seats.append(PlayerSeat(player, slot, side, address))
    return tuple(seats)


def dual_motion_slots(right_slot: int, left_slot: int, dual_motion: str = "right") -> dict[str, int]:
    """DSU slots for a dual pair. Default is right on 0 and left on 1.

    `dual_motion` "left" swaps those two preferences so Motion 1 can be the
    left Joy-Con. Callers still have to keep the claimed slots unique.
    """

    if str(dual_motion).lower() == "left":
        return {"left": int(right_slot), "right": int(left_slot)}
    return {"right": int(right_slot), "left": int(left_slot)}
