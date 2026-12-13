"""ViGEmBus output. Windows only; imported lazily so tests run elsewhere.

Pad lifecycle:

* The combined pad exists only while at least one controller is in dual mode.
  It carries those dual-mode hands and nothing else. When the last dual-mode
  controller disconnects, or every connected controller is sideways or its
  own HID pad, the combined target is removed. A sideways left Joy-Con plus
  a dual right Joy-Con is two targets (combined right hand, plus the left
  Joy-Con), never a third neutral pad.
* A sideways or upright Joy-Con, or a full HID pad (DualShock 4, Pro,
  generic), has one target keyed by device address.
* A target is never removed the moment its controller blinks out. ViGEm
  numbers targets in creation order and does not reuse a number reliably, so
  unplugging on a 1 s reconnect would move every later controller's number
  and a game bound to "Controller 2" would silently start reading the other
  hand. A target whose device is missing stays plugged and neutral for
  GRACE_S, then goes away.
"""

from __future__ import annotations

import logging
import sys
import time

from joycon2link.output.pad import PadState, empty_pad, vigem_stick

log = logging.getLogger(__name__)

# How long a target outlives its controller, so a reconnect keeps its number.
GRACE_S = 180.0


def unplug_vigem(pad: object) -> None:
    """Remove one ViGEm target. Zeroing the report leaves the device in PnP."""

    if hasattr(pad, "unplug"):
        pad.unplug()
        return
    client = getattr(pad, "_client", None)
    if client is None:
        bus = getattr(pad, "_bus", None) or getattr(pad, "vgamepad_bus", None)
        client = getattr(bus, "_client", None) if bus is not None else None
        if client is None and bus is not None and hasattr(bus, "target_remove"):
            target = getattr(pad, "_target", None) or getattr(pad, "target", None)
            try:
                bus.target_remove(pad if target is None else target)
            except Exception as exc:
                log.warning("ViGEm target_remove failed: %s", exc)
            return
    target = getattr(pad, "_target", None) or getattr(pad, "target", None)
    if client is not None and target is not None and hasattr(client, "target_remove"):
        try:
            client.target_remove(target)
        except Exception as exc:
            log.warning("ViGEm target_remove failed: %s", exc)
        try:
            pad._target = None  # type: ignore[attr-defined]
        except Exception:
            pass
        log.info("virtual pad removed")
        return
    log.info("virtual pad dropped")


