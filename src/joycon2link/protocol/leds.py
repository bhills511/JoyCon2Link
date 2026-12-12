"""Player LED masks.

A dual-mode pair shares the player-1 pattern, the way a pair does on a
Switch. Sideways Joy-Cons and other whole controllers each take the next
player number. Masks are the low nibble already used by player_leds:
0x01, 0x02, 0x04, 0x08. Which lamps a Joy-Con 2 actually lights for those
bits has not been checked on hardware.
"""

from __future__ import annotations

PLAYER_MASKS = (0x01, 0x02, 0x04, 0x08)


def assign_players(
    controllers: list[tuple[str, str, str]], order: list[str] | None = None
) -> dict[str, int]:
    """Map address -> LED mask.

    Each row is (address, model, mode). model is left/right/pro/gamecube.
    mode is dual or sideways. Only connected controllers should be passed.
    """

    dual = [
        row
        for row in controllers
        if row[2] not in {"sideways", "single"} and row[1] in {"left", "right"}
    ]
    solos = [row for row in controllers if row not in dual]
    masks: dict[str, int] = {}
    for address, _model, _mode in dual:
        masks[address] = PLAYER_MASKS[0]
    player = 1 if not dual else 2
    rank = {"right": 0, "left": 1, "pro": 2, "gamecube": 3}
    if order is not None:
        # The caller knows which slot each pad took, so the lamp follows the
        # player number the pad actually got instead of the hand.
        places = {address: index for index, address in enumerate(order)}
        solos = sorted(solos, key=lambda row: (places.get(row[0], 99), rank.get(row[1], 9), row[0]))
    else:
        solos = sorted(solos, key=lambda row: (rank.get(row[1], 9), row[0]))
    for address, _model, _mode in solos:
        masks[address] = PLAYER_MASKS[min(player, 4) - 1]
        player += 1
    return masks
