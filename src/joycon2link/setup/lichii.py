"""Generate Lichii input profiles from JoyCon2Link's DSU output."""

from __future__ import annotations

import re
from datetime import datetime
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import NamedTemporaryFile

from joycon2link.config import AppConfig
from joycon2link.dsu import codec
from joycon2link.output.players import LAYOUT_R_P1, dual_motion_slots, split_layout


LEFT = {
    "minus": codec.BTN_SHARE,
    "lstick": codec.BTN_L3,
    "dup": codec.BTN_UP,
    "ddown": codec.BTN_DOWN,
    "dleft": codec.BTN_LEFT,
    "dright": codec.BTN_RIGHT,
    "l": codec.BTN_L1 << 8,
    "zl": codec.BTN_L2 << 8,
    "slleft": codec.BTN_R1 << 8,
    "srleft": codec.BTN_R2 << 8,
    "screenshot": 0x80000,
}
RIGHT = {
    "a": codec.BTN_B << 8,
    "b": codec.BTN_A << 8,
    "x": codec.BTN_Y << 8,
    "y": codec.BTN_X << 8,
    "plus": codec.BTN_OPTIONS,
    "rstick": codec.BTN_R3,
    "r": codec.BTN_R1 << 8,
    "zr": codec.BTN_R2 << 8,
    "slright": codec.BTN_L1 << 8,
    "srright": codec.BTN_L2 << 8,
    "home": 0x40000,
}
CONTROL_KEYS = tuple(f"button_{name}" for name in (*LEFT, *RIGHT)) + (
    "lstick", "rstick", "motionleft", "motionright",
)


class LichiiMappings:
    def __init__(self, cfg: AppConfig, servers: list[str]) -> None:
        self.host = "127.0.0.1" if cfg.dsu_host in {"0.0.0.0", "localhost"} else cfg.dsu_host
        self.port = cfg.dsu_port
        self.guid = IPv4Address(self.host).packed.hex().zfill(32)
        self.dual_slots = dual_motion_slots(cfg.right_slot, cfg.left_slot, cfg.dual_motion)
        if set(self.dual_slots.values()) - set(range(4)) or len(set(self.dual_slots.values())) != 2:
            raise ValueError("Lichii needs two distinct JoyCon2Link motion slots between 0 and 3.")
        server = f"{self.host}:{self.port}"
        self.servers = servers if server in servers else [*servers, server]
        # Lichii indexes four pads per server in the configured order.
        self.pad_offset = self.servers.index(server) * 4

    def _binding(self, slot: int, detail: str) -> str:
        return f'"engine:cemuhookudp,guid:{self.guid},port:{self.port},pad:{self.pad_offset + slot},{detail}"'

    def _native_side(self, side: str, slot: int, *, upright: bool = False) -> dict[str, str]:
        buttons = LEFT if side == "left" else RIGHT
        right = side == "right"
        result = {}
        for name, mask in buttons.items():
            result[f"button_{name}"] = self._binding(slot, f"button:{mask}")
        first_axis = 2 if right and not upright else 0
        result["rstick" if right else "lstick"] = self._binding(
            slot, f"axis_x:{first_axis},axis_y:{first_axis + 1}"
        )
        result[f"motion{side}"] = self._binding(slot, "motion:0")
        return result

    def dual(self) -> dict[str, str]:
        return {
            "type": "1",
            **self._native_side("left", self.dual_slots["left"]),
            **self._native_side("right", self.dual_slots["right"]),
        }

    def single(self, side: str, slot: int, mode: str) -> dict[str, str]:
        if mode == "single":
            return {"type": "2" if side == "left" else "3", **self._native_side(side, slot, upright=True)}
        # JoyCon2Link already rotates the stick and face cluster in sideways mode.
        # A Pro Controller plan lets Lichii read that rotation directly.
        buttons = {name: RIGHT[name] for name in ("a", "b", "x", "y", "plus", "home", "r", "zr")}
        buttons.update({name: LEFT[name] for name in ("minus", "screenshot", "l", "zl", "lstick")})
        return {
            "type": "0",
            **{f"button_{name}": self._binding(slot, f"button:{mask}") for name, mask in buttons.items()},
            "lstick": self._binding(slot, "axis_x:0,axis_y:1"),
            "motionleft": self._binding(slot, "motion:0"),
        }

    def profiles(self) -> dict[str, dict[str, str]]:
        profiles = {"JoyCon2Link Dual": self.dual()}
        for slot in (0, 1):
            for side in ("left", "right"):
                for mode, label in (("sideways", "Sideways"), ("single", "Upright")):
                    name = f"JoyCon2Link P{slot + 1} {side.title()} {label}"
                    profiles[name] = self.single(side, slot, mode)
        return profiles

    def active_players(self, grip: dict) -> tuple[dict[str, str], dict[str, str]]:
        layout = grip["layout"]
        modes = {side: grip[side] for side in ("left", "right")}
        if not split_layout(layout):
            if any(mode != "dual" for mode in modes.values()):
                raise ValueError("Select a two-player layout for single Joy-Cons, or set both Joy-Cons to Dual.")
            return self.dual(), {}
        order = ("right", "left") if layout == LAYOUT_R_P1 else ("left", "right")
        p1, p2 = order
        return self.single(p1, 0, modes[p1]), self.single(p2, 1, modes[p2])