class VirtualPads:
    def __init__(self, kind: str, *, factory=None, on_vibration=None) -> None:
        self.on_vibration = on_vibration
        self.kind = kind
        self._factory = factory
        self._buttons: dict[str, dict[str, object]] = {}
        self._combined: list[tuple[str, object]] | None = None
        self._combined_seen = 0.0
        self._devices: dict[str, list[tuple[str, object]]] = {}
        self._seen: dict[str, float] = {}
        self.grace_s = GRACE_S
        self.clock = time.monotonic
        if factory is not None:
            return
        if sys.platform == "linux" and kind != "none":
            from joycon2link.output.linux_pad import LinuxPad
            self._factory = lambda label: [("uinput", LinuxPad())]
            return
        if kind == "none" or sys.platform != "win32":
            if kind != "none" and sys.platform != "win32":
                log.warning("ViGEm is Windows-only; virtual pad %s not created", kind)
            self._factory = None
            return
        self._factory = self._spawn

    def push(self, state: PadState) -> None:
        """Backward-compatible combined update. Does not create a pad by itself."""

        self.sync(state, {})

    def push_extras(self, states: dict[str, PadState]) -> None:
        self.sync(None, states)

    def sync(
        self,
        combined: PadState | None,
        devices: dict[str, PadState],
        *,
        reasons: dict[str, str] | None = None,
    ) -> None:
        """Create, reuse, or remove targets so the set matches `devices`.

        `combined` None removes the merged pad. Each device key is one
        controller address and owns at most one target group.
        """

        now = self.clock()
        if combined is None:
            if self._combined is not None:
                if now - self._combined_seen > self.grace_s:
                    self._drop_group(self._combined)
                    self._combined = None
                else:
                    for name, pad in self._combined:
                        self._write(name, pad, empty_pad())
        else:
            self._combined_seen = now
            if self._combined is None and self._factory is not None:
                self._combined = self._factory("combined")
                reason = (reasons or {}).get("combined", "combined pad")
                log.info("virtual pad created for combined (%s)", reason)
            for name, pad in self._combined or []:
                self._write(name, pad, combined)
        from joycon2link.input.hid_allow import MAX_HID_DEVICES, blocked_output_identity

        accepted: dict[str, PadState] = {}
        for key, state in devices.items():
            if blocked_output_identity(key):
                log.warning("refusing virtual pad for %s; it looks like a pad this program created", key)
                continue
            if len(accepted) >= MAX_HID_DEVICES:
                log.warning("refusing virtual pad for %s; hard cap of %s", key, MAX_HID_DEVICES)
                continue
            accepted[key] = state
        for key in list(self._devices):
            if key in accepted:
                continue
            if now - self._seen.get(key, 0.0) > self.grace_s:
                self._drop_group(self._devices.pop(key))
                self._seen.pop(key, None)
            else:
                for name, pad in self._devices[key]:
                    self._write(name, pad, empty_pad())
        for key, state in accepted.items():
            self._seen[key] = now
            group = self._devices.get(key)
            if group is None and self._factory is not None:
                group = self._factory(key)
                self._devices[key] = group
                reason = (reasons or {}).get(key, key)
                log.info("virtual pad created for %s (%s)", key, reason)
            for name, pad in group or []:
                self._write(name, pad, state)

    def _drop_group(self, group: list[tuple[str, object]] | None) -> None:
        if not group:
            return
        for _name, pad in group:
            unplug_vigem(pad)

    def _spawn(self, label: str) -> list[tuple[str, object]]:
        import vgamepad as vg  # type: ignore

        group: list[tuple[str, object]] = []
        names = []
        if self.kind in {"xbox360", "both"}:
            names.append("xbox360")
        if self.kind in {"ds4", "both"}:
            names.append("ds4")
        for name in names:
            if name == "xbox360":
                pad = vg.VX360Gamepad()
                buttons = _XBOX_BUTTONS(vg)
            else:
                pad = vg.VDS4Gamepad()
                buttons = _DS4_BUTTONS(vg)
            group.append((name, pad))
            self._buttons[name] = buttons
            self._watch_vibration(label, pad)
        return group

    def _watch_vibration(self, label: str, pad) -> None:
        """Games rumble through the pad, not through DSU. ViGEm reports it here."""

        if self.on_vibration is None or not hasattr(pad, "register_notification"):
            return

        def on_vibration(_client, _target, large_motor, small_motor, _led, _user) -> None:
            try:
                level = max(int(large_motor or 0), int(small_motor or 0))
                self.on_vibration(label, max(0, min(255, level)))
            except Exception:
                log.warning("vibration callback failed", exc_info=True)

        try:
            pad.register_notification(on_vibration)
        except Exception as exc:
            log.info("virtual pad vibration unavailable: %s", exc)

    def _write(self, name: str, pad, state: PadState) -> None:
        if name == "uinput":
            pad.write(state)
            return
        pressed = state.pressed_names()
        for button, code in self._buttons.get(name, {}).items():
            if button in pressed:
                pad.press_button(code)
            else:
                pad.release_button(code)
        if name == "ds4":
            self._ds4_specials(pad, pressed)
            self._ds4_hat(pad, pressed)
        lx, ly = vigem_stick(name, *state.left_stick)
        rx, ry = vigem_stick(name, *state.right_stick)
        pad.left_joystick_float(lx, ly)
        pad.right_joystick_float(rx, ry)
        pad.left_trigger_float(1.0 if state.zl else 0.0)
        pad.right_trigger_float(1.0 if state.zr else 0.0)
        pad.update()

    @staticmethod
    def _ds4_specials(pad, pressed: set[str]) -> None:
        import vgamepad as vg  # type: ignore

        if "home" in pressed:
            pad.press_special_button(vg.DS4_SPECIAL_BUTTONS.DS4_SPECIAL_BUTTON_PS)
        else:
            pad.release_special_button(vg.DS4_SPECIAL_BUTTONS.DS4_SPECIAL_BUTTON_PS)
        if "capture" in pressed:
            pad.press_special_button(vg.DS4_SPECIAL_BUTTONS.DS4_SPECIAL_BUTTON_TOUCHPAD)
        else:
            pad.release_special_button(vg.DS4_SPECIAL_BUTTONS.DS4_SPECIAL_BUTTON_TOUCHPAD)

    @staticmethod
    def _ds4_hat(pad, pressed: set[str]) -> None:
        import vgamepad as vg  # type: ignore

        up = "up" in pressed
        down = "down" in pressed
        left = "left" in pressed
        right = "right" in pressed
        directions = vg.DS4_DPAD_DIRECTIONS
        if up and left:
            hat = directions.DS4_BUTTON_DPAD_NORTHWEST
        elif up and right:
            hat = directions.DS4_BUTTON_DPAD_NORTHEAST
        elif down and left:
            hat = directions.DS4_BUTTON_DPAD_SOUTHWEST
        elif down and right:
            hat = directions.DS4_BUTTON_DPAD_SOUTHEAST
        elif up:
            hat = directions.DS4_BUTTON_DPAD_NORTH
        elif down:
            hat = directions.DS4_BUTTON_DPAD_SOUTH
        elif left:
            hat = directions.DS4_BUTTON_DPAD_WEST
        elif right:
            hat = directions.DS4_BUTTON_DPAD_EAST
        else:
            hat = directions.DS4_BUTTON_DPAD_NONE
        pad.directional_pad(hat)

    def reset(self) -> None:
        """Unplug every target so the next sync creates them in call order.

        A layout change uses this. P1 is created first and stays Xbox 360
        controller 1; P2 is created second.
        """

        self._drop_group(self._combined)
        self._combined = None
        for key in list(self._devices):
            self._drop_group(self._devices.pop(key))

    def close(self) -> None:
        self.reset()


