"""TOML config. Missing keys keep the defaults baked in here."""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


def bundle_root() -> Path:
    """Directory that holds firmware/ and the default config.

    PyInstaller onedir extracts data next to the executable and also under
    _internal / _MEIPASS. Prefer a folder beside the exe so a user can replace
    firmware without rebuilding.
    """

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_root() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return bundle_root()


def firmware_dir() -> Path | None:
    candidates = [
        bundle_root() / "firmware",
        resource_root() / "firmware",
        Path.cwd() / "firmware",
    ]
    for path in candidates:
        if (path / "rtl8821c_fw.bin").is_file():
            return path
    return None


@dataclass
class AppConfig:
    dongle_select: str = "auto"
    force_rtk: bool = True
    allow_denied: bool = False
    interval_ms: float = 7.5
    interval_fallbacks_ms: tuple[float, ...] = (11.25, 15.0)
    latency: int = 0
    supervision_timeout_ms: int = 2000
    # Tear down a link that has carried no reports for this long.
    stale_after_s: float = 5.0
    idle_sleep_minutes: int = 5
    idle_disconnect_minutes: int = 10
    # Interval for a controller that joins while another is already linked.
    # Measured: two hands held 7.5 ms together for fourteen minutes, so this is
    # a knob for deliberate throttling, not a workaround. Default keeps 7.5.
    dual_interval_ms: float = 7.5
    dle_tx_octets: int = 251
    dle_tx_time_us: int = 2120
    mtu: int = 247
    require_sync: bool = True
    feature_gap_s: float = 0.5
    connect_rumble: bool = True
    stick_offset: int = 0x0A
    imu_offset: int = 0x30
    virtual: str = "xbox360"  # xbox360 | ds4 | both | none
    min_hold_ms: float = 34.0
    dsu_enable: bool = True
    dsu_host: str = "127.0.0.1"
    dsu_port: int = 26760
    right_slot: int = 0
    left_slot: int = 1
    pro_slot: int = 0
    sideways_single: str = "off"  # off | cw | ccw
    # Extra quarter turn per side when held sideways: auto | off | cw | ccw.
    sideways_l: str = "auto"
    sideways_r: str = "auto"
    # Which motion axis steers in a wheel game: pitch | yaw | roll.
    steer_l: str = "roll"
    steer_r: str = "roll"
    steer_invert_l: bool = False
    steer_invert_r: bool = False
    accel_lsb_per_g: float = 4096.0
    gyro_dps_per_lsb: float = 2000.0 / 32767.0
    gyro_gain: float = 1.0
    accel_map: tuple[str, str, str] = ("-x", "-z", "+y")
    gyro_map: tuple[str, str, str] = ("+x", "-z", "+y")
    bias_window: int = 240
    bias_threshold_dps: float = 2.4
    stick_deadzone: float = 0.06
    reconnect: bool = True
    reconnect_initial_s: float = 1.0
    reconnect_max_s: float = 15.0
    known_addresses: tuple[str, ...] = ()
    # Addresses this program has already spoken to, with their model name.
    # This is not an allow-list. `known_addresses` still is, when it is set.
    remembered: dict[str, str] = field(default_factory=dict)
    log_path: str = "joycon2link.log"
    # Dump a stack trace to joycon2link.crash.log when a native fault kills the
    # process. Off would only be useful on a read-only install directory.
    fault_log: bool = True
    # Per Joy-Con address (lower case): "dual", "sideways" or "single".
    # Missing means dual.
    modes: dict[str, str] = field(default_factory=dict)
    close_to_tray: bool = False
    minimize_to_tray: bool = True
    start_minimized: bool = False
    start_with_windows: bool = False
    # Windowed builds have no console unless the user turns this on.
    show_console: bool = False
    # How long Capture / C must be held before the recalibrate countdown.
    recal_hold_s: float = 2.0
    recal_buttons: str = "either"  # capture | c | either | both
    recal_passthrough: bool = False
    hid_enable: bool = True
    usb_grip: bool = True
    # After a hand leaves the USB grip, scan and connect wirelessly right away.
    usb_unplug_search: bool = True
    hidhide: bool = False
    # Cloak the raw Joy-Con 2 HID nodes from other apps (Steam) while running.
    hide_joycons: bool = True
    # Extra physical pads, "vid:pid" hex. ViGEm and Microsoft ids are still refused.
    hid_allow: tuple[tuple[int, int], ...] = ()
    # Per HID ident. Off until the user asks to hide that physical pad.
    hid_cloak: dict[str, bool] = field(default_factory=dict)
    # Radial deadzone for HID sticks, including the PDP's idle jitter.
    hid_stick_deadzone: float = 0.08
    hid_deadzones: dict[str, float] = field(default_factory=dict)
    # Per device key. left/right are (center_x, center_y, above_x, above_y, below_x, below_y).
    stick_cals: dict[str, dict] = field(default_factory=dict)
    # Run the 0x15 handshake so a Joy-Con 2 wakes for this PC, not the console.
    claim_pairing: bool = True
    # Address -> the adapter address written into the pad. Address -> the console it left.
    paired_hosts: dict[str, str] = field(default_factory=dict)
    console_hosts: dict[str, str] = field(default_factory=dict)
    # dual | l_p1 | r_p1. Dual is one pad. The other two are sideways pairs.
    player_layout: str = "dual"
    # Which Joy-Con's motion is copied onto DSU slot 0 while the pair is dual.
    dual_motion: str = "right"
    # Empty disables the layout hotkey. Example: ctrl+alt+j
    layout_hotkey: str = ""
    # Hold these on one Joy-Con to switch between dual and the saved game profile.
    mode_hold_s: float = 1.5
    mode_hold_buttons: str = "sl+sr"
    direct_virtual: bool = False
    # Virtual Xbox pad while Lichii Direct is on: auto (only while Steam runs), on, off.
    virtual_with_direct: str = "auto"
    # Focus-aware hand-off (Lichii Direct on): Lichii in front gets Lichii Direct, any other
    # window gets the Xbox pad; Home taps Guide for the Steam overlay over Lichii.
    focus_handoff: bool = True
    direct_local_shortcuts: bool = False
    # Named grip profiles, e.g. "kart". Right now "kart" drives the toggle.
    profiles: dict[str, dict] = field(default_factory=dict)
    active_profile: str = ""
    # bumble = dedicated dongle, winrt = Windows Bluetooth, hid = pads only.
    backend: str = "auto"
    lichii_direct: bool = False
    setup_complete: bool = False
    mouse_sensitivity: float = 1.0
    mouse_acceleration: float = 1.0
    mouse_target: str = "cursor"  # cursor | game
    mouse_combo: str = "sl+sr"
    mouse_hold_s: float = 0.4
    mouse_shortcut: bool = True
    mouse_policy: str = "automatic"
    grip_shortcut: bool = True
    recal_shortcut: bool = True
    layout_shortcut: bool = True
    direct_actions: dict[str, bool] = field(default_factory=dict)
    mouse_feedback: bool = True
    mouse_suppress_clicks: bool = True
    mouse_enabled: dict[str, bool] = field(default_factory=dict)
    config_path: Path | None = None


