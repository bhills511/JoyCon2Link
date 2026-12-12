"""Plain-text status used by the console UI and the tests."""

from __future__ import annotations

from joycon2link.ui.button_labels import describe_buttons

from joycon2link.hub import Snapshot


def format_status(snapshot: Snapshot) -> str:
    parts = [
        f"Dongle   {snapshot.dongle}",
        f"DSU      {snapshot.dsu}",
        *([f"Notice   {snapshot.notice}"] if snapshot.notice else []),
        "",
        *snapshot.lines,
        "",
        f"Pad  L {snapshot.pad.left_stick[0]:+.2f},{snapshot.pad.left_stick[1]:+.2f}"
        f"   R {snapshot.pad.right_stick[0]:+.2f},{snapshot.pad.right_stick[1]:+.2f}"
        f"   buttons {describe_buttons(snapshot.pad.pressed_names())}",
    ]
    if snapshot.log:
        parts.append("")
        parts.extend(snapshot.log[-6:])
    return "\n".join(parts)
