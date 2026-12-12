"""Readable names for the buttons the pad actually reports.

The internal names are lowercase and terse (`zl`, `plus`, `stick_l`). Wherever
one is shown to a person it should read like the label on the controller.
"""

from __future__ import annotations

BUTTON_LABELS = {
    "a": "A",
    "b": "B",
    "x": "X",
    "y": "Y",
    "l": "L",
    "r": "R",
    "zl": "ZL",
    "zr": "ZR",
    "plus": "+",
    "minus": "−",
    "home": "Home",
    "capture": "Capture",
    "stick_l": "Left stick click",
    "stick_r": "Right stick click",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
}

_ORDER = list(BUTTON_LABELS)


def describe_buttons(names) -> str:
    """A stable, readable list: ZL, R, +, Up …  or an em dash when none."""

    seen = {str(name).lower() for name in names or ()}
    ordered = [BUTTON_LABELS[name] for name in _ORDER if name in seen]
    ordered += sorted(BUTTON_LABELS.get(name, name) for name in seen - set(_ORDER))
    return ", ".join(ordered) if ordered else "—"