def _XBOX_BUTTONS(vg):
    return {
        "a": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
        "b": vg.XUSB_BUTTON.XUSB_GAMEPAD_B,
        "x": vg.XUSB_BUTTON.XUSB_GAMEPAD_X,
        "y": vg.XUSB_BUTTON.XUSB_GAMEPAD_Y,
        "l": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
        "r": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
        "plus": vg.XUSB_BUTTON.XUSB_GAMEPAD_START,
        "minus": vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
        "home": vg.XUSB_BUTTON.XUSB_GAMEPAD_GUIDE,
        "stick_l": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB,
        "stick_r": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB,
        "up": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
        "down": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
        "left": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
        "right": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
    }


def _DS4_BUTTONS(vg):
    return {
        "a": vg.DS4_BUTTONS.DS4_BUTTON_CROSS,
        "b": vg.DS4_BUTTONS.DS4_BUTTON_CIRCLE,
        "x": vg.DS4_BUTTONS.DS4_BUTTON_TRIANGLE,
        "y": vg.DS4_BUTTONS.DS4_BUTTON_SQUARE,
        "l": vg.DS4_BUTTONS.DS4_BUTTON_SHOULDER_LEFT,
        "r": vg.DS4_BUTTONS.DS4_BUTTON_SHOULDER_RIGHT,
        "zl": vg.DS4_BUTTONS.DS4_BUTTON_TRIGGER_LEFT,
        "zr": vg.DS4_BUTTONS.DS4_BUTTON_TRIGGER_RIGHT,
        "plus": vg.DS4_BUTTONS.DS4_BUTTON_OPTIONS,
        "minus": vg.DS4_BUTTONS.DS4_BUTTON_SHARE,
        "stick_l": vg.DS4_BUTTONS.DS4_BUTTON_THUMB_LEFT,
        "stick_r": vg.DS4_BUTTONS.DS4_BUTTON_THUMB_RIGHT,
    }