def _as_tuple(value, cast) -> tuple:
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",") if part.strip()]
        return tuple(cast(part) for part in parts)
    return tuple(cast(part) for part in value)


def load_config(path: Path | None = None) -> AppConfig:
    cfg = AppConfig()
    file_path = path
    if file_path is None:
        for candidate in (
            bundle_root() / "joycon2link.toml",
            Path.cwd() / "joycon2link.toml",
            resource_root() / "joycon2link.toml",
        ):
            if candidate.is_file():
                file_path = candidate
                break
    if file_path is None or not file_path.is_file():
        return cfg
    data = tomllib.loads(file_path.read_text(encoding="utf-8"))
    dongle = data.get("dongle", {})
    link = data.get("link", {})
    output = data.get("output", {})
    dsu = data.get("dsu", {})
    motion = data.get("motion", {})
    buttons = data.get("buttons", {})
    reconnect = data.get("reconnect", {})
    cfg.dongle_select = str(dongle.get("select", cfg.dongle_select))
    cfg.force_rtk = bool(dongle.get("force_rtk", cfg.force_rtk))
    cfg.allow_denied = bool(dongle.get("allow_denied", cfg.allow_denied))
    cfg.interval_ms = float(link.get("interval_ms", cfg.interval_ms))
    if "interval_fallbacks_ms" in link:
        cfg.interval_fallbacks_ms = _as_tuple(link["interval_fallbacks_ms"], float)
    cfg.latency = int(link.get("latency", cfg.latency))
    cfg.supervision_timeout_ms = int(
        link.get("supervision_timeout_ms", cfg.supervision_timeout_ms)
    )
    cfg.stale_after_s = float(link.get("stale_after_s", cfg.stale_after_s))
    cfg.idle_sleep_minutes = max(0, min(1440, int(link.get("idle_sleep_minutes", cfg.idle_sleep_minutes))))
    cfg.idle_disconnect_minutes = max(0, min(1440, int(link.get("idle_disconnect_minutes", cfg.idle_disconnect_minutes))))
    cfg.dual_interval_ms = float(link.get("dual_interval_ms", cfg.dual_interval_ms))
    cfg.dle_tx_octets = int(link.get("dle_tx_octets", cfg.dle_tx_octets))
    cfg.dle_tx_time_us = int(link.get("dle_tx_time_us", cfg.dle_tx_time_us))
    cfg.mtu = int(link.get("mtu", cfg.mtu))
    cfg.require_sync = bool(link.get("require_sync", cfg.require_sync))
    cfg.feature_gap_s = float(link.get("feature_gap_s", cfg.feature_gap_s))
    cfg.connect_rumble = bool(link.get("connect_rumble", cfg.connect_rumble))
    cfg.stick_offset = int(str(link.get("stick_offset", cfg.stick_offset)), 0)
    cfg.imu_offset = int(str(link.get("imu_offset", cfg.imu_offset)), 0)
    cfg.virtual = str(output.get("virtual", cfg.virtual)).lower()
    cfg.min_hold_ms = float(buttons.get("min_hold_ms", cfg.min_hold_ms))
    cfg.dsu_enable = bool(dsu.get("enable", cfg.dsu_enable))
    cfg.dsu_host = str(dsu.get("host", cfg.dsu_host))
    cfg.dsu_port = int(dsu.get("port", cfg.dsu_port))
    cfg.right_slot = int(dsu.get("right_slot", cfg.right_slot))
    cfg.left_slot = int(dsu.get("left_slot", cfg.left_slot))
    cfg.pro_slot = int(dsu.get("pro_slot", cfg.pro_slot))
    cfg.sideways_single = str(dsu.get("sideways_single", cfg.sideways_single)).lower()
    sideways = data.get("sideways", {})
    for side in ("l", "r"):
        value = str(sideways.get(f"{side}_turn", getattr(cfg, f"sideways_{side}"))).lower()
        setattr(cfg, f"sideways_{side}", value if value in {"auto", "off", "cw", "ccw"} else "auto")
        steer = str(sideways.get(f"{side}_steer", getattr(cfg, f"steer_{side}"))).lower()
        setattr(cfg, f"steer_{side}", steer if steer in {"pitch", "yaw", "roll"} else "roll")
        setattr(cfg, f"steer_invert_{side}", bool(sideways.get(f"{side}_steer_invert", False)))
    cfg.accel_lsb_per_g = float(motion.get("accel_lsb_per_g", cfg.accel_lsb_per_g))
    cfg.gyro_dps_per_lsb = float(motion.get("gyro_dps_per_lsb", cfg.gyro_dps_per_lsb))
    cfg.gyro_gain = float(motion.get("gyro_gain", cfg.gyro_gain))
    if "accel_map" in motion:
        cfg.accel_map = _as_tuple(motion["accel_map"], str)  # type: ignore[assignment]
    if "gyro_map" in motion:
        cfg.gyro_map = _as_tuple(motion["gyro_map"], str)  # type: ignore[assignment]
    cfg.bias_window = int(motion.get("bias_window", cfg.bias_window))
    cfg.bias_threshold_dps = float(motion.get("bias_threshold_dps", cfg.bias_threshold_dps))
    cfg.stick_deadzone = float(motion.get("stick_deadzone", cfg.stick_deadzone))
    cfg.reconnect = bool(reconnect.get("enable", cfg.reconnect))
    cfg.reconnect_initial_s = float(reconnect.get("initial_s", cfg.reconnect_initial_s))
    cfg.reconnect_max_s = float(reconnect.get("max_s", cfg.reconnect_max_s))
    if "known" in data:
        cfg.known_addresses = tuple(str(item).lower() for item in data["known"])
    remembered = data.get("remembered", {})
    if isinstance(remembered, dict):
        cfg.remembered = {
            str(addr).lower(): str(model).lower()
            for addr, model in remembered.items()
            if isinstance(model, str)
        }
    modes = data.get("modes", {})
    if isinstance(modes, dict):
        cfg.modes = {
            str(addr).lower(): str(mode).lower()
            for addr, mode in modes.items()
            if str(mode).lower() in {"dual", "sideways", "single"}
        }
    gui = data.get("gui", {})
    cfg.close_to_tray = bool(gui.get("close_to_tray", cfg.close_to_tray))
    cfg.minimize_to_tray = bool(gui.get("minimize_to_tray", cfg.minimize_to_tray))
    cfg.start_minimized = bool(gui.get("start_minimized", cfg.start_minimized))
    cfg.start_with_windows = bool(gui.get("start_with_windows", cfg.start_with_windows))
    cfg.show_console = bool(gui.get("show_console", cfg.show_console))
    recal = data.get("recal", {})
    cfg.recal_hold_s = float(recal.get("hold_s", cfg.recal_hold_s))
    cfg.recal_buttons = str(recal.get("buttons", cfg.recal_buttons)).lower()
    if cfg.recal_buttons not in {"capture", "c", "either", "both"}:
        cfg.recal_buttons = "either"
    cfg.recal_passthrough = bool(recal.get("passthrough", cfg.recal_passthrough))
    hid = data.get("hid", {})
    cfg.usb_grip = bool(hid.get("usb_grip", cfg.usb_grip))
    cfg.usb_unplug_search = bool(hid.get("usb_unplug_search", cfg.usb_unplug_search))
    cfg.hid_enable = bool(hid.get("enable", cfg.hid_enable))
    cfg.hidhide = bool(hid.get("hidhide", cfg.hidhide))
    cfg.hide_joycons = bool(hid.get("hide_joycons", cfg.hide_joycons))
    allow_pairs: list[tuple[int, int]] = []
    for item in hid.get("allow", ()) or ():
        text = str(item).strip().lower().replace("usb:", "")
        if ":" not in text:
            continue
        vid_s, pid_s = text.split(":", 1)
        try:
            allow_pairs.append((int(vid_s, 16), int(pid_s, 16)))
        except ValueError:
            continue
    cfg.hid_allow = tuple(allow_pairs)
    cloak = hid.get("cloak", {})
    if isinstance(cloak, dict):
        cfg.hid_cloak = {str(key): bool(value) for key, value in cloak.items()}
    pairing = data.get("pairing", {})
    cfg.claim_pairing = bool(pairing.get("claim_host", cfg.claim_pairing))
    for key, table in (("host", cfg.paired_hosts), ("console", cfg.console_hosts)):
        entries = pairing.get(key, {})
        if isinstance(entries, dict):
            table.update({str(addr).lower(): str(value) for addr, value in entries.items()})
    players = data.get("players", {})
    from joycon2link.output.players import normalize_layout

    cfg.player_layout = normalize_layout(str(players.get("layout", cfg.player_layout)))
    motion = str(players.get("dual_motion", cfg.dual_motion)).lower()
    cfg.dual_motion = motion if motion in {"left", "right"} else "right"
    cfg.layout_hotkey = str(players.get("hotkey", cfg.layout_hotkey)).strip()
    cfg.mode_hold_s = float(players.get("mode_hold_s", cfg.mode_hold_s))
    cfg.direct_virtual = bool(players.get("direct_virtual", False))
    mode = str(players.get("virtual_with_direct", "on" if cfg.direct_virtual else "auto")).lower()
    cfg.virtual_with_direct = mode if mode in {"auto", "on", "off"} else "auto"
    cfg.direct_local_shortcuts = bool(players.get("direct_local_shortcuts", cfg.direct_local_shortcuts))
    cfg.focus_handoff = bool(players.get("focus_handoff", cfg.focus_handoff))
    cfg.mode_hold_buttons = str(players.get("mode_hold_buttons", cfg.mode_hold_buttons)).lower()
    cfg.active_profile = str(players.get("profile", cfg.active_profile)).strip().lower()
    profiles = data.get("profiles", {})
    if isinstance(profiles, dict):
        cfg.profiles = {
            str(name).lower(): {str(k): v for k, v in table.items()}
            for name, table in profiles.items()
            if isinstance(table, dict)
        }
    cfg.hid_stick_deadzone = float(hid.get("stick_deadzone", cfg.hid_stick_deadzone))
    zones = hid.get("deadzone", {})
    if isinstance(zones, dict):
        cfg.hid_deadzones = {str(key): float(value) for key, value in zones.items()}
    sticks = data.get("stick_cal", {})
    if isinstance(sticks, dict):
        cfg.stick_cals = {str(key): value for key, value in sticks.items() if isinstance(value, dict)}
    radio = data.get("radio", {})
    backend = str(radio.get("backend", cfg.backend)).lower()
    cfg.backend = backend if backend in {"auto", "bumble", "winrt", "hid"} else "auto"
    cfg.lichii_direct = bool(radio.get("lichii_direct", cfg.lichii_direct))
    setup = data.get("setup", {})
    cfg.setup_complete = bool(setup.get("complete", cfg.setup_complete))
    mouse = data.get("mouse", {})
    cfg.mouse_sensitivity = float(mouse.get("sensitivity", cfg.mouse_sensitivity))
    cfg.mouse_acceleration = float(mouse.get("acceleration", cfg.mouse_acceleration))
    target = str(mouse.get("target", cfg.mouse_target)).lower()
    cfg.mouse_target = target if target in {"cursor", "game"} else "cursor"
    cfg.mouse_combo = str(mouse.get("combo", cfg.mouse_combo))
    cfg.mouse_hold_s = float(mouse.get("hold_s", cfg.mouse_hold_s))
    cfg.mouse_shortcut = bool(mouse.get("shortcut", cfg.mouse_shortcut))
    policy = mouse.get("policy", "automatic")
    cfg.mouse_policy = policy if policy in ("automatic", "manual", "off") else "manual"
    shortcuts = data.get("shortcuts", {})
    for action in ("grip", "recal", "layout", "mouse"):
        if action != "mouse":
            setattr(cfg, action + "_shortcut", bool(shortcuts.get(action, True)))
        cfg.direct_actions[action] = bool(shortcuts.get("direct_" + action, cfg.direct_local_shortcuts))
    cfg.mouse_feedback = bool(mouse.get("feedback", cfg.mouse_feedback))
    cfg.mouse_suppress_clicks = bool(mouse.get("suppress_clicks", cfg.mouse_suppress_clicks))
    enabled = mouse.get("enabled", {})
    if isinstance(enabled, dict):
        cfg.mouse_enabled = {str(addr).lower(): bool(value) for addr, value in enabled.items()}
    cfg.config_path = file_path
    return cfg


