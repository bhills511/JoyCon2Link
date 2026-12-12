"""Generic HID gamepad decode for pads that are not Sony or Nintendo.

The PDP "Lic Pro Controller" (0e6f:0186) and similar boards do not speak the
Switch 0x30 report. When hidapi can return the report descriptor, fields are
taken from that. Otherwise a short heuristic reads the first axis-like bytes
as sticks and the following bytes as buttons. Both maps are unverified on
that PDP pad; the first raw reports are logged so a capture can correct them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from joycon2link.protocol.report import Button

_BUTTONS = (
    "A",
    "B",
    "X",
    "Y",
    "L",
    "R",
    "ZL",
    "ZR",
    "MINUS",
    "PLUS",
    "STICK_L",
    "STICK_R",
    "HOME",
    "CAPTURE",
)


@dataclass
class HidField:
    kind: str  # axis, hat, button
    usage: int
    bit_offset: int
    bit_size: int
    logical_min: int
    logical_max: int


@dataclass
class ReportLayout:
    report_id: int | None
    fields: list[HidField] = field(default_factory=list)


def _signed(value: int, size: int) -> int:
    if size <= 0 or size > 4:
        return value
    sign = 1 << (size * 8 - 1)
    if value & sign:
        return value - (1 << (size * 8))
    return value


def parse_report_descriptor(data: bytes) -> list[ReportLayout]:
    """Walk a HID report descriptor and keep input axes, hats, and buttons."""

    if not data:
        return []
    usage_page = 0
    report_size = 0
    report_count = 0
    report_id: int | None = None
    logical_min = 0
    logical_max = 0
    usage_min = 0
    usage_max = 0
    usages: list[int] = []
    bit_offset = 0
    layouts: dict[int | None, ReportLayout] = {}
    index = 0
    while index < len(data):
        prefix = data[index]
        if prefix == 0xFE:
            if index + 1 >= len(data):
                break
            index += 3 + data[index + 1]
            continue
        size = prefix & 0x03
        if size == 3:
            size = 4
        typ = (prefix >> 2) & 0x03
        tag = (prefix >> 4) & 0x0F
        raw = data[index + 1 : index + 1 + size]
        index += 1 + size
        value = int.from_bytes(raw, "little") if raw else 0
        signed = _signed(value, len(raw))
        if typ == 1:  # global
            if tag == 0:
                usage_page = value
            elif tag == 7:
                report_size = value
            elif tag == 8:
                report_id = value
                bit_offset = 0
            elif tag == 9:
                report_count = value
            elif tag == 1:
                logical_min = signed
            elif tag == 2:
                logical_max = signed
        elif typ == 2:  # local
            if tag == 0:
                usages.append(value)
            elif tag == 1:
                usage_min = value
            elif tag == 2:
                usage_max = value
        elif typ == 0:  # main item; locals apply only to this item
            if tag == 8:  # input
                constant = bool(value & 0x01)
                queue = list(usages)
                if usage_min or usage_max:
                    queue = list(range(usage_min, usage_max + 1))
                layout = layouts.setdefault(report_id, ReportLayout(report_id))
                for count in range(max(0, report_count)):
                    usage = queue[count] if count < len(queue) else (queue[-1] if queue else 0)
                    if not constant:
                        kind = _kind(usage_page, usage, report_size)
                        if kind:
                            layout.fields.append(
                                HidField(
                                    kind,
                                    usage,
                                    bit_offset,
                                    report_size,
                                    logical_min,
                                    logical_max,
                                )
                            )
                    bit_offset += report_size
            usages.clear()
            usage_min = usage_max = 0
    return [layout for layout in layouts.values() if layout.fields]


def _kind(page: int, usage: int, size: int) -> str:
    if page == 0x01 and usage == 0x39:
        return "hat"
    if page == 0x01 and usage in {0x30, 0x31, 0x32, 0x33, 0x34, 0x35}:
        return "axis"
    if page == 0x09 and size == 1:
        return "button"
    return ""


def _bits(data: bytes, offset: int, size: int) -> int:
    value = 0
    for bit in range(size):
        pos = offset + bit
        if data[pos // 8] & (1 << (pos % 8)):
            value |= 1 << bit
    return value


def _norm(value: int, lo: int, hi: int, *, invert: bool) -> float:
    if hi == lo:
        return 0.0
    scaled = ((value - lo) / (hi - lo)) * 2.0 - 1.0
    if invert:
        scaled = -scaled
    return max(-1.0, min(1.0, scaled))


def sample_from_layout(data: bytes, layouts: list[ReportLayout]):
    from joycon2link.input.hid_parse import HidSample

    if not data or not layouts:
        return None
    report_id = data[0]
    layout = next((item for item in layouts if item.report_id == report_id), None)
    if layout is None:
        layout = next((item for item in layouts if item.report_id is None), None)
    if layout is None:
        return None
    payload = data[1:] if layout.report_id is not None else data
    axes: dict[int, float] = {}
    buttons = Button(0)
    hat = None
    button_index = 0
    for item in layout.fields:
        if item.bit_offset // 8 >= len(payload):
            continue
        raw = _bits(payload, item.bit_offset, item.bit_size)
        if item.kind == "axis":
            axes[item.usage] = _norm(raw, item.logical_min, item.logical_max, invert=item.usage in {0x31, 0x34})
        elif item.kind == "hat":
            hat = raw
        elif item.kind == "button" and raw:
            if button_index < len(_BUTTONS):
                buttons |= Button[_BUTTONS[button_index]]
            button_index += 1
        elif item.kind == "button":
            button_index += 1
    if hat is not None and hat <= 7:
        buttons |= _hat_buttons(hat)
    left = (axes.get(0x30, 0.0), axes.get(0x31, 0.0))
    right = (axes.get(0x32, axes.get(0x33, 0.0)), axes.get(0x35, axes.get(0x34, 0.0)))
    if not axes and not buttons:
        return None
    return HidSample("generic", "pro", int(buttons), left, right, None, None)


def heuristic_sample(data: bytes):
    """No descriptor: first mid-range bytes are sticks, the rest are buttons."""

    from joycon2link.input.hid_parse import HidSample

    if len(data) < 4:
        return None
    start = 1 if data[0] < 0x10 and len(data) > 6 else 0
    body = data[start:]
    axes: list[int] = []
    index = 0
    while index < len(body) and len(axes) < 4 and 1 <= body[index] <= 254:
        axes.append(body[index])
        index += 1
    if len(axes) < 2:
        return None

    def axis(value: int, invert: bool = False) -> float:
        scaled = (value - 128) / 127.0
        if invert:
            scaled = -scaled
        return max(-1.0, min(1.0, scaled))

    left = (axis(axes[0]), axis(axes[1], True))
    right = (0.0, 0.0)
    if len(axes) >= 4:
        right = (axis(axes[2]), axis(axes[3], True))
    buttons = Button(0)
    names: list[str] = []
    for byte in body[len(axes) : len(axes) + 3]:
        if byte <= 8:
            buttons |= _hat_buttons(byte)
            continue
        for bit in range(8):
            names.append("on" if byte & (1 << bit) else "off")
    for name, flag in zip(names, _BUTTONS):
        if name == "on":
            buttons |= Button[flag]
    return HidSample("generic", "pro", int(buttons), left, right, None, None)


def _hat_buttons(hat: int) -> Button:
    buttons = Button(0)
    if hat in {7, 0, 1}:
        buttons |= Button.UP
    if hat in {1, 2, 3}:
        buttons |= Button.RIGHT
    if hat in {3, 4, 5}:
        buttons |= Button.DOWN
    if hat in {5, 6, 7}:
        buttons |= Button.LEFT
    return buttons
