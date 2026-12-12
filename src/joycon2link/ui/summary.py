"""Text the tray and the window share. No Qt imports."""

from __future__ import annotations

_SHORT = {
    "left": "L",
    "right": "R",
    "pro": "Pro",
    "gamecube": "GC",
}


def battery_text(battery_mv: int | None, charging_state: int | None) -> str:
    if charging_state == 0x34:
        charge = "charging"
    elif charging_state == 0x20:
        charge = "full"
    else:
        charge = ""
    if not battery_mv:
        return charge or "—"
    if battery_mv >= 3900:
        level = "high"
    elif battery_mv >= 3600:
        level = "good"
    elif battery_mv >= 3400:
        level = "ok"
    elif battery_mv >= 3200:
        level = "low"
    else:
        level = "critical"
    if charge:
        return f"{level} · {charge} · {battery_mv} mV"
    return f"{level} · {battery_mv} mV"


def connection_summary(dongle: str, controllers: tuple[dict, ...] | list[dict]) -> str:
    """One line for the tray: dongle id and each controller's link."""

    radio = (dongle or "dongle").strip().splitlines()[0]
    if len(radio) > 42:
        radio = radio[:40] + "…"
    if not controllers:
        return f"{radio} · no controllers"
    parts: list[str] = []
    for info in controllers:
        tag = _SHORT.get(str(info.get("model") or ""), "?")
        if not info.get("connected"):
            detail = str(info.get("detail") or "down")
            parts.append(f"{tag} {detail}")
            continue
        interval = info.get("interval_ms")
        iv = f"{interval:.1f} ms" if isinstance(interval, (int, float)) else "—"
        hz = float(info.get("hz") or 0.0)
        parts.append(f"{tag} up {iv} {hz:.0f} Hz")
    return f"{radio} · " + " · ".join(parts)