def sideways_quarter(mode: str) -> int:
    return {"off": 0, "cw": 1, "ccw": -1}.get(mode, 0)


def reconnect_delay(attempt: int, initial: float, maximum: float) -> float:
    if attempt < 0:
        attempt = 0
    return min(maximum, initial * (2**attempt))


def _toml_bool(value: bool) -> str:
    return "true" if value else "false"


def _toml_str_list(values: tuple[str, ...] | list[str]) -> str:
    return "[" + ", ".join(f'"{item}"' for item in values) + "]"


def dump_config(cfg: AppConfig) -> str:
    """Serialize the whole config. The window rewrites the file from this."""

    fallbacks = ", ".join(str(item) for item in cfg.interval_fallbacks_ms)
    mode_lines = "\n".join(
        f'"{addr}" = "{mode}"' for addr, mode in sorted(cfg.modes.items())
    )
    known = "\n".join(f'  "{addr}",' for addr in cfg.known_addresses)
    remembered = "\n".join(
        f'"{addr}" = "{model}"' for addr, model in sorted(cfg.remembered.items())
    )
    mouse_on = "\n".join(
        f'"{addr}" = {_toml_bool(enabled)}' for addr, enabled in sorted(cfg.mouse_enabled.items())
    )
    hid_allow = ", ".join(f'"{vid:04x}:{pid:04x}"' for vid, pid in cfg.hid_allow)
    hid_cloak = "\n".join(
        f'"{key}" = {_toml_bool(value)}' for key, value in sorted(cfg.hid_cloak.items())
    )
    from joycon2link.output.players import normalize_layout

    player_layout = normalize_layout(cfg.player_layout)
    stick_lines = []
    for key, entry in sorted(cfg.stick_cals.items()):
        left = ", ".join(str(int(part)) for part in entry.get("left", ()))
        right = ", ".join(str(int(part)) for part in entry.get("right", ()))
        zone = float(entry.get("deadzone", cfg.hid_stick_deadzone))
        flags = ", ".join(
            f"invert_{side}_{axis} = {_toml_bool(bool(entry.get(f'invert_{side}_{axis}')))}"
            for side in ("left", "right")
            for axis in ("x", "y")
        )
        stick_lines.append(
            f'"{key}" = {{ deadzone = {zone}, left = [{left}], right = [{right}], {flags} }}'
        )
    stick_cal = "\n".join(stick_lines)
    profile_tables = "\n".join(
        "\n".join(
            [f"[profiles.{name}]"]
            + [
                f'{key} = "{value}"' if isinstance(value, str) else f"{key} = {_toml_bool(value)}"
                for key, value in sorted(table.items())
            ]
        )
        for name, table in sorted(cfg.profiles.items())
    )
    pairing_hosts = "\n".join(
        f'"{addr}" = "{host}"' for addr, host in sorted(cfg.paired_hosts.items())
    )
    pairing_consoles = "\n".join(
        f'"{addr}" = "{console}"' for addr, console in sorted(cfg.console_hosts.items())
    )
    dual_motion = cfg.dual_motion if cfg.dual_motion in {"left", "right"} else "right"
    return f"""# JoyCon2Link. The window writes this file. Restart is only required for the DSU port and the dongle.

# Empty means any SYNC-advertising Joy-Con. This is an allow-list, unlike [remembered].
known = [
{known}
]

[dongle]
select = "{cfg.dongle_select}"
force_rtk = {_toml_bool(cfg.force_rtk)}
allow_denied = {_toml_bool(cfg.allow_denied)}

[link]
interval_ms = {cfg.interval_ms}
interval_fallbacks_ms = [{fallbacks}]
latency = {cfg.latency}
supervision_timeout_ms = {cfg.supervision_timeout_ms}
stale_after_s = {cfg.stale_after_s}
idle_sleep_minutes = {cfg.idle_sleep_minutes}
idle_disconnect_minutes = {cfg.idle_disconnect_minutes}
dual_interval_ms = {cfg.dual_interval_ms}
dle_tx_octets = {cfg.dle_tx_octets}
dle_tx_time_us = {cfg.dle_tx_time_us}
mtu = {cfg.mtu}
require_sync = {_toml_bool(cfg.require_sync)}
feature_gap_s = {cfg.feature_gap_s}
connect_rumble = {_toml_bool(cfg.connect_rumble)}
stick_offset = "{cfg.stick_offset:#04x}"
imu_offset = "{cfg.imu_offset:#04x}"

[output]
virtual = "{cfg.virtual}"

[buttons]
min_hold_ms = {cfg.min_hold_ms}

[dsu]
enable = {_toml_bool(cfg.dsu_enable)}
host = "{cfg.dsu_host}"
port = {cfg.dsu_port}
right_slot = {cfg.right_slot}
left_slot = {cfg.left_slot}
pro_slot = {cfg.pro_slot}
sideways_single = "{cfg.sideways_single}"

[sideways]
# Extra quarter turn for a Joy-Con held sideways, on top of the console grip.
# auto keeps the console orientation; cw / ccw rotate the stick and buttons 90°.
l_turn = "{cfg.sideways_l}"
r_turn = "{cfg.sideways_r}"
# Which motion axis steers in a wheel game, per side. roll is the usual answer.
l_steer = "{cfg.steer_l}"
r_steer = "{cfg.steer_r}"
l_steer_invert = {_toml_bool(cfg.steer_invert_l)}
r_steer_invert = {_toml_bool(cfg.steer_invert_r)}

[motion]
accel_lsb_per_g = {cfg.accel_lsb_per_g}
gyro_dps_per_lsb = {cfg.gyro_dps_per_lsb}
gyro_gain = {cfg.gyro_gain}
# Hardware-checked: flat y=-1, tip-up z=+1, rail-down x=+1 (L) / -1 (R).
accel_map = {_toml_str_list(cfg.accel_map)}
gyro_map = {_toml_str_list(cfg.gyro_map)}
bias_window = {cfg.bias_window}
bias_threshold_dps = {cfg.bias_threshold_dps}
stick_deadzone = {cfg.stick_deadzone}

[reconnect]
enable = {_toml_bool(cfg.reconnect)}
initial_s = {cfg.reconnect_initial_s}
max_s = {cfg.reconnect_max_s}

[gui]
close_to_tray = {_toml_bool(cfg.close_to_tray)}
minimize_to_tray = {_toml_bool(cfg.minimize_to_tray)}
start_minimized = {_toml_bool(cfg.start_minimized)}
start_with_windows = {_toml_bool(cfg.start_with_windows)}
show_console = {_toml_bool(cfg.show_console)}

[recal]
hold_s = {cfg.recal_hold_s}
buttons = "{cfg.recal_buttons}"
passthrough = {_toml_bool(cfg.recal_passthrough)}

[hid]
enable = {_toml_bool(cfg.hid_enable)}
usb_grip = {_toml_bool(cfg.usb_grip)}
usb_unplug_search = {_toml_bool(cfg.usb_unplug_search)}
hidhide = {_toml_bool(cfg.hidhide)}
# Hide the raw Joy-Cons from Steam and other apps while JoyCon2Link runs.
hide_joycons = {_toml_bool(cfg.hide_joycons)}
# Extra physical pads only, as "vid:pid". 045e and ViGEm paths are never opened.
allow = [{hid_allow}]

[hid.cloak]
{hid_cloak}

[pairing]
# Run the 0x15 handshake so a Joy-Con 2 wakes for this PC instead of a console.
# Takeover is one slot: the console needs SYNC to get the pad back.
claim_host = {_toml_bool(cfg.claim_pairing)}

[pairing.host]
{pairing_hosts}

[pairing.console]
{pairing_consoles}

[players]
# dual = one combined pad on P1. l_p1 / r_p1 = each Joy-Con sideways on a fixed player.
layout = "{player_layout}"
dual_motion = "{dual_motion}"
# Empty is off. Example: ctrl+alt+j
hotkey = "{cfg.layout_hotkey}"
# Hold SL+SR on one Joy-Con this long to switch between dual and the saved profile.
mode_hold_s = {cfg.mode_hold_s}
mode_hold_buttons = "{cfg.mode_hold_buttons}"
direct_virtual = {_toml_bool(cfg.direct_virtual)}
# Virtual Xbox pad while Lichii Direct is on: auto (only while Steam runs), on, off.
virtual_with_direct = "{cfg.virtual_with_direct}"
# Lichii Direct on: Lichii in front gets Lichii Direct (Xbox pad Guide only, Home opens the Steam
# overlay), any other window gets the Xbox pad. Capture+Home = Switch HOME in Lichii.
focus_handoff = {_toml_bool(cfg.focus_handoff)}
direct_local_shortcuts = {_toml_bool(cfg.direct_local_shortcuts)}
profile = "{cfg.active_profile}"

[radio]
# bumble = dedicated dongle at 7.5 ms. winrt = Windows Bluetooth, higher latency. hid = pads only.
backend = "{cfg.backend}"
lichii_direct = {_toml_bool(cfg.lichii_direct)}

[setup]
complete = {_toml_bool(cfg.setup_complete)}

[mouse]
sensitivity = {cfg.mouse_sensitivity}
acceleration = {cfg.mouse_acceleration}
target = "{cfg.mouse_target}"
combo = "{cfg.mouse_combo}"
hold_s = {cfg.mouse_hold_s}
policy = "{cfg.mouse_policy}"
shortcut = {_toml_bool(cfg.mouse_shortcut)}
feedback = {_toml_bool(cfg.mouse_feedback)}
suppress_clicks = {_toml_bool(cfg.mouse_suppress_clicks)}

[shortcuts]
grip = {_toml_bool(cfg.grip_shortcut)}
layout = {_toml_bool(cfg.layout_shortcut)}
recal = {_toml_bool(cfg.recal_shortcut)}
direct_mouse = {_toml_bool(cfg.direct_actions.get("mouse", cfg.direct_local_shortcuts))}
direct_grip = {_toml_bool(cfg.direct_actions.get("grip", cfg.direct_local_shortcuts))}
direct_layout = {_toml_bool(cfg.direct_actions.get("layout", cfg.direct_local_shortcuts))}
direct_recal = {_toml_bool(cfg.direct_actions.get("recal", cfg.direct_local_shortcuts))}

[mouse.enabled]
{mouse_on}

{profile_tables}
[stick_cal]
{stick_cal}

[modes]
{mode_lines}

[remembered]
{remembered}
"""


def save_config(path: Path, cfg: AppConfig) -> None:
    path.write_text(dump_config(cfg), encoding="utf-8")
    cfg.config_path = path


def mode_for(cfg: AppConfig, address: str) -> str:
    """Dual unless this device was saved as sideways.

    Keys may be `aa:bb:cc:dd:ee:ff`, `…/p`, or `…/r`. All three name one device.
    """

    from joycon2link.ble.address import lookup_keys

    for key in lookup_keys(address):
        mode = cfg.modes.get(key)
        if mode in {"dual", "sideways", "single"}:
            return mode
    return "dual"
