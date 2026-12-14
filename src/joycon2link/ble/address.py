"""Bluetooth addresses as Bumble prints them.

`str(Address)` is `aa:bb:cc:dd:ee:ff/P` for a public address and `/R` for a
random one. Older config keys have no suffix. A bad entry must be skippable:
one rotten line cannot take the radio down.
"""

from __future__ import annotations


def split_address(text: str) -> tuple[str, str | None]:
    """Return (mac, kind). kind is 'public', 'random', or None.

    Raises ValueError when the MAC is not six hex bytes.
    """

    raw = text.strip().lower().replace("-", ":")
    kind: str | None = None
    if "/" in raw:
        mac, suffix = raw.split("/", 1)
        suffix = suffix.strip()
        if suffix in {"p", "public"}:
            kind = "public"
        elif suffix in {"r", "random"}:
            kind = "random"
        else:
            raise ValueError(f"unknown address suffix {suffix!r} in {text!r}")
        raw = mac.strip()
    parts = [part for part in raw.split(":") if part]
    if len(parts) != 6:
        raise ValueError(f"not a 6-byte address: {text!r}")
    try:
        mac = ":".join(f"{int(part, 16):02x}" for part in parts)
    except ValueError as exc:
        raise ValueError(f"non-hex address {text!r}") from exc
    return mac, kind


def lookup_keys(text: str) -> tuple[str, ...]:
    """Every form a config table might have used for this device."""

    raw = text.strip().lower()
    if raw in ("usb-left", "usb-right"):
        return (raw,)
    keys = [raw]
    try:
        mac, kind = split_address(text)
    except ValueError:
        return tuple(dict.fromkeys(keys))
    keys.extend((mac, f"{mac}/p", f"{mac}/r"))
    if kind == "public":
        keys.append(f"{mac}/p")
    elif kind == "random":
        keys.append(f"{mac}/r")
    return tuple(dict.fromkeys(keys))


def guard_key(text: str) -> str:
    """One controller, one key. Drops the /p or /r suffix so both advertised
    address forms of the same Joy-Con cannot run two connect loops."""

    try:
        mac, _kind = split_address(text)
    except ValueError:
        return str(text).strip().lower().split("/")[0]
    return mac


def canonical_key(text: str) -> str:
    """Stable config key. Keeps /p or /r when the suffix was present."""

    try:
        mac, kind = split_address(text)
    except ValueError:
        return text.strip().lower()
    if kind == "public":
        return f"{mac}/p"
    if kind == "random":
        return f"{mac}/r"
    return mac


def remembered_peers(entries: dict[str, str]) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Split a remembered table into (mac, kind, model) rows and skip notes.

    kind is 'public' or 'random'. A missing suffix is random, which is what
    Bumble's Address(mac) uses. A bad MAC or model name is skipped.
    """

    peers: dict[str, tuple[str | None, str]] = {}
    skipped: list[str] = []
    models = {"left", "right", "pro", "gamecube"}
    for key, model in entries.items():
        try:
            mac, kind = split_address(str(key))
        except ValueError as exc:
            skipped.append(f"{key}: {exc}")
            continue
        model_name = str(model).strip().lower()
        if model_name not in models:
            skipped.append(f"{key}: unknown model {model!r}")
            continue
        if mac not in peers or (peers[mac][0] is None and kind is not None):
            peers[mac] = (kind, model_name)
    good = [(mac, kind or "random", model) for mac, (kind, model) in peers.items()]
    return good, skipped
