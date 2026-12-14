"""Turn parsed reports into a merged pad and one DSU sample per Joy-Con."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from joycon2link.ble.address import canonical_key, guard_key
from joycon2link.config import AppConfig, mode_for, save_config, sideways_quarter
from joycon2link.diag.timing import TimingStats, TimingWindow
from joycon2link.output.lichii_direct import LichiiDirect

# Reports between cadence log lines. Cheap to count, rare enough to be quiet.
CADENCE_EVERY = 500

# How long a rumble level survives without another DSU rumble packet.
RUMBLE_HOLD_S = 0.25
from joycon2link.output.merge import HandPair, dsu_from_hand, merge_pairs
from joycon2link.output.pad import HoldExtender, PadState
from joycon2link.output.sideways import (
    extra_quarter,
    grip_quarter,
    remap_sideways_buttons,
    sideways_stick,
    steer_axis,
)
from joycon2link.input.mouse_mode import (
    DEFAULT_CLICK_MAP,
    ClickState,
    MouseSwitch,
    PointerAccumulator,
    combo_held,
    suppressed_names,
)
from joycon2link.input.mode_gesture import ModeGesture
from joycon2link.input.recal import RecalGesture
from joycon2link.protocol.mouse import MouseTracker
from joycon2link.protocol.gyro_cal import GyroCalibrator
from joycon2link.protocol.ids import Model
from joycon2link.protocol.leds import assign_players
from joycon2link.protocol.motion import MotionConfig, MotionSample, convert_scaled
from joycon2link.protocol.orient import FLAT, apply_rotation, rotation_from_to
from joycon2link.protocol.report import Button, parse_input_report
from joycon2link.protocol.sticks import StickCalibrator

log = logging.getLogger(__name__)
from joycon2link.dsu.codec import PadSample


def dsu_battery(battery_mv: int | None, charging_state: int | None) -> int:
    if charging_state == 0x20:
        return 0xEF  # charged
    if charging_state == 0x34:
        return 0xEE  # charging
    if not battery_mv:
        return 0x00
    if battery_mv >= 3600:
        return 0x05
    if battery_mv >= 3400:
        return 0x04
    if battery_mv >= 3200:
        return 0x03
    if battery_mv >= 3000:
        return 0x02
    return 0x01


def slot_for(model: Model, cfg: AppConfig) -> int:
    if model is Model.LEFT:
        return cfg.left_slot
    if model is Model.RIGHT:
        return cfg.right_slot
    return cfg.pro_slot


@dataclass
class LiveController:
    address: str
    model: Model
    connected: bool = False
    interval_ms: float | None = None
    latency: int | None = None
    supervision_ms: float | None = None
    dle_tx_octets: int | None = None
    mtu: int | None = None
    timing: TimingWindow = field(default_factory=TimingWindow)
    gyro: GyroCalibrator = field(default_factory=GyroCalibrator)
    left_stick: StickCalibrator = field(default_factory=StickCalibrator)
    right_stick: StickCalibrator = field(default_factory=StickCalibrator)
    last_buttons: int = 0
    last_left: tuple[float, float] = (0.0, 0.0)
    last_right: tuple[float, float] = (0.0, 0.0)
    last_motion: MotionSample | None = None
    battery_mv: int | None = None
    charging_state: int | None = None
    detail: str = ""
    source: str = "ble"
    kind: str = ""
    link_state: str = "down"
    hid_path: str = ""
    report_count: int = 0
    vendor: int = 0
    product: int = 0
    last_triggers: tuple[float, float] = (0.0, 0.0)
    last_touches: tuple = ()
    has_input: bool = False
    last_activity: float | None = None
    idle_sleeping: bool = False
    idle_mouse_position: tuple[int, int] | None = None
    product_name: str = ""
    dsu_slot: int | None = None
    motion_available: bool | None = None
    raw_sticks: tuple | None = None
    grip_report_state: bool | None = None
    # Motion before the wheel steering permutation, for the setup wizard.
    wheel_motion: MotionSample | None = None
    mouse_tracker: MouseTracker = field(default_factory=MouseTracker)
    grip_switch: ModeGesture = field(default_factory=ModeGesture)
    auto_requested: bool = False
    mouse_override: bool | None = None
    mouse_switch: MouseSwitch = field(default_factory=MouseSwitch)
    mouse_clicks: ClickState = field(default_factory=ClickState)
    mouse_pointer: PointerAccumulator = field(default_factory=PointerAccumulator)
    last_mouse: tuple | None = None
    optical_window: list = field(default_factory=list)
    optical_logged: int = 0
    output_buttons: int | None = None
    mouse_held: set[str] = field(default_factory=set)
    raw_gyro_dps: tuple[float, float, float] | None = None
    wire_accel: tuple[float, float, float] | None = None
    orient: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]] | None = None


@dataclass
class Snapshot:
    lines: tuple[str, ...]
    log: tuple[str, ...]
    pad: PadState
    controllers: tuple[dict, ...]
    dongle: str
    dsu: str
    notice: str = ""


def choose_transport(usb_present: bool, usb_streaming: bool, ble_connected: bool,
                     ble_seated: bool) -> str:
    """Pick the link for one hand from what is observable.

    usb_present: its USB HID interface is enumerated (hand is in a powered grip).
    usb_streaming: USB has delivered input. ble_seated: a wireless report carried
    the "seated in the grip" rail status.
    "usb" and "usb-pending" mean use USB and hold Bluetooth, "wireless-seated"
    is a hand in the grip that is not on USB (grip not cabled to the PC),
    "wireless" is a free hand, "none" is not connected.
    """
    if usb_streaming:
        return "usb"
    if usb_present:
        return "usb-pending"
    if ble_connected:
        return "wireless-seated" if ble_seated else "wireless"
    return "none"


class Hub:
    def __init__(self, cfg: AppConfig, *, direct: LichiiDirect | None = None) -> None:
        self.direct = direct
        self.cfg = cfg
        # Focus-aware hand-off (output.focus.FocusHandoff) or None. Set by the app.
        self.focus = None
        self._lock = threading.RLock()
        self.mode_gesture = ModeGesture(cfg.mode_hold_s, cfg.mode_hold_buttons)
        self.on_link_resume = None
        self.on_link_release = None
        # Radio hooks: stop reconnecting a hand the USB grip now owns, and start
        # a wireless search for a hand that left the grip. Set by the transport.
        self.on_usb_hold = None
        self.on_wireless_search = None
        # Steam-friendly hiding: the HidHideManager, and its hook for a hand
        # that (re-)enumerated on the grip.
        self.cloak = None
        self.on_grip_enumerated = None
        self.usb_cmd_status: dict[str, str] = {}
        self._usb_scanned = False
        self._started_at = time.monotonic()
        self._search_until: dict[Model, float] = {}
        self._unplug_due: dict[Model, float] = {}
        self._rumble: dict[str, tuple[int, float]] = {}
        self._rumble_logged: dict[int, int] = {}
        self._cadence: dict[str, deque[float]] = {}
        self._cadence_seen: dict[str, int] = {}
        self._zl_state: dict[str, tuple[bool, bool]] = {}
        self._cadence_last: dict[str, float] = {}
        self._paused_links: set[str] = set()
        self._usb_first_seen: dict[Model, float] = {}
        self._full_release: set[str] = set()
        self._idle_disconnected: dict[str, float] = {}
        self.controllers: dict[str, LiveController] = {}
        self.hold = HoldExtender(cfg.min_hold_ms / 1000.0)
        self.pad = PadState()
        self.samples: dict[int, PadSample] = {}
        self._device_pads: dict[str, PadState] = {}
        self.combined_active = False
        self._solo_hold: dict[str, HoldExtender] = {}
        self.generation = 0
        self.on_output = None
        self.log: deque[str] = deque(maxlen=14)
        self.dongle_text = "dongle not open"
        self.dsu_text = "DSU off"
        self.banner = ""
        self.pair_generation = 0
        self.gesture = RecalGesture()
        self.clock = time.monotonic
        self._outbox: dict[str, deque[tuple[str, object]]] = {}
        self.on_feedback_wake = None
        self.feedback_log: deque[tuple[str, object]] = deque(maxlen=40)
        self.mouse_sink = None
        self._captures: dict[str, tuple[object, float]] = {}
        self._pad_signature: tuple | None = None
        self._pad_reset = False
        self.layout_message = ""
        self.dsu_endpoint = ""
        self._pad_reasons: dict[str, str] = {}
        self._motion = MotionConfig(
            accel_lsb_per_g=cfg.accel_lsb_per_g,
            gyro_dps_per_lsb=cfg.gyro_dps_per_lsb,
            gyro_gain=cfg.gyro_gain,
            accel_map=cfg.accel_map,
            gyro_map=cfg.gyro_map,
        )

    def note(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self._lock:
            self.log.append(f"{stamp}  {text}")

    def set_dongle(self, text: str) -> None:
        with self._lock:
            self.dongle_text = text

    def set_dsu(self, text: str) -> None:
        with self._lock:
            self.dsu_text = text

    def set_banner(self, text: str) -> None:
        with self._lock:
            self.banner = text

    def request_pair(self) -> None:
        """Ask the operator to hold SYNC. The radio is already scanning."""

        with self._lock:
            self.pair_generation += 1
            self._idle_disconnected.clear()
        self.note("Pairing: hold SYNC on the Joy-Con until its LED starts searching.")
        self.set_banner("Hold SYNC on the Joy-Con until its LED starts searching.")

    def request_recal(self) -> None:
        """Start the countdown from the window or the tray, without the hold."""

        event = self._gesture_ready().force_countdown(self.clock())
        self._apply_recal_event(event)
        self._publish(self.clock())
        self.note("Recalibrate countdown started. Set the controllers down flat.")

    def poll_recal(self, now: float | None = None) -> None:
        """Advance the countdown between reports. The window calls this."""

        moment = self.clock() if now is None else now
        event = self._gesture_from_controllers(moment)
        self._apply_recal_event(event)
        if event.announce or event.rumble or event.blink is not None or event.restore_leds:
            self._publish(moment)

    def local_shortcuts_enabled(self, action: str = "layout") -> bool:
        if self.direct is not None:
            return self.cfg.direct_actions.get(action, self.cfg.direct_local_shortcuts)
        return getattr(self.cfg, action + "_shortcut")

    def _mouse_active(self, live: LiveController) -> bool:
        if self.cfg.mouse_policy == "off":
            return False
        if live.auto_requested and self.cfg.mouse_policy == "automatic" and self.cfg.mouse_target == "game":
            return live.mouse_override is not False
        return bool(self.cfg.mouse_enabled.get(live.address.lower(), False))

    def _applied_mode(self, live: LiveController) -> str:
        """Sideways is a Joy-Con grip. Other pads ignore saved [modes] entries."""

        if live.model not in (Model.LEFT, Model.RIGHT):
            return "dual"
        from joycon2link.output.players import split_layout

        chosen = mode_for(self.cfg, live.address)
        if chosen == "single":
            return "single"
        if split_layout(self.cfg.player_layout):
            return "sideways"
        return chosen

    def set_mode(self, address: str, mode: str) -> None:
        with self._lock:
            live = self.controllers.get(address)
            if live is not None and live.model not in (Model.LEFT, Model.RIGHT):
                self.note(f"{live.model.label} has no sideways mode")
                return
        mode = mode if mode in {"dual", "sideways", "single"} else "dual"
        from joycon2link.output.players import split_layout

        if mode == "dual" and split_layout(self.cfg.player_layout):
            self.cfg.player_layout = "dual"
        self.cfg.modes[canonical_key(address)] = mode
        path = self.cfg.config_path
        if path is not None:
            save_config(path, self.cfg)
        self.note(f"{address} mode set to {mode}")
        self._publish(time.monotonic())
        self.refresh_leds()

    def profile_snapshot(self) -> dict:
        """The current grip settings, in the shape a saved profile uses."""

        from joycon2link.output.players import split_layout

        sides = {}
        with self._lock:
            for live in self.controllers.values():
                if live.model in (Model.LEFT, Model.RIGHT):
                    key = "left" if live.model is Model.LEFT else "right"
                    sides[key] = self._applied_mode(live)
        fallback = "sideways" if split_layout(self.cfg.player_layout) else "dual"
        return {
            "layout": self.cfg.player_layout,
            "left": sides.get("left", fallback),
            "right": sides.get("right", fallback),
            "turn_l": self.cfg.sideways_l,
            "turn_r": self.cfg.sideways_r,
            "steer_l": self.cfg.steer_l,
            "steer_r": self.cfg.steer_r,
            "invert_l": bool(self.cfg.steer_invert_l),
            "invert_r": bool(self.cfg.steer_invert_r),
        }

    def save_profile(self, name: str = "kart") -> str:
        name = (name or "kart").strip().lower()
        self.cfg.profiles[name] = self.profile_snapshot()
        self.cfg.active_profile = name
        self.note(f"saved the current grip as the {name} profile")
        if self.cfg.config_path is not None:
            save_config(self.cfg.config_path, self.cfg)
        return name

    def apply_profile(self, name: str) -> str:
        name = (name or "").strip().lower()
        if name == "dual":
            self.cfg.active_profile = ""
            self.cfg.sideways_l = "auto"
            self.cfg.sideways_r = "auto"
            self._set_joycon_modes("dual", "dual")
            self.set_player_layout("dual")
            self.note("grip: one combined pad (dual)")
            self.save_config_now()
            return "Dual"
        table = self.cfg.profiles.get(name)
        if not table:
            self.note(f"no saved {name} profile yet")
            return ""
        self.cfg.active_profile = name
        for side in ("l", "r"):
            value = str(table.get(f"turn_{side}", "auto")).lower()
            setattr(self.cfg, f"sideways_{side}", value if value in {"auto", "off", "cw", "ccw"} else "auto")
            steer = str(table.get(f"steer_{side}", "roll")).lower()
            setattr(self.cfg, f"steer_{side}", steer if steer in {"pitch", "yaw", "roll"} else "roll")
            setattr(self.cfg, f"steer_invert_{side}", bool(table.get(f"invert_{side}", False)))
        layout = str(table.get("layout", "dual"))
        self.set_player_layout(layout)
        self._set_joycon_modes(
            str(table.get("left", "")), str(table.get("right", ""))
        )
        self.note(f"grip: {name} profile ({layout})")
        self.save_config_now()
        return name.title()

    def _set_joycon_modes(self, left: str, right: str) -> None:
        """A profile owns the grip as well as the turns, e.g. upright for sports."""

        wanted = {"left": left.strip().lower(), "right": right.strip().lower()}
        with self._lock:
            for live in self.controllers.values():
                if live.model not in (Model.LEFT, Model.RIGHT):
                    continue
                key = "left" if live.model is Model.LEFT else "right"
                mode = wanted[key]
                if mode in {"dual", "sideways", "single"}:
                    self.cfg.modes[canonical_key(live.address)] = mode

    def toggle_game_mode(self) -> str:
        """Dual pad <-> the saved game profile, for the hold gesture and the tray."""

        if self.cfg.active_profile:
            return self.apply_profile("dual")
        if "kart" in self.cfg.profiles:
            return self.apply_profile("kart")
        self.note("hold: no game profile saved yet (Settings -> Save current grip)")
        return ""

    def set_player_layout(self, layout: str) -> str:
        """Apply a pair preset, persist it, and recreate pads in player order."""

        from joycon2link.output.players import layout_label, normalize_layout, split_layout

        chosen = normalize_layout(layout)
        mode = "sideways" if split_layout(chosen) else "dual"
        with self._lock:
            already = self.cfg.player_layout == chosen and all(
                mode_for(self.cfg, live.address) == mode
                for live in self.controllers.values()
                if live.model in (Model.LEFT, Model.RIGHT)
            )
            self.cfg.player_layout = chosen
            for live in self.controllers.values():
                if live.model not in (Model.LEFT, Model.RIGHT):
                    continue
                # An upright Joy-Con is a per-device choice, not a pair preset,
                # so picking a layout leaves it alone.
                if mode_for(self.cfg, live.address) == "single":
                    continue
                self.cfg.modes[canonical_key(live.address)] = mode
        if already:
            return layout_label(chosen)
        path = self.cfg.config_path
        if path is not None:
            save_config(path, self.cfg)
        label = layout_label(chosen)
        self.layout_message = label
        self.note(f"Player layout {label}")
        self._publish(time.monotonic())
        self.refresh_leds()
        return label

    def cycle_player_layout(self) -> str:
        from joycon2link.output.players import next_layout

        return self.set_player_layout(next_layout(self.cfg.player_layout))

    def take_layout_message(self) -> str:
        text = self.layout_message
        self.layout_message = ""
        return text

    def take_pad_reset(self) -> bool:
        with self._lock:
            due = self._pad_reset
            self._pad_reset = False
            return due

    def apply_runtime(self, cfg: AppConfig, *, dsu_endpoint_changed: bool = False) -> None:
        """Live settings. The DSU socket keeps the port it was bound with."""

        self.cfg = cfg
        self._motion = MotionConfig(
            accel_lsb_per_g=cfg.accel_lsb_per_g,
            gyro_dps_per_lsb=cfg.gyro_dps_per_lsb,
            gyro_gain=cfg.gyro_gain,
            accel_map=cfg.accel_map,
            gyro_map=cfg.gyro_map,
        )
        self.hold.min_hold_s = cfg.min_hold_ms / 1000.0
        with self._lock:
            for live in self.controllers.values():
                live.left_stick.deadzone = cfg.stick_deadzone
                live.right_stick.deadzone = cfg.stick_deadzone
                live.gyro.threshold_dps = cfg.bias_threshold_dps
                live.gyro.window = cfg.bias_window
                live.gyro._samples = deque(maxlen=cfg.bias_window)
        self.mode_gesture.hold_s = cfg.mode_hold_s
        self.mode_gesture.buttons = cfg.mode_hold_buttons
        if dsu_endpoint_changed:
            self.note("DSU port saved. Restart JoyCon2Link to bind the new port.")
            self.set_banner("DSU port saved. Restart JoyCon2Link to bind the new port.")
        else:
            self.note("settings applied")

    def attach(
        self,
        address: str,
        model: Model,
        *,
        interval_ms: float | None,
        latency: int | None,
        supervision_ms: float | None,
        dle_tx_octets: int | None,
        mtu: int | None,
        source: str = "ble",
    ) -> None:
        with self._lock:
            live = self.controllers.get(address)
            if live is None or live.model is not model:
                live = LiveController(
                    address=address,
                    model=model,
                    gyro=GyroCalibrator(
                        window=self.cfg.bias_window,
                        threshold_dps=self.cfg.bias_threshold_dps,
                    ),
                    left_stick=StickCalibrator(deadzone=self.cfg.stick_deadzone),
                    right_stick=StickCalibrator(deadzone=self.cfg.stick_deadzone),
                )
                self.controllers[address] = live
            self._idle_disconnected.pop(guard_key(address), None)
            live.idle_sleeping = False
            live.last_activity = None
            live.connected = True
            live.source = source
            live.interval_ms = interval_ms
            live.latency = latency
            live.supervision_ms = supervision_ms
            live.dle_tx_octets = dle_tx_octets
            live.mtu = mtu
            live.detail = "connected"
            if source == "usb":
                for other in list(self.controllers.values()):
                    if (other.connected and other.model is model and other.source in {"ble", "winrt"}
                            and other.grip_report_state is True):
                        self.release_link(other.address)
                        self.detach(other.address, "Switched to USB")
        self.note(f"{model.label} {address} link {interval_ms} ms")
        self.refresh_leds()

    USB_GRACE_S = 8.0
    USB_SCAN_WAIT_S = 3.0
    # A grip that drops and re-enumerates a hand within this window is a
    # glitch, not an unplug: no wireless search, no Bluetooth race.
    UNPLUG_SETTLE_S = 1.5
    SEARCH_WINDOW_S = 20.0

    def usb_scan_finished(self) -> None:
        """Grip watcher: the first USB enumeration pass is done."""
        with self._lock:
            if not self._usb_scanned:
                self._usb_scanned = True
                log.info("USB grip scan done; hand locations: %s", self.locations_text())

    def usb_scan_pending(self) -> bool:
        """True during startup until the first USB pass has run (bounded).

        The radio waits on this before its first direct connect, so a hand that
        is already seated in the grip is not dialled over Bluetooth.
        """
        with self._lock:
            if self._usb_scanned or not self.cfg.usb_grip:
                return False
            return self.clock() - self._started_at < self.USB_SCAN_WAIT_S

    def usb_seen(self, model: Model, present: bool) -> None:
        """Grip watcher: a USB HID interface for this hand is (not) enumerated.

        Enumeration comes before the first input report. During that gap the
        controller is on USB power and has dropped BLE, so a BLE reconnect or
        pairing claim only fights the grip for the radio.
        """
        with self._lock:
            was = model in self._usb_first_seen
            if present:
                self._usb_first_seen.setdefault(model, self.clock())
            else:
                self._usb_first_seen.pop(model, None)
            hold = self.on_usb_hold
            ble = [live.address for live in self.controllers.values()
                   if live.model is model and live.connected and live.source in {"ble", "winrt"}]
        if present and not was:
            hook = self.on_grip_enumerated
            if hook:
                hook(model)
            with self._lock:
                settling = self._unplug_due.pop(model, None) is not None
            if settling:
                log.info("%s: back in the USB grip within %.1f s; staying on USB", model.label,
                         self.UNPLUG_SETTLE_S)
            log.info("%s: in the USB grip (enumerated); choosing USB, holding Bluetooth", model.label)
            for address in ble:
                self.release_link(address)
            if hold:
                hold(model)
        elif was and not present:
            with self._lock:
                self._unplug_due[model] = self.clock() + self.UNPLUG_SETTLE_S
            log.info("%s: USB interface gone; confirming the unplug for %.1f s", model.label,
                     self.UNPLUG_SETTLE_S)

    def poll_unplugged(self) -> list[Model]:
        """Grip watcher, every pass: confirm unplugs whose settle window ran out."""
        with self._lock:
            now = self.clock()
            due = [m for m, at in self._unplug_due.items() if now >= at]
            for model in due:
                self._unplug_due.pop(model, None)
        if len(due) == 2:
            log.info("both hands left USB together (grip power or hub reset, or the cable); "
                     "each hand returns over Bluetooth on its own")
        for model in due:
            self.usb_unplugged(model)
        return due

    def usb_settling(self, model: Model) -> bool:
        with self._lock:
            return model in self._unplug_due

    def usb_unplugged(self, model: Model) -> None:
        """A hand left the grip. Start a wireless search unless the user turned it off."""
        if not self.cfg.usb_unplug_search:
            log.info("%s: left the USB grip; wireless search is off, waiting for a wake or SYNC advertisement",
                     model.label)
            return
        with self._lock:
            self._search_until[model] = self.clock() + self.SEARCH_WINDOW_S
            addresses = [live.address for live in self.controllers.values() if live.model is model]
            addresses += [a for a, kind in self.cfg.remembered.items() if kind == model.value]
            for address in addresses:
                self._idle_disconnected.pop(guard_key(address), None)
            search = self.on_wireless_search
        log.info("%s: left the USB grip; searching wirelessly (scan, direct connect, wake)", model.label)
        self.note(f"{model.label}: USB unplugged, searching wirelessly")
        if search:
            search(model)

    def wireless_search_active(self, model: Model) -> bool:
        with self._lock:
            return self.clock() < self._search_until.get(model, 0.0)

    def hand_location(self, model: Model) -> str:
        """Where this hand is now: usb, usb-pending, wireless-seated, wireless or none."""
        with self._lock:
            usb_streaming = self.usb_active(model)
            usb_present = model in self._usb_first_seen
            ble = [live for live in self.controllers.values()
                   if live.model is model and live.connected and live.source in {"ble", "winrt"}]
            seated = any(live.grip_report_state is True for live in ble)
        return choose_transport(usb_present, usb_streaming, bool(ble), seated)

    def locations_text(self) -> str:
        return ", ".join(f"{m.label}: {self.hand_location(m)}" for m in (Model.LEFT, Model.RIGHT))

    def usb_pending(self, model: Model) -> bool:
        """True while a USB interface is enumerated but has not reported yet.

        Bounded by USB_GRACE_S so a grip that enumerates and never streams
        cannot lock out wireless.
        """
        with self._lock:
            since = self._usb_first_seen.get(model)
            if since is None:
                return False
            live = self.controllers.get("USB-" + model.value)
            if live and live.connected and live.source == "usb":
                return False
            return self.clock() - since < self.USB_GRACE_S

    def usb_blocks_ble(self, model: Model) -> bool:
        return self.usb_active(model) or self.usb_pending(model) or self.usb_settling(model)

    def usb_active(self, model: Model) -> bool:
        with self._lock:
            live = self.controllers.get("USB-" + model.value)
            return bool(live and live.connected and live.source == "usb")

    def addresses_for_slot(self, slot: int) -> list[str]:
        with self._lock:
            return [
                live.address
                for live in self.controllers.values()
                if live.connected and live.dsu_slot == slot
            ]

    def apply_rumble(self, slot: int, motor: int, intensity: int) -> None:
        """A game asked for rumble on this slot; send it to whichever hands own it."""

        level = max(0, min(255, int(intensity)))
        deadline = self.clock() + RUMBLE_HOLD_S
        addresses = self.addresses_for_slot(slot)
        if self.combined_active:
            # One player, two hands: the shared pad's rumble drives both.
            with self._lock:
                addresses += [
                    live.address
                    for live in self.controllers.values()
                    if live.connected
                    and live.model in (Model.LEFT, Model.RIGHT)
                    and self._applied_mode(live) == "dual"
                ]
        if self._rumble_logged.get(slot) != level:
            self._rumble_logged[slot] = level
            log.info(
                "rumble slot %d level %d -> %s",
                slot, level, ", ".join(addresses) or "no hand on that slot",
            )
        for address in dict.fromkeys(addresses):
            with self._lock:
                self._rumble[address] = (level, deadline)
            if level:
                self._feedback_one(address, "rumble", level)

    def apply_pad_rumble(self, key: str, level: int) -> None:
        """Vibration a game sent to a virtual pad, keyed the way pads are keyed."""

        level = max(0, min(255, int(level)))
        with self._lock:
            if key == "combined":
                addresses = [
                    live.address
                    for live in self.controllers.values()
                    if live.connected
                    and live.model in (Model.LEFT, Model.RIGHT)
                    and self._applied_mode(live) == "dual"
                ]
            else:
                addresses = [
                    live.address
                    for live in self.controllers.values()
                    if live.connected and canonical_key(live.address) == key
                ]
        deadline = self.clock() + RUMBLE_HOLD_S
        if level and addresses and self._rumble_logged.get(-1) != level:
            self._rumble_logged[-1] = level
            log.info("pad rumble level %d -> %s", level, ", ".join(addresses) or "no hand")
        for address in dict.fromkeys(addresses):
            with self._lock:
                previous = self._rumble.get(address)
                self._rumble[address] = (level, deadline)
            if level and (previous is None or abs(previous[0] - level) >= 8):
                self._feedback_one(address, "rumble", level)
            elif not level and previous and previous[0]:
                self._feedback_one(address, "rumble", 0)

    def _decay_rumble(self) -> None:
        """DSU only sends rumble while it wants it, so silence must stop the motor."""

        now = self.clock()
        for address, (level, deadline) in list(self._rumble.items()):
            if now < deadline:
                continue
            with self._lock:
                self._rumble.pop(address, None)
            if level:
                self._feedback_one(address, "rumble", 0)

    def cadence(self, address: str) -> tuple[float, float, int] | None:
        """Median gap between reports and the rate it implies, once there are enough."""

        with self._lock:
            deltas = self._cadence.get(address)
            if not deltas or len(deltas) < 32:
                return None
            ordered = sorted(deltas)
            median = ordered[len(ordered) // 2]
            if median <= 0:
                return None
            return (median * 1000.0, 1.0 / median, self._cadence_seen.get(address, 0))

    def _note_cadence(self, address: str, host_time: float) -> None:
        """One cheap line per report; the arithmetic runs once per CADENCE_EVERY."""

        with self._lock:
            last = self._cadence_last.get(address)
            self._cadence_last[address] = host_time
            if last is not None and host_time > last:
                deltas = self._cadence.setdefault(address, deque(maxlen=512))
                deltas.append(host_time - last)
            seen = self._cadence_seen.get(address, 0) + 1
            self._cadence_seen[address] = seen
            if seen % CADENCE_EVERY:
                return
            stats = None
            if deltas:
                ordered = sorted(deltas)
                median = ordered[len(ordered) // 2]
                if median > 0:
                    stats = (median * 1000.0, 1.0 / median, seen)
        if stats is not None:
            gap_ms, rate, count = stats
            log.info(
                "%s cadence %.1f ms / %.0f Hz over %d reports", address, gap_ms, rate, count
            )

    def poll_idle(self) -> None:
        now = self.clock()
        with self._lock:
            for live in list(self.controllers.values()):
                if (live.source not in {"ble", "winrt"} or live.last_activity is None
                        or not (live.connected or live.idle_sleeping)
                        or self.link_paused(live.address)):
                    continue
                elapsed = now - live.last_activity
                disconnect = self.cfg.idle_disconnect_minutes
                sleep = self.cfg.idle_sleep_minutes
                if disconnect and elapsed >= disconnect * 60:
                    if live.connected:
                        self._idle_disconnected[guard_key(live.address)] = now
                    self.release_link(live.address)
                elif sleep and elapsed >= sleep * 60 and not live.idle_sleeping:
                    live.idle_sleeping = True
                    self._idle_disconnected[guard_key(live.address)] = now
                    self._paused_links.add(live.address)
                    self.note(f"{live.address}: sleep, releasing Bluetooth until wake")
                    log.info("%s: idle sleep, dropping Bluetooth", live.address)
                    if self.on_link_release:
                        self.on_link_release(live.address)

    def idle_reconnect_allowed(self, address: str, *, sync: bool = False,
                               advertisement: bool = False) -> bool:
        """Ignore the disconnect advertising burst. A new burst can be a button wake."""
        key = guard_key(address)
        with self._lock:
            last = self._idle_disconnected.get(key)
            if last is None:
                return True
            if not sync:
                if not advertisement:
                    return False
                now = self.clock()
                self._idle_disconnected[key] = now
                if now - last < 3.0:
                    return False
            del self._idle_disconnected[key]
            log.info("Idle reconnect %s: %s", address, "SYNC" if sync else "new advertisement")
            return True

    def link_paused(self, address: str) -> bool:
        """Reconnect is always allowed; this only reports a release in flight."""

        with self._lock:
            return address in self._paused_links

    def release_link(self, address: str) -> None:
        """Card Disconnect and idle disconnect reset one session, never the bond."""
        with self._lock:
            if address in self._full_release:
                return
            self._full_release.add(address)
            self._paused_links.add(address)
            callback = self.on_link_release
        self.note(f"{address}: resetting session, button wake and SYNC remain available")
        if callback:
            callback(address)

    def take_link_release(self, address: str) -> bool:
        """Complete teardown after the transport has stopped this hand's callbacks."""
        with self._lock:
            if address not in self._paused_links:
                return False
            self._paused_links.remove(address)
            live = self.controllers.get(address)
            if live and live.idle_sleeping and address not in self._full_release:
                self._idle_disconnected[guard_key(address)] = self.clock()
            if address in self._full_release:
                self._full_release.remove(address)
                for cache in (self._rumble, self._outbox, self._cadence, self._cadence_seen,
                              self._cadence_last, self._zl_state, self._solo_hold):
                    cache.pop(address, None)
                live = self.controllers.get(address)
                if live is not None and not live.connected:
                    # Fresh calibration, timing and mouse state on the next attach.
                    self.controllers.pop(address)
                log.info("%s: controller session cleared, scanning for wake or SYNC", address)
            return True

    def release_mouse_buttons(self, address: str | None = None) -> None:
        with self._lock:
            for live in self.controllers.values():
                if address is not None and live.address != address:
                    continue
                live.mouse_held.clear()
                released, _ = live.mouse_clicks.edges(set(), {})
                if self.mouse_sink is not None:
                    for name, down in released.items():
                        self.mouse_sink.button(name, down)

    def detach(self, address: str, reason: str) -> None:
        self.release_mouse_buttons(address)
        with self._lock:
            live = self.controllers.get(address)
            if live is None:
                return
            if self.direct is not None and live.connected and live.model in (Model.LEFT, Model.RIGHT):
                self.direct.send(int(live.model is Model.RIGHT), connected=False)
            live.auto_requested = False
            live.mouse_override = None
            live.grip_switch.reset()
            live.mouse_switch = MouseSwitch()
            live.connected = False
            live.has_input = False
            self._outbox.pop(address, None)
            self._rumble.pop(address, None)
            if not live.idle_sleeping:
                live.last_activity = None
            live.idle_mouse_position = None
            live.mouse_tracker = MouseTracker()
            live.last_mouse = None
            live.optical_window.clear()
            live.dsu_slot = None
            live.last_buttons = 0
            live.grip_report_state = None
            live.output_buttons = None
            live.last_left = live.last_right = (0.0, 0.0)
            live.last_motion = live.wheel_motion = None
            live.raw_gyro_dps = live.wire_accel = None
            live.mouse_held.clear()
            live.detail = reason
            if live.source == "usb":
                self.controllers.pop(address, None)
                for cache in (self._cadence, self._cadence_seen, self._cadence_last, self._solo_hold):
                    cache.pop(address, None)
        self.note(f"{address} disconnected ({reason})")
        self._publish(time.monotonic())

    def on_report(self, address: str, data: bytes, host_time: float | None = None) -> None:
        host_time = time.perf_counter() if host_time is None else host_time
        self._note_cadence(address, host_time)
        report = parse_input_report(
            data,
            stick_offset=self.cfg.stick_offset,
            imu_offset=self.cfg.imu_offset,
        )
        with self._lock:
            live = self.controllers.get(address)
            if live is None or not live.connected or address in self._paused_links:
                return
            if live.model in (Model.LEFT, Model.RIGHT) and len(data) == 63:
                # In both wireless captures these two status bits cleared
                # when the controller was seated in the charging grip.
                seated = (data[7] & 0xC0) == 0
                if live.source in {"ble", "winrt"} and (self.usb_active(live.model)
                                                        or (seated and self.usb_pending(live.model))):
                    log.info("%s: BLE report while the USB grip owns this hand; switching to USB",
                             live.model.label)
                    self.release_link(address)
                    self.detach(address, "Switched to USB")
                    return
                if seated != live.grip_report_state:
                    live.grip_report_state = seated
                    if seated:
                        log.info("%s rail status changed; enabling grip buttons", live.model.label)
                        self._feedback_one(address, "grip_enable", None)
            live.timing.push(host_time, report.counter)
            live.last_buttons = int(report.buttons)
            live.grip_switch.hold_s = self.mode_gesture.hold_s
            live.grip_switch.buttons = self.cfg.mode_hold_buttons
            collision = (self.direct is not None and self.local_shortcuts_enabled("mouse") and self.cfg.mouse_policy != "off"
                         and self.cfg.mouse_combo.lower() == self.cfg.mode_hold_buttons.lower())
            switch = live.model in (Model.LEFT, Model.RIGHT) and live.grip_switch.feed(
                int(report.buttons) if self.local_shortcuts_enabled("grip") and not collision else 0, host_time
            )
            live.battery_mv = report.battery_mv
            live.charging_state = report.charging_state
            live.raw_sticks = (report.left_stick, report.right_stick)
            saved = _saved_stick_cal(self.cfg, address)
            if saved is not None and report.left_stick is not None and live.model is not Model.RIGHT:
                live.last_left = _normalize_saved(report.left_stick, saved, "left")
            elif report.left_stick is not None and live.model is not Model.RIGHT:
                live.last_left = live.left_stick.apply(*report.left_stick)
            if saved is not None and report.right_stick is not None and live.model is not Model.LEFT:
                live.last_right = _normalize_saved(report.right_stick, saved, "right")
            elif report.right_stick is not None and live.model is not Model.LEFT:
                live.last_right = live.right_stick.apply(*report.right_stick)
            if report.left_stick is not None and live.model is not Model.RIGHT:
                live.last_left = _with_invert(self.cfg, address, "left", live.last_left)
            if report.right_stick is not None and live.model is not Model.LEFT:
                live.last_right = _with_invert(self.cfg, address, "right", live.last_right)
            mouse_moving = False
            if report.mouse is not None:
                position = (report.mouse.x, report.mouse.y)
                previous = live.idle_mouse_position
                live.idle_mouse_position = position
                if previous is not None and not report.mouse.lifted:
                    mouse_moving = any(
                        abs((value - old + 32768) % 65536 - 32768) > 1
                        for value, old in zip(position, previous)
                    )
            moving = (
                bool(live.last_buttons)
                or max(map(abs, (*live.last_left, *live.last_right))) > 0.12
                or (report.gyro is not None and
                    max(map(abs, report.gyro)) * self._motion.gyro_dps_per_lsb > 8.0)
                or mouse_moving
            )
            if moving or live.last_activity is None:
                live.last_activity = self.clock()
            live.has_input = True
            if self.direct is not None and live.model in (Model.LEFT, Model.RIGHT):
                right = live.model is Model.RIGHT
                focus = self.focus
                buttons = live.last_buttons
                if focus is not None:
                    focus.observe(int(right), buttons)
                    buttons = focus.direct_buttons(buttons)
                if buttons is None:
                    # Another window (or the Steam overlay) has the Joy-Cons: keep Lichii
                    # Direct connected but neutral.
                    self.direct.send(int(right))
                else:
                    self.direct.send(
                        int(right), buttons, live.last_right if right else live.last_left,
                        report.accel, report.gyro,
                    )
            if report.accel is not None and report.gyro is not None:
                accel_g = tuple(v / self._motion.accel_lsb_per_g for v in report.accel)
                gyro_dps = tuple(
                    v * self._motion.gyro_dps_per_lsb * self._motion.gyro_gain
                    for v in report.gyro
                )
                live.raw_gyro_dps = gyro_dps
                corrected = live.gyro.correct(gyro_dps)
                wire = convert_scaled(
                    accel_g, corrected, self._motion, sideways_quarter=self._quarter_for_locked(live)
                )
                live.wire_accel = wire.accel_g
                if live.orient is not None:
                    rotated_accel = apply_rotation(live.orient, wire.accel_g)
                    rotated_gyro = apply_rotation(
                        live.orient, (wire.pitch_dps, wire.yaw_dps, wire.roll_dps)
                    )
                    wire = MotionSample(
                        accel_g=rotated_accel,
                        pitch_dps=rotated_gyro[0],
                        yaw_dps=rotated_gyro[1],
                        roll_dps=rotated_gyro[2],
                    )
                live.wheel_motion = wire
                wire = self._steer_locked(live, wire)
                live.last_motion = wire
        self._decay_rumble()
        moment = self.clock()
        self._apply_recal_event(self._gesture_from_controllers(moment))
        self._drive_mouse(address, report.mouse, moment)
        with self._lock:
            self._trace_zl(address, live.last_buttons, self._output_bits(live))
        self._publish(moment)
        if switch:
            self.toggle_game_mode()

    def set_mouse_enabled(self, address: str, enabled: bool) -> None:
        released = {}
        with self._lock:
            live = self.controllers.get(address)
            if self.cfg.mouse_policy == "off":
                return
            changed = (self._mouse_active(live) if live else False) != enabled
            temporary = live is not None and live.auto_requested and self.cfg.mouse_policy == "automatic"
            if temporary:
                live.mouse_override = enabled
            else:
                self.cfg.mouse_enabled[address.lower()] = enabled
            if live is not None:
                live.mouse_switch.active = enabled
                if not enabled:
                    live.mouse_held.clear()
                    released, _ = live.mouse_clicks.edges(set(), {})
                self.banner = f"Mouse mode {'on' if enabled else 'off'} for {live.model.label}."
        if self.mouse_sink is not None:
            for name, down in released.items():
                self.mouse_sink.button(name, down)
        if changed and self.cfg.mouse_feedback and live is not None and live.connected:
            self._feedback_one(address, "rumble", "mouse_toggle")
        path = self.cfg.config_path
        if path is not None and not temporary:
            save_config(path, self.cfg)
        self.note(f"{address} mouse mode {'on' if enabled else 'off'}")

    def _trace_zl(self, address: str, raw: int, out: int | None) -> None:
        """ZL/ZR hold cleanly or not is the difference between a trigger and a tic."""

        zl_raw = bool(raw & int(Button.ZL))
        zl_out = bool((out if out is not None else raw) & int(Button.ZL))
        previous = self._zl_state.get(address)
        if previous != (zl_raw, zl_out):
            self._zl_state[address] = (zl_raw, zl_out)
            log.info(
                "trigger %s: ZL raw=%s output=%s", address, int(zl_raw), int(zl_out)
            )

    def _drive_mouse(self, address: str, sample, now: float) -> None:
        sink = self.mouse_sink
        with self._lock:
            live = self.controllers.get(address)
            if live is None:
                return
            names = set(_button_names(live.last_buttons))
            live.mouse_switch.hold_s = self.cfg.mouse_hold_s
            request = getattr(self.direct, "requested", None)
            auto = (self.cfg.mouse_policy == "automatic" and self.cfg.mouse_target == "game"
                    and live.model in (Model.LEFT, Model.RIGHT) and request is not None
                    and request(int(live.model is Model.RIGHT)) is True)
            if auto != live.auto_requested:
                previous = self._mouse_active(live)
                live.auto_requested = auto
                live.mouse_override = None
                log.info("%s Direct game mouse requested=%s", live.model.label, auto)
                if previous != self._mouse_active(live) and self.cfg.mouse_feedback:
                    self._feedback_one(address, "rumble", "mouse_toggle")
            live.mouse_switch.active = self._mouse_active(live)
            toggle = live.mouse_switch.update(
                now, self.local_shortcuts_enabled("mouse") and self.cfg.mouse_policy != "off"
                and not (self.direct is None and self.local_shortcuts_enabled("grip")
                         and self.cfg.mouse_combo == self.cfg.mode_hold_buttons)
                and combo_held(names, self.cfg.mouse_combo)
            )
            enabled = live.mouse_switch.active
        if toggle:
            self.set_mouse_enabled(address, enabled)
        with self._lock:
            enabled = self._mouse_active(live)
            delta = live.mouse_tracker.push(sample)
            live.last_mouse = None if delta is None else (delta.dx, delta.dy, delta.lifted, delta.lod)
            # Bounded diagnostics for this preview. No buttons or screen coordinates.
            if (self.direct is not None and self.cfg.mouse_target == "game" and enabled
                    and delta is not None and live.optical_logged < 3000):
                batch = live.optical_window
                batch.append(delta)
                if len(batch) >= 14:
                    log.info("Optical %s n=%d surface=%d x=%d y=%d travel=%d/%d lod=%04x..%04x quality=%04x..%04x",
                             live.model.label, len(batch), sum(not d.lifted for d in batch),
                             sum(d.dx for d in batch), sum(d.dy for d in batch),
                             sum(abs(d.dx) for d in batch), sum(abs(d.dy) for d in batch),
                             min(d.lod for d in batch), max(d.lod for d in batch),
                             min(d.squal for d in batch), max(d.squal for d in batch))
                    batch.clear()
                    live.optical_logged += 1
            else:
                live.optical_window.clear()
            if (
                self.direct is not None and self.cfg.mouse_target == "game"
                and enabled and live.model in (Model.LEFT, Model.RIGHT)
            ):
                live.mouse_held.clear()
                if sample is None:
                    return
                if self.focus is None or self.focus.direct_live():
                    self.direct.send_optical(
                        int(live.model is Model.RIGHT), sample.x, sample.y,
                        on_surface=not sample.lifted,
                    )
                return
            mapping = DEFAULT_CLICK_MAP.get(live.model.value, {})
            lifted = delta is not None and delta.lifted
            # The mask lives in mouse_held and is applied when the pad is read,
            # never by rewriting output_buttons: that field belongs to the
            # recalibration suppressor, which rewrites every hand on every
            # report. Storing the mask there meant one hand's report put the
            # other hand's trigger back, so a held ZL flapped at 133 Hz.
            if not enabled or not self.cfg.mouse_suppress_clicks:
                live.mouse_held.clear()
            else:
                if delta is not None and not lifted and sink is not None:
                    live.mouse_held |= {name for name in names if name in mapping}
                live.mouse_held &= names
            if not enabled or delta is None or lifted or sink is None:
                if enabled and lifted:
                    self.banner = "Mouse paused: sensor is lifted."
                return
            live.mouse_pointer.sensitivity = self.cfg.mouse_sensitivity
            live.mouse_pointer.acceleration = self.cfg.mouse_acceleration
            ix, iy = live.mouse_pointer.feed(delta.dx, delta.dy)
            changed, wheel = live.mouse_clicks.edges(names, mapping)
            target = self.cfg.mouse_target
        if sink is None:
            return
        if ix or iy:
            sink.move(ix, iy, target=target)
        for name, down in changed.items():
            sink.button(name, down)
        if wheel:
            sink.wheel(wheel)

    def _gesture_ready(self) -> RecalGesture:
        self.gesture.hold_s = self.cfg.recal_hold_s
        self.gesture.which = self.cfg.recal_buttons if self.cfg.recal_buttons in {
            "capture",
            "c",
            "either",
            "both",
        } else "either"
        self.gesture.passthrough = self.cfg.recal_passthrough
        return self.gesture

    def _gesture_from_controllers(self, now: float):
        capture = False
        c_down = False
        samples: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {}
        with self._lock:
            for live in self.controllers.values():
                if not live.connected:
                    continue
                buttons = Button(live.last_buttons)
                if live.model is Model.LEFT and buttons & Button.CAPTURE:
                    capture = True
                if live.model is Model.RIGHT and buttons & Button.CHAT:
                    c_down = True
                if live.raw_gyro_dps is not None and live.wire_accel is not None:
                    samples[live.address] = (live.raw_gyro_dps, live.wire_accel)
        shortcuts_enabled = self.local_shortcuts_enabled("recal")
        return self._gesture_ready().update(
            now, capture and shortcuts_enabled, c_down and shortcuts_enabled, samples
        )

    def _apply_recal_event(self, event) -> None:
        with self._lock:
            if event.announce:
                self.banner = event.notice
            for live in self.controllers.values():
                bits = live.last_buttons
                if event.suppress_capture:
                    bits &= ~int(Button.CAPTURE)
                if event.suppress_c:
                    bits &= ~int(Button.CHAT)
                live.output_buttons = bits
                if event.biases and live.address in event.biases:
                    live.gyro.bias = event.biases[live.address]
                    live.gyro.ready = True
                    live.gyro._samples.clear()
                if event.aligns and live.address in event.aligns:
                    live.orient = rotation_from_to(event.aligns[live.address], FLAT)
        if event.rumble:
            self._feedback_all("rumble", event.rumble)
        if event.blink is True:
            self._feedback_all("led", 0x0F)
        elif event.blink is False:
            self._feedback_all("led", 0x00)
        if event.restore_leds:
            self.refresh_leds()

    def led_mask_for(self, address: str) -> int:
        return self.led_plan().get(address, 0x01)

    def led_plan(self) -> dict[str, int]:
        with self._lock:
            lives = [live for live in self.controllers.values() if live.connected]
            rows = [(live.address, live.model.value, self._applied_mode(live)) for live in lives]
            order = [
                live.address
                for live in sorted(lives, key=lambda live: self._preferred_slot(live))
            ]
        return assign_players(rows, order=order)

    def refresh_leds(self) -> None:
        for address, mask in self.led_plan().items():
            self._feedback_one(address, "led", mask)

    def _feedback_one(self, address: str, kind: str, payload: object) -> None:
        with self._lock:
            self.feedback_log.append((kind, payload))
            self._outbox.setdefault(address, deque(maxlen=64)).append((kind, payload))
        wake = self.on_feedback_wake
        if wake is not None:
            wake()

    def _feedback_all(self, kind: str, payload: object) -> None:
        with self._lock:
            addresses = [live.address for live in self.controllers.values() if live.connected]
            self.feedback_log.append((kind, payload))
            for address in addresses:
                self._outbox.setdefault(address, deque(maxlen=64)).append((kind, payload))
        wake = self.on_feedback_wake
        if wake is not None:
            wake()

    def drain_feedback(self, address: str) -> list[tuple[str, object]]:
        with self._lock:
            queued = self._outbox.pop(address, deque())
            return list(queued)

    def wheel_pose(self, address: str):
        """Current accel and gyro in the frame the wheel setting applies to."""

        from joycon2link.output.wheel import WheelPose

        with self._lock:
            live = self.controllers.get(address)
            motion = live.wheel_motion if live is not None else None
            if motion is None:
                return None
            return WheelPose(
                accel=tuple(motion.accel_g),
                gyro=(motion.pitch_dps, motion.yaw_dps, motion.roll_dps),
            )

    def _steer_locked(self, live: LiveController, wire: MotionSample) -> MotionSample:
        """Put the axis that steers a wheel onto roll for a sideways pad."""

        if self._applied_mode(live) != "sideways" or live.model not in (Model.LEFT, Model.RIGHT):
            return wire
        if live.model is Model.LEFT:
            axis, invert = self.cfg.steer_l, self.cfg.steer_invert_l
        else:
            axis, invert = self.cfg.steer_r, self.cfg.steer_invert_r
        if axis == "roll" and not invert:
            return wire
        pitch, yaw, roll = steer_axis(
            (wire.pitch_dps, wire.yaw_dps, wire.roll_dps), axis, invert
        )
        accel = steer_axis(wire.accel_g, axis, invert)
        return MotionSample(
            accel_g=accel, pitch_dps=pitch, yaw_dps=yaw, roll_dps=roll
        )

    def _quarter_for_locked(self, live: LiveController) -> int:
        if self._applied_mode(live) == "sideways" and live.model in (
            Model.LEFT,
            Model.RIGHT,
        ):
            # The same per-side turn the stick uses, so the wheel's steering
            # axis follows the grip instead of staying on the console's.
            return grip_quarter(live.model) + self._sideways_turn(live.model)
        if live.model in (Model.PRO, Model.GAMECUBE):
            return 0
        return self._sideways_quarter_locked()

    def _sideways_quarter_locked(self) -> int:
        joycons = [
            live
            for live in self.controllers.values()
            if live.connected and live.model in (Model.LEFT, Model.RIGHT)
        ]
        if len(joycons) != 1:
            return 0
        # An explicit sideways mode already picked the grip. Do not add the
        # legacy single-controller rotation on top of it.
        if mode_for(self.cfg, joycons[0].address) == "sideways":
            return 0
        return sideways_quarter(self.cfg.sideways_single)

    def _solo_hold_for(self, address: str) -> HoldExtender:
        hold = self._solo_hold.get(address)
        if hold is None:
            hold = HoldExtender(self.cfg.min_hold_ms / 1000.0)
            self._solo_hold[address] = hold
        else:
            hold.min_hold_s = self.cfg.min_hold_ms / 1000.0
        return hold

    def _publish(self, now: float) -> None:
        with self._lock:
            dual_hands: list[HandPair] = []
            solos: list[tuple[LiveController, HandPair]] = []
            for live in self.controllers.values():
                live.dsu_slot = None
                if not live.connected or not live.has_input:
                    continue
                if self._is_solo(live):
                    solos.append((live, self._solo_hand(live)))
                else:
                    dual_hands.append(self._dual_hand(live))
            used_slots: dict[int, str] = {}
            samples: dict[int, PadSample] = {}
            mac_to_live = {
                _mac_bytes(live.address).hex(): live
                for live in self.controllers.values()
                if live.connected
            }
            for hand in dual_hands:
                preferred = self._dual_preferred_slot(hand.model)
                slot = self._claim_slot(preferred, used_slots, hand)
                if slot is None:
                    continue
                owner = mac_to_live.get(hand.mac.hex())
                samples[slot] = dsu_from_hand(
                    hand,
                    slot,
                    timestamp_us=time.time_ns() // 1000,
                    mirror_stick=False,
                    rail_buttons=self._output_bits(owner) if owner and hand.model in (Model.LEFT, Model.RIGHT) else 0,
                )
                if owner is not None:
                    owner.dsu_slot = slot
                    owner.detail = f"motion slot {slot}"
            solo_states: list[tuple[int, str, PadState]] = []
            solos.sort(key=lambda item: self._solo_sort_key(item[0]))
            for live, hand in solos:
                state = merge_pairs([hand])
                solo_states.append((live.dsu_slot, live.address, state))
                if live.motion_available is False:
                    live.detail = "no motion"
                    live.dsu_slot = None
                    continue
                preferred = self._preferred_slot(live)
                slot = self._claim_slot(preferred, used_slots, hand)
                if slot is None:
                    live.detail = "no free DSU slot"
                    continue
                live.dsu_slot = slot
                live.detail = (
                    f"own pad slot {slot}" if live.source == "hid" else f"P{slot + 1} slot {slot}"
                )
                samples[slot] = dsu_from_hand(
                    hand,
                    slot,
                    timestamp_us=time.time_ns() // 1000,
                    rail_buttons=hand.buttons if self._applied_mode(live) == "single" else 0,
                    mirror_stick=False,
                )
                solo_states[-1] = (slot, live.address, state)
            solo_states.sort(key=lambda item: item[0] if isinstance(item[0], int) else 99)
            merged = merge_pairs(dual_hands)
            # The combined target exists only for dual-mode hands. Sideways
            # and HID pads never ride on it, so a sideways Joy-Con cannot
            # leave a neutral third Xbox controller behind.
            self.combined_active = bool(dual_hands)
            self.pad = self.hold.apply(merged, now) if dual_hands else PadState()
            devices: dict[str, PadState] = {}
            for _slot, address, state in solo_states:
                devices[canonical_key(address)] = self._solo_hold_for(address).apply(state, now)
            self._device_pads = devices
            self.samples = samples
            self._pad_reasons = {}
            if self.combined_active:
                self._pad_reasons["combined"] = "P1 dual Joy-Con pair"
            for slot, address, _state in solo_states:
                live = self.controllers.get(address)
                if live is None:
                    continue
                if slot is None:
                    live.dsu_slot = None
                    self._pad_reasons[canonical_key(address)] = f"{self._friendly(live)} no motion"
                    continue
                live.dsu_slot = slot
                self._pad_reasons[canonical_key(address)] = f"{self._friendly(live)} slot {slot}"
            self._write_dsu_line()
            signature = (self.combined_active, tuple(devices))
            if signature != self._pad_signature:
                self._pad_signature = signature
                self._pad_reset = True
            self.generation += 1
        callback = self.on_output
        if callback is not None:
            callback()

    def _dual_preferred_slot(self, model: Model) -> int:
        """Keep each joined hand on its configured slot through reconnects."""

        from joycon2link.output.players import dual_motion_slots, split_layout

        if (
            not split_layout(self.cfg.player_layout)
            and model in (Model.LEFT, Model.RIGHT)
        ):
            slots = dual_motion_slots(self.cfg.right_slot, self.cfg.left_slot, self.cfg.dual_motion)
            return slots["left" if model is Model.LEFT else "right"]
        return slot_for(model, self.cfg)

    def _preferred_slot(self, live: LiveController) -> int:
        from joycon2link.output.players import LAYOUT_L_P1, LAYOUT_R_P1, normalize_layout

        layout = normalize_layout(self.cfg.player_layout)
        if live.model in (Model.LEFT, Model.RIGHT) and layout == LAYOUT_L_P1:
            return 0 if live.model is Model.LEFT else 1
        if live.model in (Model.LEFT, Model.RIGHT) and layout == LAYOUT_R_P1:
            return 0 if live.model is Model.RIGHT else 1
        return slot_for(live.model, self.cfg)

    def _solo_sort_key(self, live: LiveController) -> tuple[int, int]:
        from joycon2link.output.players import split_layout

        if split_layout(self.cfg.player_layout) and live.model in (Model.LEFT, Model.RIGHT):
            return (0, self._preferred_slot(live))
        return (1, slot_for(live.model, self.cfg))

    def _is_solo(self, live: LiveController) -> bool:
        if self._applied_mode(live) in {"sideways", "single"} and live.model in (
            Model.LEFT,
            Model.RIGHT,
        ):
            return True
        return live.source == "hid" and live.kind in {"ds4", "pro", "generic"}

    def _solo_hand(self, live: LiveController) -> HandPair:
        mode = self._applied_mode(live)
        if mode == "sideways" and live.model in (Model.LEFT, Model.RIGHT):
            return self._sideways_hand(live)
        if mode == "single" and live.model in (Model.LEFT, Model.RIGHT):
            return self._single_hand(live)
        return HandPair(
            model=Model.PRO,
            buttons=self._output_bits(live),
            left_stick=live.last_left,
            right_stick=live.last_right,
            motion=live.last_motion,
            mac=_mac_bytes(live.address),
            battery=dsu_battery(live.battery_mv, live.charging_state),
        )

    def on_hid_sample(
        self,
        address: str,
        *,
        model: Model,
        kind: str,
        buttons: int,
        left: tuple[float, float],
        right: tuple[float, float],
        motion,
        battery_mv: int | None,
        path: str = "",
        host_time: float | None = None,
        triggers: tuple[float, float] = (0.0, 0.0),
        touches: tuple = (),
        vendor: int = 0,
        product: int = 0,
        product_name: str = "",
        raw_left: tuple[int, int] | None = None,
        raw_right: tuple[int, int] | None = None,
        motion_available: bool | None = None,
    ) -> None:
        with self._lock:
            live = self.controllers.get(address)
            if live is None or live.model is not model:
                live = LiveController(
                    address=address,
                    model=model,
                    gyro=GyroCalibrator(
                        window=self.cfg.bias_window,
                        threshold_dps=self.cfg.bias_threshold_dps,
                    ),
                    left_stick=StickCalibrator(deadzone=self.cfg.stick_deadzone),
                    right_stick=StickCalibrator(deadzone=self.cfg.stick_deadzone),
                )
                self.controllers[address] = live
            live.connected = True
            live.has_input = True
            live.source = "hid"
            live.kind = kind
            if product_name:
                live.product_name = product_name
            live.model = model
            live.hid_path = path or live.hid_path
            live.vendor = vendor or live.vendor
            live.product = product or live.product
            if not live.vendor:
                live.vendor, live.product = _hid_ids(address)
            live.last_buttons = int(buttons)
            live.last_triggers = (float(triggers[0]), float(triggers[1])) if len(triggers) >= 2 else (0.0, 0.0)
            live.last_touches = tuple(touches)
            live.last_left = _with_invert(self.cfg, address, "left", left)
            live.last_right = _with_invert(self.cfg, address, "right", right)
            live.battery_mv = battery_mv
            live.link_state = "online"
            live.detail = "HID online"
            live.report_count += 1
            live.raw_sticks = (raw_left, raw_right)
            if motion_available is not None:
                live.motion_available = motion_available
            live.timing.push(time.perf_counter() if host_time is None else host_time, live.report_count)
            if motion is not None:
                gyro = (motion.pitch_dps, motion.yaw_dps, motion.roll_dps)
                if live.gyro.ready:
                    gyro = tuple(axis - bias for axis, bias in zip(gyro, live.gyro.bias))
                live.raw_gyro_dps = (motion.pitch_dps, motion.yaw_dps, motion.roll_dps)
                live.wire_accel = motion.accel_g
                accel = motion.accel_g
                if live.orient is not None:
                    accel = apply_rotation(live.orient, accel)
                    gyro = apply_rotation(live.orient, gyro)
                live.last_motion = MotionSample(accel_g=accel, pitch_dps=gyro[0], yaw_dps=gyro[1], roll_dps=gyro[2])
        moment = self.clock()
        self._apply_recal_event(self._gesture_from_controllers(moment))
        self._publish(moment)

    def remember_device(self, address: str, model: Model) -> None:
        key = canonical_key(address)
        if self.cfg.remembered.get(key) == model.value:
            return
        self.cfg.remembered[key] = model.value
        path = self.cfg.config_path
        if path is not None:
            save_config(path, self.cfg)
        self.note(f"remembered {model.label} {address} for reconnect")

    def set_hid_cloak(self, address: str, enabled: bool) -> str:
        from joycon2link.input.hidhide import hidhide_set

        with self._lock:
            live = self.controllers.get(address)
            path = live.hid_path if live is not None else ""
        if not path:
            message = "This pad has no HID path to hide."
            self.set_banner(message)
            return message
        message = hidhide_set(path, enabled)
        if enabled and ("not installed" in message or "Windows driver" in message or "did not" in message):
            self.set_banner(message)
            self.note(message)
            return message
        self.cfg.hid_cloak[address] = enabled
        if self.cfg.config_path is not None:
            save_config(self.cfg.config_path, self.cfg)
        self.set_banner(message)
        self.note(message)
        return message

    def start_hid_capture(self, address: str, seconds: float = 30.0) -> str:
        from joycon2link.config import bundle_root

        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe = "".join(ch if ch.isalnum() else "-" for ch in address)[:40]
        path = bundle_root() / f"hid-capture-{safe}-{stamp}.txt"
        handle = path.open("a", encoding="utf-8")
        handle.write(f"# {address} for {seconds:.0f}s\n")
        with self._lock:
            previous = self._captures.get(address)
            self._captures[address] = (handle, time.monotonic() + seconds)
        if previous is not None:
            previous[0].close()
        self.note(f"Capturing raw HID reports for {seconds:.0f}s -> {path.name}")
        self.set_banner(f"Writing raw reports to {path.name}")
        return str(path)

    def record_hid_bytes(self, address: str, data: bytes) -> None:
        with self._lock:
            record = self._captures.get(address)
            if record is None:
                return
            handle, until = record
            if time.monotonic() > until:
                handle.close()
                self._captures.pop(address, None)
                self.note(f"HID capture finished for {address}")
                return
            report_id = data[0] if data else 0
            handle.write(f"{time.time():.3f} id=0x{report_id:02x} len={len(data)} {data.hex()}\n")
            handle.flush()

    def set_link_state(self, address: str, state: str) -> None:
        with self._lock:
            live = self.controllers.get(address)
            if live is None:
                return
            live.link_state = state
            if not live.connected:
                live.detail = state

    def _output_bits(self, live: LiveController) -> int:
        bits = live.last_buttons if live.output_buttons is None else live.output_buttons
        for name in live.mouse_held:
            member = Button.__members__.get(name)
            if member is not None:
                bits &= ~int(member)
        return bits

    RAIL_BITS = int(Button.SL_L | Button.SR_L | Button.SL_R | Button.SR_R)

    def _dual_hand(self, live: LiveController) -> HandPair:
        bits = self._output_bits(live)
        if live.model in (Model.LEFT, Model.RIGHT):
            # A pair held like a pad does not use the rail buttons, and both
            # hands' SL/SR would land on the same pad anyway. Sideways and
            # single modes still read them as bumpers.
            bits &= ~self.RAIL_BITS
        return HandPair(
            model=live.model,
            buttons=bits,
            left_stick=live.last_left,
            right_stick=live.last_right,
            motion=live.last_motion,
            mac=_mac_bytes(live.address),
            battery=dsu_battery(live.battery_mv, live.charging_state),
        )

    def _sideways_turn(self, model: Model) -> int:
        mode = self.cfg.sideways_l if model is Model.LEFT else self.cfg.sideways_r
        return extra_quarter(mode)

    def _single_hand(self, live: LiveController) -> HandPair:
        """One Joy-Con held upright is its own pad, with nothing turned.

        The console grip, the sticks and the buttons reach the emulator as they
        are, which is what a racket or bowling game expects; only the pad and
        the motion slot are separate per hand.
        """

        stick = live.last_left if live.model is Model.LEFT else live.last_right
        return HandPair(
            model=Model.PRO,
            buttons=self._output_bits(live),
            left_stick=stick,
            right_stick=(0.0, 0.0),
            motion=live.last_motion,
            mac=_mac_bytes(live.address),
            battery=dsu_battery(live.battery_mv, live.charging_state),
        )

    def _sideways_hand(self, live: LiveController) -> HandPair:
        extra = self._sideways_turn(live.model)
        mapped = remap_sideways_buttons(live.model, Button(self._output_bits(live)), extra)
        raw = live.last_left if live.model is Model.LEFT else live.last_right
        stick = sideways_stick(live.model, raw[0], raw[1], extra)
        # Model.PRO makes the merged pad take the rotated stick as the left
        # stick and leave the right stick at rest. The real model stays on
        # the controller for the GUI and the slot.
        return HandPair(
            model=Model.PRO,
            buttons=int(mapped),
            left_stick=stick,
            right_stick=(0.0, 0.0),
            motion=live.last_motion,
            mac=_mac_bytes(live.address),
            battery=dsu_battery(live.battery_mv, live.charging_state),
        )

    @staticmethod
    def _claim_slot(preferred: int, used: dict[int, str], hand: HandPair) -> int | None:
        if preferred not in used:
            used[preferred] = hand.mac.hex()
            return preferred
        for slot in range(8):
            if slot not in used:
                used[slot] = hand.mac.hex()
                return slot
        return None

    def take_output(self) -> tuple[int, PadState, dict[int, PadSample]]:
        with self._lock:
            return self.generation, self.pad, dict(self.samples)

    def extra_pads(self) -> dict[str, PadState]:
        with self._lock:
            return dict(self._device_pads)

    def save_stick_cal(self, address: str, entry: dict) -> None:
        self.cfg.stick_cals[address] = entry
        if self.cfg.config_path is not None:
            save_config(self.cfg.config_path, self.cfg)
        left = entry.get("left", ())
        right = entry.get("right", ())
        self.note(
            f"stick calibration saved for {address}: "
            f"L {left[:2]} R {right[:2]} deadzone {entry.get('deadzone')}"
        )

    def clear_stick_cal(self, address: str) -> None:
        self.cfg.stick_cals.pop(address, None)
        if self.cfg.config_path is not None:
            save_config(self.cfg.config_path, self.cfg)
        self.note(f"stick calibration reset to factory for {address}")

    def remember_pairing(self, address: str, *, host: str, console: str | None) -> None:
        """Record that a Joy-Con now wakes for this PC, and which console it left."""

        self.cfg.paired_hosts[address] = host
        if console:
            self.cfg.console_hosts[address] = console
        if self.cfg.config_path is not None:
            save_config(self.cfg.config_path, self.cfg)
        self.note(f"{address} now paired to this PC ({host}); console was {console or 'unknown'}")

    def set_hid_deadzone(self, address: str, value: float) -> None:
        zone = max(0.0, min(0.4, float(value)))
        self.cfg.hid_deadzones[address] = zone
        if self.cfg.config_path is not None:
            save_config(self.cfg.config_path, self.cfg)

    def save_config_now(self) -> None:
        if self.cfg.config_path is not None:
            save_config(self.cfg.config_path, self.cfg)

    def pad_reasons(self) -> dict[str, str]:
        with self._lock:
            return dict(self._pad_reasons)

    def _friendly(self, live: LiveController) -> str:
        if live.product_name:
            return live.product_name
        if live.vendor == 0x0E6F:
            return "PDP Pro-style"
        if live.model is Model.LEFT:
            return "Joy-Con 1 (L)" if live.source == "hid" else "Joy-Con 2 (L)"
        if live.model is Model.RIGHT:
            return "Joy-Con 1 (R)" if live.source == "hid" else "Joy-Con 2 (R)"
        if live.model is Model.PRO and live.source == "hid":
            return "Pro-style pad"
        return live.model.label

    def _sideways_note(self, live: LiveController) -> str:
        """Say where a sideways stick actually points, so the mapping is visible."""

        if self._applied_mode(live) != "sideways" or live.model not in (Model.LEFT, Model.RIGHT):
            return ""
        raw = live.last_left if live.model is Model.LEFT else live.last_right
        x, y = sideways_stick(live.model, raw[0], raw[1], self._sideways_turn(live.model))
        note = "sideways"
        if (x * x + y * y) ** 0.5 >= 0.5:
            if abs(y) >= abs(x):
                note += " stick → " + ("up" if y > 0 else "down")
            else:
                note += " stick → " + ("right" if x > 0 else "left")
        motion = live.last_motion
        if motion is not None:
            # What reaches the emulator, so an axis can be named instead of guessed.
            note += (
                f"   p {motion.pitch_dps:+.0f} y {motion.yaw_dps:+.0f}"
                f" r {motion.roll_dps:+.0f}"
            )
        return note

    def _write_dsu_line(self) -> None:
        if not self.dsu_endpoint:
            return
        parts: list[str] = []
        if self.combined_active:
            parts.append("P1 slot 0")
        ordered = sorted(
            (
                live
                for live in self.controllers.values()
                if live.dsu_slot is not None and live.has_input and live.connected
            ),
            key=lambda live: (live.dsu_slot or 0, live.address),
        )
        for live in ordered:
            parts.append(f"{self._friendly(live)} slot {live.dsu_slot}")
        tail = "  ".join(parts) if parts else "no live players"
        self.dsu_text = f"{self.dsu_endpoint}  {tail}"

    def gamepad_targets(self) -> tuple[PadState | None, dict[str, PadState]]:
        """Combined pad, or None when it should be unplugged, plus one pad per solo."""

        with self._lock:
            combined = self.pad if self.combined_active else None
            return combined, dict(self._device_pads)

    def snapshot(self) -> Snapshot:
        with self._lock:
            rows = []
            controllers = []
            for live in self.controllers.values():
                stats: TimingStats = live.timing.stats()
                interval = (
                    f"{live.interval_ms:.2f} ms" if live.interval_ms is not None else "—"
                )
                state = "up" if live.connected else "down"
                bias = "locked" if live.gyro.ready else "learning"
                rows.append(
                    f"{live.model.label:18} {state:4}  "
                    f"interval {interval:>10}  "
                    f"{stats.report_hz:6.1f} Hz  "
                    f"jitter {stats.jitter_ms:5.2f} ms  "
                    f"gap {stats.max_gap_ms:6.1f} ms  "
                    f"gyro {bias}"
                )
                controllers.append(
                    {
                        "model": live.model.value,
                        "label": self._friendly(live),
                        "grip_connection": ("USB grip" if live.source == "usb" else
                                            "Wireless grip" if live.grip_report_state else ""),
                        "address": live.address,
                        "connected": live.connected,
                        "pc_link": live.source in {"ble", "winrt"},
                        "link_paused": live.address in self._paused_links,
                        "idle_sleeping": live.idle_sleeping,
                        "interval_ms": live.interval_ms,
                        "latency": live.latency,
                        "supervision_ms": live.supervision_ms,
                        "dle_tx_octets": live.dle_tx_octets,
                        "mtu": live.mtu,
                        "hz": stats.report_hz,
                        "jitter_ms": stats.jitter_ms,
                        "max_gap_ms": stats.max_gap_ms,
                        "counter_mode": stats.counter_mode,
                        "counter_dropped": stats.counter_dropped,
                        "gyro_ready": live.gyro.ready,
                        "left_stick": live.last_left,
                        "right_stick": live.last_right,
                        "sideways_note": self._sideways_note(live),
                        "buttons": live.last_buttons,
                        "battery_mv": live.battery_mv,
                        "charging_state": live.charging_state,
                        "detail": "Sleeping" if live.idle_sleeping else live.detail,
                        "mode": self._applied_mode(live),
                        "link_state": "up" if live.connected else "down",
                        "buttons_down": _button_names(live.last_buttons),
                        "motion": _motion_dict(live.last_motion),
                        "mouse": live.last_mouse,
                        "mouse_enabled": self._mouse_active(live),
                        "mouse_auto": live.auto_requested,
                        "mouse_available": self.cfg.mouse_policy != "off",
                        "source": live.source,
                        "kind": live.kind,
                        "hid_path": live.hid_path,
                        "hid_cloak": bool(self.cfg.hid_cloak.get(live.address, False)),
                        "dsu_slot": live.dsu_slot,
                        "vendor": live.vendor,
                        "product": live.product,
                        "triggers": live.last_triggers,
                        "touches": live.last_touches,
                        "deadzone": (
                            self.cfg.hid_deadzones.get(live.address, self.cfg.hid_stick_deadzone)
                            if live.source == "hid"
                            else self.cfg.stick_deadzone
                        ),
                        "raw_gyro": live.raw_gyro_dps,
                        "raw_accel": live.wire_accel,
                        "raw_sticks": live.raw_sticks,
                        "motion_available": live.motion_available,
                    }
                )
            if not rows:
                rows.append("No controllers yet. Hold SYNC on each Joy-Con until it shows up.")
            return Snapshot(
                lines=tuple(rows),
                log=tuple(self.log),
                pad=self.pad,
                controllers=tuple(controllers),
                dongle=self.dongle_text,
                dsu=self.dsu_text,
                notice=self.banner,
            )