def _controls(mapping: dict[str, str], *, prefix: str = "") -> dict[str, str]:
    values = {"type": mapping.get("type", "0"), "connected": "true" if mapping else "false"}
    values.update({key: mapping.get(key, "[empty]") for key in CONTROL_KEYS})
    return {
        f"{prefix}{key}{suffix}": entry
        for key, value in values.items()
        for suffix, entry in (("", value), ("\\default", "false"))
    }


def _updated_config(original: str, cfg: AppConfig, grip: dict) -> tuple[str, LichiiMappings]:
    sections = re.split(r"(?m)(^\[[^\]\r\n]+\][^\S\r\n]*$)", original)
    try:
        controls_index = sections.index("[Controls]") + 1
    except ValueError as exc:
        raise ValueError("Choose Lichii's qt-config.ini with a [Controls] section.") from exc
    lines = sections[controls_index].splitlines()
    servers_line = next((line for line in lines if line.startswith("udp_input_servers=")), "")
    servers = [item.strip() for item in servers_line.partition("=")[2].strip('"').split(",") if item.strip()]
    mappings = LichiiMappings(cfg, servers)
    fields = {
        "udp_input_servers": f'"{",".join(mappings.servers)}"',
        "udp_input_servers\\default": "false",
        "enable_udp_controller": "true",
        "enable_udp_controller\\default": "false",
        "motion_enabled": "true",
        "motion_enabled\\default": "false",
    }
    for index, mapping in enumerate(mappings.active_players(grip)):
        fields.update(_controls(mapping, prefix=f"player_{index}_"))
    kept = [line for line in lines if line.partition("=")[0] not in fields]
    sections[controls_index] = "\n" + "\n".join(
        [*kept[1:], *(f"{key}={value}" for key, value in fields.items()), ""]
    )
    return "".join(sections), mappings


def _write_atomic(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, prefix=".joycon2link-", delete=False) as handle:
        temp = Path(handle.name)
        handle.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def install_mappings(config_path: Path, cfg: AppConfig, grip: dict) -> Path | None:
    """Install named profiles and apply the current grip to Lichii's P1/P2."""

    if config_path.name.lower() != "qt-config.ini":
        raise ValueError("Select Lichii's qt-config.ini.")
    if not cfg.dsu_enable:
        raise ValueError("Enable JoyCon2Link's DSU server before setting up Lichii.")
    original = config_path.read_bytes()
    encoding = "utf-8-sig" if original.startswith(b"\xef\xbb\xbf") else "utf-8"
    newline = "\r\n" if b"\r\n" in original else "\n"
    text = original.decode(encoding).replace("\r\n", "\n")
    updated_text, mappings = _updated_config(text, cfg, grip)
    updated = updated_text.replace("\n", newline).encode(encoding)
    profiles_dir = config_path.parent / "input"
    profiles_dir.mkdir(exist_ok=True)
    for name, mapping in mappings.profiles().items():
        entries = "\n".join(f"{key}={value}" for key, value in _controls(mapping).items())
        _write_atomic(profiles_dir / f"{name}.ini", f"[Controls]\n{entries}\n".encode("utf-8"))
    if updated == original:
        return None
    backup = config_path.with_name(f"qt-config-before-JoyCon2Link-{datetime.now():%Y%m%d-%H%M%S-%f}.bak")
    with backup.open("xb") as handle:
        handle.write(original)
    _write_atomic(config_path, updated)
    return backup