def _stick_entry(cfg, address: str) -> dict | None:
    from joycon2link.ble.address import lookup_keys

    for key in (address, *lookup_keys(address)):
        entry = cfg.stick_cals.get(key)
        if isinstance(entry, dict):
            return entry
    return None


def _saved_stick_cal(cfg, address: str) -> dict | None:
    entry = _stick_entry(cfg, address)
    if isinstance(entry, dict) and entry.get("left") and entry.get("right"):
        return entry
    return None


def _with_invert(cfg, address: str, side: str, stick: tuple[float, float]) -> tuple[float, float]:
    entry = _stick_entry(cfg, address) or {}
    x, y = stick
    if entry.get(f"invert_{side}_x"):
        x = -x
    if entry.get(f"invert_{side}_y"):
        y = -y
    return x, y


def _normalize_saved(raw: tuple[int, int], entry: dict, side: str) -> tuple[float, float]:
    from joycon2link.input.switch_proto import StickCal, apply_stick_cal, radial_deadzone

    parts = entry[side]
    cal = StickCal(*(int(part) for part in parts))
    x, y = apply_stick_cal(raw[0], raw[1], cal)
    return radial_deadzone(x, y, float(entry.get("deadzone", 0.08)), (x, y), hysteresis=0.0)


def _hid_ids(address: str) -> tuple[int, int]:
    parts = address.split(":")
    if len(parts) >= 3 and len(parts[0]) == 4 and len(parts[1]) == 4:
        try:
            return int(parts[0], 16), int(parts[1], 16)
        except ValueError:
            return 0, 0
    return 0, 0


def _button_names(mask: int) -> tuple[str, ...]:
    buttons = Button(mask)
    names = []
    for bit in Button:
        if bit.value and bit.value & (bit.value - 1) == 0 and bit in buttons:
            names.append(bit.name)
    return tuple(names)


def _motion_dict(sample: MotionSample | None) -> dict | None:
    if sample is None:
        return None
    return {
        "accel": sample.accel_g,
        "pitch": sample.pitch_dps,
        "yaw": sample.yaw_dps,
        "roll": sample.roll_dps,
    }


def _mac_bytes(address: str) -> bytes:
    parts = address.replace("-", ":").split(":")
    try:
        raw = bytes(int(part, 16) for part in parts)
    except ValueError:
        raw = b""
    if len(raw) == 6:
        return raw
    # HID ids are not MAC addresses. Fold them so two pads do not share a DSU id.
    import hashlib

    return hashlib.sha1(address.encode("utf-8")).digest()[:6]
