"""Original controller silhouettes drawn with QPainter.

These are geometric stand-ins so a live report can be seen on the right
shape. They are not Nintendo or Sony artwork, and they are not copied from
an emulator.
"""

from __future__ import annotations

import time

from joycon2link.ui.view_model import (
    IDENTITY,
    ViewState,
    drawing_kind,
    rotate_vec,
    step_attitude,
    view_state,
)

try:
    from PySide6.QtCore import QPointF, QRectF, QSize, Qt
    from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import QSizePolicy, QWidget
except ImportError as exc:  # pragma: no cover
    raise ImportError("PySide6 is required for the controller drawings.") from exc


BODY = QColor("#3a4050")
EDGE = QColor("#d7dbe6")
WELL = QColor("#171b24")
INK = QColor("#d5d9e2")
DIM = QColor("#8b93a7")
HOT = QColor("#7ee0c6")
RING = QColor("#6a7388")
SHELL_TOP = QColor("#454d61")
SHELL_BOTTOM = QColor("#2b3140")
RAIL = QColor("#252a36")
RAIL_LIT = QColor("#6e768c")
DEBOSS = QColor("#1c212b")


# Logical canvases. The widget is a uniform scale of these, never a stretch.
# Joy-Con 2 is 100×250 (1:2.5). A pro body is 310×200 (1.55:1).
_DESIGN = {
    "joycon2-l": (100, 250),
    "joycon2-r": (100, 250),
    "joycon1-l": (100, 220),
    "joycon1-r": (100, 220),
    "pro": (310, 200),
    "ds4": (320, 200),
    "dualsense": (330, 200),
    "generic": (300, 190),
}


def design_pixels(kind: str, sideways: bool, height: int | None = None) -> tuple[int, int]:
    """A size in pixels at the controller's own aspect, so nothing is squashed."""

    logical_w, logical_h = _DESIGN.get(kind, _DESIGN["generic"])
    if sideways and kind.startswith("joycon"):
        logical_w, logical_h = logical_h, logical_w
    if height is None:
        height = 220 if logical_h >= logical_w else 170
    width = max(1, int(round(height * logical_w / logical_h)))
    return width, height


class PadCanvas(QWidget):
    """One controller drawing. The widget size is the design aspect, so a
    maximized window cannot squash it into a bar."""

    def __init__(self, compact: bool = False) -> None:
        super().__init__()
        self.compact = compact
        self.kind = "generic"
        self.sideways = False
        self.state = view_state({})
        self.quat = IDENTITY
        self._gyro = (0.0, 0.0, 0.0)
        self._accel = None
        self._last = None
        self.active = True
        self._apply_size()

    @property
    def design_ratio(self) -> float:
        width, height = _DESIGN.get(self.kind, _DESIGN["generic"])
        if self.sideways and self.kind.startswith("joycon"):
            width, height = height, width
        return width / height

    def _limits(self) -> tuple[tuple[int, int], tuple[int, int]]:
        """Smallest and largest the drawing may be, along its longer side."""

        ratio = self.design_ratio
        if ratio >= 1.0:
            small = design_pixels(self.kind, self.sideways, height=max(1, int(round(160 / ratio))))
            big = design_pixels(self.kind, self.sideways, height=max(1, int(round(340 / ratio))))
        else:
            small = design_pixels(self.kind, self.sideways, height=160)
            big = design_pixels(self.kind, self.sideways, height=260)
        return small, big

    def _floor(self) -> tuple[int, int]:
        return self._limits()[0]

    def _apply_size(self) -> None:
        """The widget is always the drawing's own aspect, never a stretched box."""

        small, big = self._limits()
        self.setMinimumSize(*small)
        self.setMaximumSize(*big)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        slot = self.parentWidget()
        if isinstance(slot, PadSlot):
            slot.fit()
        else:
            self.resize(*design_pixels(self.kind, self.sideways))

    def sizeHint(self):  # noqa: N802
        return QSize(*design_pixels(self.kind, self.sideways))

    def minimumSizeHint(self):  # noqa: N802
        return QSize(*self._floor())

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return max(1, int(round(width / max(0.01, self.design_ratio))))

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def set_sample(self, info: dict) -> None:
        self.kind = drawing_kind(info)
        self.sideways = bool(info.get("mode") == "sideways" and str(info.get("model") or "") in {"left", "right"})
        self.state = view_state(info)
        motion = info.get("motion") or {}
        self._gyro = (
            float(motion.get("pitch") or 0.0),
            float(motion.get("yaw") or 0.0),
            float(motion.get("roll") or 0.0),
        )
        accel = motion.get("accel")
        self._accel = tuple(float(part) for part in accel) if accel else None
        self._apply_size()
        if self.active:
            self.update()

    def set_active(self, active: bool) -> None:
        self.active = active
        self.setUpdatesEnabled(active)
        if not active:
            self._last = None

    def reset_attitude(self) -> None:
        self.quat = IDENTITY
        self._last = None
        if self.active:
            self.update()

    def tick(self, now: float | None = None) -> None:
        if not self.active:
            return
        moment = time.monotonic() if now is None else now
        if self._last is None:
            self._last = moment
            return
        dt = moment - self._last
        self._last = moment
        self.quat = step_attitude(self.quat, self._gyro, self._accel, dt)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        logical_w, logical_h = _DESIGN.get(self.kind, _DESIGN["generic"])
        sideways = self.sideways and self.kind.startswith("joycon")
        if sideways:
            logical_w, logical_h = logical_h, logical_w
        scale = min(self.width() / logical_w, self.height() / logical_h)
        painter.translate(
            (self.width() - logical_w * scale) / 2,
            (self.height() - logical_h * scale) / 2,
        )
        painter.scale(scale, scale)
        if sideways:
            painter.translate(logical_w, 0)
            painter.rotate(90)
            logical_w, logical_h = logical_h, logical_w
        rect = QRectF(0, 0, logical_w, logical_h)
        if self.kind.startswith("joycon"):
            _paint_joycon(painter, rect, self.kind, self.state, self._gyro)
        elif self.kind == "ds4":
            _paint_ds4(painter, rect, self.state, dualsense=False)
        elif self.kind == "dualsense":
            _paint_ds4(painter, rect, self.state, dualsense=True)
        elif self.kind == "pro":
            _paint_pro(painter, rect, self.state)
        else:
            _paint_generic(painter, rect, self.state)
        painter.end()


class PadSlot(QWidget):
    """Holds a PadCanvas at its own aspect inside whatever room the card has.

    A card that gets short hands its pad less height, and the pad keeps its
    proportions all the way down; a card with room to spare never stretches
    the drawing past the size it was drawn at.
    """

    def __init__(self, canvas: "PadCanvas") -> None:
        super().__init__()
        self.canvas = canvas
        canvas.setParent(self)
        self.setMinimumSize(canvas.minimumSize())
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.fit()

    def fit(self) -> None:
        """Largest size at the drawing's aspect that fits, clamped to its limits."""

        box = self.rect()
        if box.width() <= 0 or box.height() <= 0:
            return
        small = self.canvas._limits()[0]
        big = self.canvas._limits()[1]
        ratio = max(0.01, self.canvas.design_ratio)
        width = min(box.width(), max(1, int(round(box.height() * ratio))))
        width = max(small[0], min(big[0], width))
        height = max(1, int(round(width / ratio)))
        height = max(small[1], min(big[1], height))
        width = max(small[0], min(big[0], int(round(height * ratio))))
        self.canvas.setGeometry(
            (self.width() - width) // 2,
            (self.height() - height) // 2,
            width,
            height,
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit()

    def sizeHint(self):  # noqa: N802
        return self.canvas.sizeHint()

    def minimumSizeHint(self):  # noqa: N802
        return self.canvas.minimumSizeHint()


class MotionBox(QWidget):
    """Fixed-size orientation cube. It does not scale with the controller body."""

    def __init__(self) -> None:
        super().__init__()
        self.quat = IDENTITY
        self.setFixedSize(140, 140)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSizeHint(self):  # noqa: N802
        return self.minimumSize()

    def set_quat(self, quat) -> None:
        self.quat = quat
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _paint_box(painter, QRectF(8, 8, 124, 124), self.quat, tall=True)
        painter.end()


def _stroke(painter: QPainter, path: QPainterPath, fill: QColor = BODY) -> None:
    painter.fillPath(path, fill)
    painter.setPen(QPen(EDGE, 1.5))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)


def _pt(rect: QRectF, px: float, py: float) -> QPointF:
    return QPointF(rect.left() + rect.width() * px, rect.top() + rect.height() * py)


def _xy(rect: QRectF, px: float, py: float) -> tuple[float, float]:
    return rect.left() + rect.width() * px, rect.top() + rect.height() * py


def _body_rect(kind: str) -> QRectF:
    width, height = _DESIGN.get(kind, _DESIGN["generic"])
    if kind.startswith("joycon"):
        return QRectF(6, 24, width - 12, height - 36)
    if kind == "pro":
        return QRectF(4, 8, width - 8, height - 18)
    if kind in ("ds4", "dualsense"):
        return QRectF(6, 14, width - 12, height - 26)
    return QRectF(8, 16, width - 90, height - 28)


def _rounded_outline(rect: QRectF, tl: float, tr: float, br: float, bl: float) -> QPainterPath:
    """A rectangle with a different radius at each corner, drawn clockwise."""

    path = QPainterPath()
    if not (tl or tr or br or bl):
        path.addRect(rect)
        return path
    path.moveTo(rect.left() + tl, rect.top())
    path.lineTo(rect.right() - tr, rect.top())
    if tr:
        path.arcTo(QRectF(rect.right() - 2 * tr, rect.top(), 2 * tr, 2 * tr), 90.0, -90.0)
    path.lineTo(rect.right(), rect.bottom() - br)
    if br:
        path.arcTo(QRectF(rect.right() - 2 * br, rect.bottom() - 2 * br, 2 * br, 2 * br), 0.0, -90.0)
    path.lineTo(rect.left() + bl, rect.bottom())
    if bl:
        path.arcTo(QRectF(rect.left(), rect.bottom() - 2 * bl, 2 * bl, 2 * bl), 270.0, -90.0)
    path.lineTo(rect.left(), rect.top() + tl)
    if tl:
        path.arcTo(QRectF(rect.left(), rect.top(), 2 * tl, 2 * tl), 180.0, -90.0)
    path.closeSubpath()
    return path


def _joycon_outline(rect: QRectF, left: bool, second: bool) -> QPainterPath:
    """Straight rail edge on the inner side, softly rounded outer shell.

    Real Joy-Con corners are not equal: the outer shoulder is the tightest,
    the outer bottom the loosest, and the rail end is almost square because
    the rail is a machined metal bar.
    """

    outer = rect.width() * (0.31 if second else 0.26)
    bottom = rect.width() * (0.35 if second else 0.30)
    inner = rect.width() * (0.16 if second else 0.10)
    if left:
        return _rounded_outline(rect, outer, inner, inner, bottom)
    return _rounded_outline(rect, inner, outer, bottom, inner)


def _pro_outline(rect: QRectF) -> QPainterPath:
    """One continuous body: shoulder bumps, tapered grips, curved bottom."""

    path = QPainterPath()
    path.moveTo(_pt(rect, 0.20, 0.16))
    path.cubicTo(_pt(rect, 0.12, 0.08), _pt(rect, 0.06, 0.10), _pt(rect, 0.05, 0.20))
    path.cubicTo(_pt(rect, 0.02, 0.34), _pt(rect, 0.00, 0.52), _pt(rect, 0.08, 0.74))
    path.cubicTo(_pt(rect, 0.14, 0.96), _pt(rect, 0.26, 1.02), _pt(rect, 0.34, 0.86))
    path.cubicTo(_pt(rect, 0.40, 0.74), _pt(rect, 0.44, 0.66), _pt(rect, 0.50, 0.62))
    path.cubicTo(_pt(rect, 0.56, 0.66), _pt(rect, 0.60, 0.74), _pt(rect, 0.66, 0.86))
    path.cubicTo(_pt(rect, 0.74, 1.02), _pt(rect, 0.86, 0.96), _pt(rect, 0.92, 0.74))
    path.cubicTo(_pt(rect, 1.00, 0.52), _pt(rect, 0.98, 0.34), _pt(rect, 0.95, 0.20))
    path.cubicTo(_pt(rect, 0.94, 0.10), _pt(rect, 0.88, 0.08), _pt(rect, 0.80, 0.16))
    path.cubicTo(_pt(rect, 0.70, 0.24), _pt(rect, 0.58, 0.22), _pt(rect, 0.50, 0.18))
    path.cubicTo(_pt(rect, 0.42, 0.22), _pt(rect, 0.30, 0.24), _pt(rect, 0.20, 0.16))
    path.closeSubpath()
    return path


def _ds4_outline(rect: QRectF, *, dualsense: bool) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(_pt(rect, 0.18, 0.16))
    path.cubicTo(_pt(rect, 0.08, 0.10), _pt(rect, 0.02, 0.22), _pt(rect, 0.04, 0.40))
    path.cubicTo(_pt(rect, 0.00, 0.62), _pt(rect, 0.08, 0.98), _pt(rect, 0.28, 0.94))
    path.cubicTo(_pt(rect, 0.40, 0.78), _pt(rect, 0.46, 0.70), _pt(rect, 0.50, 0.68))
    path.cubicTo(_pt(rect, 0.54, 0.70), _pt(rect, 0.60, 0.78), _pt(rect, 0.72, 0.94))
    path.cubicTo(_pt(rect, 0.92, 0.98), _pt(rect, 1.00, 0.62), _pt(rect, 0.96, 0.40))
    path.cubicTo(_pt(rect, 0.98, 0.22), _pt(rect, 0.92, 0.10), _pt(rect, 0.82, 0.16))
    dip = 0.20 if dualsense else 0.18
    path.cubicTo(_pt(rect, 0.70, dip), _pt(rect, 0.30, dip), _pt(rect, 0.18, 0.16))
    path.closeSubpath()
    return path


def outline_for(kind: str) -> QPainterPath:
    """The silhouette a drawing kind uses, in its own design pixels."""

    body = _body_rect(kind)
    if kind.startswith("joycon"):
        return _joycon_outline(body, kind.endswith("-l"), kind.startswith("joycon2"))
    if kind == "pro":
        return _pro_outline(body)
    if kind in ("ds4", "dualsense"):
        return _ds4_outline(body, dualsense=kind == "dualsense")
    return _generic_outline(body)


def _joycon_rail(body: QRectF, left: bool, second: bool) -> QRectF:
    """The metal bar on the inner side, with its two slide buttons on it."""

    width = max(7.0, body.width() * 0.11)
    inset = max(1.0, body.width() * 0.015)
    top = body.top() + body.height() * (0.05 if second else 0.10)
    height = body.height() * (0.90 if second else 0.80)
    x = body.right() - width - inset if left else body.left() + inset
    return QRectF(x, top, width, height)


def control_anchors(kind: str) -> dict[str, tuple[float, float]]:
    """Centres of the buttons, sticks and pads, so a test can keep them inside."""

    body = _body_rect(kind)
    left = kind.endswith("-l")
    second = kind.startswith("joycon2")
    if kind == "pro":
        return {
            "left_stick": _xy(body, 0.30, 0.34),
            "dpad": _xy(body, 0.24, 0.62),
            "right_stick": _xy(body, 0.70, 0.64),
            "face": _xy(body, 0.76, 0.36),
            "minus": _xy(body, 0.45, 0.30),
            "plus": _xy(body, 0.55, 0.30),
            "capture": _xy(body, 0.45, 0.40),
            "home": _xy(body, 0.55, 0.40),
        }
    if kind.startswith("joycon"):
        cx = _xy(body, 0.42 if left else 0.58, 0.5)[0]
        rail = _joycon_rail(body, left, second)
        anchors = {
            "stick": (cx, body.top() + body.height() * (0.34 if left else 0.64)),
            "cluster": (cx, body.top() + body.height() * (0.64 if left else 0.32)),
            "sl": (rail.center().x(), rail.top() + 16),
            "sr": (rail.center().x(), rail.bottom() - 16),
        }
        if left:
            anchors["minus"] = (cx - 14, body.top() + 22)
            anchors["capture"] = (cx + 2, body.bottom() - 20)
        else:
            anchors["plus"] = (cx + 12, body.top() + 22)
            anchors["home"] = (cx - 4, body.bottom() - 20)
            if second:
                anchors["chat"] = (cx + 14, body.bottom() - 20)
        return anchors
    if kind in ("ds4", "dualsense"):
        return {
            "pad": _xy(body, 0.50, 0.30),
            "dpad": _xy(body, 0.22, 0.58),
            "left_stick": _xy(body, 0.36, 0.72),
            "right_stick": _xy(body, 0.64, 0.72),
            "glyphs": _xy(body, 0.78, 0.52),
            "home": _xy(body, 0.50, 0.62),
            "minus": _xy(body, 0.42, 0.46),
            "plus": _xy(body, 0.58, 0.46),
        }
    return {
        "dpad": _xy(body, 0.24, 0.50),
        "left_stick": _xy(body, 0.42, 0.58),
        "right_stick": _xy(body, 0.58, 0.58),
        "face": _xy(body, 0.78, 0.50),
    }


def _shell(painter: QPainter, path: QPainterPath, rect: QRectF, left: bool) -> None:
    """Matte plastic: a soft top-lit gradient inside a thin rim."""

    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, SHELL_TOP)
    gradient.setColorAt(0.55, BODY)
    gradient.setColorAt(1.0, SHELL_BOTTOM)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.fillPath(path, gradient)
    painter.setPen(QPen(QColor(255, 255, 255, 46), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.setPen(QPen(EDGE, 1.4))
    painter.drawPath(path)


def _paint_joycon(
    painter: QPainter,
    rect: QRectF,
    kind: str,
    state: ViewState,
    gyro: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> None:
    left = kind.endswith("-l")
    second = kind.startswith("joycon2")
    body = _body_rect(kind)
    _shell(painter, _joycon_outline(body, left, second), body, left)

    rail = _joycon_rail(body, left, second)
    painter.setPen(QPen(RAIL_LIT, 1.0))
    painter.setBrush(RAIL)
    painter.drawRoundedRect(rail, 2.5, 2.5)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 28))
    painter.drawRoundedRect(
        QRectF(rail.left() + 1.5, rail.top() + 3, 1.5, rail.height() - 6), 0.75, 0.75
    )
    for y in (rail.top() + rail.height() * 0.32, rail.bottom() - rail.height() * 0.32):
        painter.setPen(QPen(QColor(255, 255, 255, 40), 1.0))
        painter.setBrush(DEBOSS)
        painter.drawEllipse(QPointF(rail.center().x(), y), 1.6, 1.6)

    spots = control_anchors(kind)
    if second:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 26))
        painter.drawRoundedRect(
            QRectF(
                body.left() + body.width() * (0.60 if left else 0.36),
                body.top() + body.height() * 0.02,
                2.0,
                body.height() * 0.96,
            ),
            1.0,
            1.0,
        )

    if left:
        _stick(painter, *spots["stick"], body.width() * 0.20, state.left, state.deadzone)
        _round_arrows(painter, *spots["cluster"], body.width() * 0.15, state)
        _button(painter, *spots["minus"], body.width() * 0.07, "MINUS" in state.pressed, "−")
        _mark_button(painter, *spots["capture"], body.width() * 0.055, "CAPTURE" in state.pressed, "capture")
        for name, key in (("sl", "SL_L"), ("sr", "SR_L")):
            _rail_button(painter, *spots[name], rail, key in state.pressed)
    else:
        _face(painter, *spots["cluster"], body.width() * 0.15, state, labels=True)
        _stick(painter, *spots["stick"], body.width() * 0.20, state.right, state.deadzone)
        _button(painter, *spots["plus"], body.width() * 0.07, "PLUS" in state.pressed, "+")
        _mark_button(painter, *spots["home"], body.width() * 0.06, "HOME" in state.pressed, "home")
        if second:
            _mark_button(painter, *spots["chat"], body.width() * 0.05, "CHAT" in state.pressed, "chat")
        for name, key in (("sl", "SL_R"), ("sr", "SR_R")):
            _rail_button(painter, *spots[name], rail, key in state.pressed)

    _joycon_shoulders(painter, body, state, left)
    _motion_pip(painter, body.center().x(), body.bottom() - 5, gyro)


def _paint_pro(
    painter: QPainter,
    rect: QRectF,
    state: ViewState,
) -> None:
    body = _body_rect("pro")
    _stroke(painter, _pro_outline(body))
    spots = control_anchors("pro")
    _shoulder_pills(painter, body, state, left=True, both=True)
    _stick(painter, *spots["left_stick"], 15, state.left, state.deadzone)
    _dpad_cross(painter, *spots["dpad"], 12, state)
    _stick(painter, *spots["right_stick"], 15, state.right, state.deadzone)
    _face(painter, *spots["face"], 13, state, labels=True)
    _button(painter, *spots["minus"], 5.5, "MINUS" in state.pressed, "−")
    _button(painter, *spots["plus"], 5.5, "PLUS" in state.pressed, "+")
    _button(painter, *spots["capture"], 5.5, "CAPTURE" in state.pressed, "●")
    _button(painter, *spots["home"], 6, "HOME" in state.pressed, "⌂")
    _caption(painter, rect, "Pro")


def _paint_ds4(painter: QPainter, rect: QRectF, state: ViewState, *, dualsense: bool) -> None:
    kind = "dualsense" if dualsense else "ds4"
    body = _body_rect(kind)
    _stroke(painter, _ds4_outline(body, dualsense=dualsense))
    spots = control_anchors(kind)
    bar = QRectF(
        body.center().x() - body.width() * 0.16,
        body.top() + body.height() * 0.155,
        body.width() * 0.32,
        4,
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(*state.lightbar))
    painter.drawRoundedRect(bar, 2, 2)
    pad = QRectF(
        body.center().x() - body.width() * 0.16,
        body.top() + body.height() * 0.24,
        body.width() * 0.32,
        body.height() * 0.22,
    )
    _round(painter, pad, 6, QColor("#222836"), EDGE)
    for point in state.touches:
        dot = QPointF(pad.left() + point[0] * pad.width(), pad.top() + point[1] * pad.height())
        painter.setBrush(HOT)
        painter.drawEllipse(dot, 3.5, 3.5)
    if "CAPTURE" in state.pressed or "MINUS" in state.pressed:
        painter.setPen(QPen(HOT, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(pad.adjusted(1, 1, -1, -1), 5, 5)
    _shoulder_pills(painter, body, state, left=True, both=True)
    _dpad_cross(painter, *spots["dpad"], 11, state)
    _stick(painter, *spots["left_stick"], 13, state.left, state.deadzone)
    _stick(painter, *spots["right_stick"], 13, state.right, state.deadzone)
    _glyphs(painter, *spots["glyphs"], 12, state)
    _button(painter, *spots["minus"], 5, "MINUS" in state.pressed, "−")
    _button(painter, *spots["plus"], 5, "PLUS" in state.pressed, "+")
    _button(painter, *spots["home"], 6, "HOME" in state.pressed, "⌂")
    _caption(painter, rect, "DualSense" if dualsense else "DS4")


def _generic_outline(body: QRectF) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(body, 22, 22)
    return path


def _paint_generic(painter: QPainter, rect: QRectF, state: ViewState) -> None:
    body = _body_rect("generic")
    _stroke(painter, _generic_outline(body))
    spots = control_anchors("generic")
    _shoulder_pills(painter, body, state, left=True, both=True)
    _dpad_cross(painter, *spots["dpad"], 11, state)
    _stick(painter, *spots["left_stick"], 15, state.left, state.deadzone)
    _stick(painter, *spots["right_stick"], 15, state.right, state.deadzone)
    _face(painter, *spots["face"], 13, state, labels=True)
    _caption(painter, rect, "Gamepad")


def _shoulders(painter: QPainter, body: QRectF, state: ViewState) -> None:
    width = body.width() * 0.28
    y = body.top() - 8
    for x, digital, analog in (
        (body.left() + 6, "L" in state.pressed, state.trigger_l),
        (body.right() - width - 6, "R" in state.pressed, state.trigger_r),
    ):
        bumper = QRectF(x, y, width, 7)
        _round(painter, bumper, 3, HOT if digital else QColor("#3a4154"), EDGE)
        trigger = QRectF(x + 4, y - 8, width - 8, 6)
        painter.setPen(QPen(EDGE, 1))
        painter.setBrush(QColor("#1a1e28"))
        painter.drawRoundedRect(trigger, 2, 2)
        if analog > 0:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(HOT)
            painter.drawRoundedRect(QRectF(trigger.left(), trigger.top(), trigger.width() * analog, trigger.height()), 2, 2)


def _stick(painter: QPainter, cx: float, cy: float, radius: float, stick, deadzone: float) -> None:
    """A well sunk into the shell, a rubber cap, and the travel dot on it."""

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(DEBOSS)
    painter.drawEllipse(QPointF(cx, cy), radius, radius)
    painter.setPen(QPen(QColor(0, 0, 0, 120), 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QPointF(cx, cy), radius, radius)
    cap = radius * 0.74
    gradient = QLinearGradient(QPointF(cx - cap, cy - cap), QPointF(cx + cap, cy + cap))
    gradient.setColorAt(0.0, QColor("#5a6376"))
    gradient.setColorAt(0.5, QColor("#3d4557"))
    gradient.setColorAt(1.0, QColor("#242a37"))
    painter.setPen(QPen(QColor(0, 0, 0, 110), 1.0))
    painter.setBrush(gradient)
    painter.drawEllipse(QPointF(cx, cy), cap, cap)
    painter.setPen(QPen(QColor(255, 255, 255, 60), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawArc(
        QRectF(cx - cap * 0.86, cy - cap * 0.86, cap * 1.72, cap * 1.72),
        int(40 * 16),
        int(100 * 16),
    )
    dot_cap = radius * 0.28
    holder = QRectF(cx - dot_cap, cy - dot_cap, dot_cap * 2, dot_cap * 2)
    ring = max(1.5, radius * deadzone)
    painter.setPen(QPen(RING, 1.0))
    painter.setBrush(QColor("#2c3342"))
    painter.drawEllipse(QRectF(cx - ring, cy - ring, ring * 2, ring * 2))
    x = cx + float(getattr(stick, "x", 0.0)) * (radius - cap * 0.6 - 1.0)
    y = cy - float(getattr(stick, "y", 0.0)) * (radius - cap * 0.6 - 1.0)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(HOT)
    painter.drawEllipse(QPointF(x, y), max(1.8, radius * 0.11), max(1.8, radius * 0.11))
    color = DIM if stick.in_deadzone else INK
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawEllipse(QPointF(cx + stick.x * (radius - 4), cy - stick.y * (radius - 4)), 4.5, 4.5)


def _dpad(painter: QPainter, cx: float, cy: float, radius: float, state: ViewState) -> None:
    for name, dx, dy in (("UP", 0, -1), ("DOWN", 0, 1), ("LEFT", -1, 0), ("RIGHT", 1, 0)):
        _button(painter, cx + dx * radius, cy + dy * radius, 5.5, name in state.pressed)


def _face(painter: QPainter, cx: float, cy: float, radius: float, state: ViewState, labels: bool = False) -> None:
    _button(painter, cx, cy - radius, 6, "X" in state.pressed, "X" if labels else "")
    _button(painter, cx + radius, cy, 6, "A" in state.pressed, "A" if labels else "")
    _button(painter, cx, cy + radius, 6, "B" in state.pressed, "B" if labels else "")
    _button(painter, cx - radius, cy, 6, "Y" in state.pressed, "Y" if labels else "")


def _glyphs(painter: QPainter, cx: float, cy: float, radius: float, state: ViewState) -> None:
    _mark(painter, cx, cy - radius, "X" in state.pressed, "triangle")
    _mark(painter, cx + radius, cy, "B" in state.pressed, "circle")
    _mark(painter, cx, cy + radius, "A" in state.pressed, "cross")
    _mark(painter, cx - radius, cy, "Y" in state.pressed, "square")


def _mark(painter: QPainter, cx: float, cy: float, down: bool, shape: str) -> None:
    color = HOT if down else INK
    painter.setPen(QPen(color, 1.4))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if shape == "circle":
        painter.drawEllipse(QPointF(cx, cy), 5, 5)
    elif shape == "square":
        painter.drawRect(QRectF(cx - 4, cy - 4, 8, 8))
    elif shape == "cross":
        painter.drawLine(QPointF(cx - 4, cy - 4), QPointF(cx + 4, cy + 4))
        painter.drawLine(QPointF(cx - 4, cy + 4), QPointF(cx + 4, cy - 4))
    else:
        painter.drawLine(QPointF(cx, cy - 5), QPointF(cx + 5, cy + 4))
        painter.drawLine(QPointF(cx + 5, cy + 4), QPointF(cx - 5, cy + 4))
        painter.drawLine(QPointF(cx - 5, cy + 4), QPointF(cx, cy - 5))


def _button(painter: QPainter, cx: float, cy: float, radius: float, down: bool, label: str = "") -> None:
    painter.setPen(QPen(HOT if down else EDGE, 1.2))
    painter.setBrush(HOT if down else QColor("#232838"))
    painter.drawEllipse(QPointF(cx, cy), radius, radius)
    if not label:
        return
    painter.setPen(QColor("#10141c") if down else INK)
    font = painter.font()
    font.setPixelSize(max(6, int(radius * 1.15)))
    painter.setFont(font)
    painter.drawText(
        QRectF(cx - radius, cy - radius, radius * 2, radius * 2),
        int(Qt.AlignmentFlag.AlignCenter),
        label,
    )


def _round_arrows(painter: QPainter, cx: float, cy: float, radius: float, state: ViewState) -> None:
    for name, label, dx, dy in (
        ("UP", "↑", 0, -1),
        ("DOWN", "↓", 0, 1),
        ("LEFT", "←", -1, 0),
        ("RIGHT", "→", 1, 0),
    ):
        _button(painter, cx + dx * radius, cy + dy * radius, 5.5, name in state.pressed, label)


def _dpad_cross(painter: QPainter, cx: float, cy: float, radius: float, state: ViewState) -> None:
    thick = max(6.0, radius * 0.55)
    path = QPainterPath()
    path.addRoundedRect(QRectF(cx - thick / 2, cy - radius, thick, radius * 2), 2, 2)
    path.addRoundedRect(QRectF(cx - radius, cy - thick / 2, radius * 2, thick), 2, 2)
    painter.fillPath(path, QColor("#232838"))
    painter.setPen(QPen(EDGE, 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(HOT)
    if "UP" in state.pressed:
        painter.drawEllipse(QPointF(cx, cy - radius * 0.55), 3, 3)
    if "DOWN" in state.pressed:
        painter.drawEllipse(QPointF(cx, cy + radius * 0.55), 3, 3)
    if "LEFT" in state.pressed:
        painter.drawEllipse(QPointF(cx - radius * 0.55, cy), 3, 3)
    if "RIGHT" in state.pressed:
        painter.drawEllipse(QPointF(cx + radius * 0.55, cy), 3, 3)


def _rail_button(painter: QPainter, cx: float, cy: float, rail: QRectF, down: bool) -> None:
    """SL and SR are thin bars set into the rail, not round buttons."""

    pill = QRectF(cx - rail.width() * 0.30, cy - rail.height() * 0.055, rail.width() * 0.60, rail.height() * 0.11)
    painter.setPen(QPen(QColor(0, 0, 0, 130), 1.0))
    painter.setBrush(HOT if down else QColor("#3b4354"))
    painter.drawRoundedRect(pill, 1.5, 1.5)
    painter.setPen(QPen(QColor(255, 255, 255, 40), 0.8))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(pill, 1.5, 1.5)


def _mark_button(painter: QPainter, cx: float, cy: float, radius: float, down: bool, shape: str) -> None:
    """Little system buttons: capture square, home house, chat bubble."""

    painter.setPen(QPen(HOT if down else EDGE, 1.1))
    painter.setBrush(HOT if down else QColor("#232838"))
    painter.drawEllipse(QPointF(cx, cy), radius, radius)
    ink = QColor("#10141c") if down else INK
    painter.setPen(QPen(ink, 0.9))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    unit = radius * 0.42
    if shape == "capture":
        painter.setBrush(ink)
        painter.drawRoundedRect(QRectF(cx - unit, cy - unit, unit * 2, unit * 2), 0.6, 0.6)
    elif shape == "home":
        path = QPainterPath()
        path.moveTo(cx - unit, cy + unit * 0.15)
        path.lineTo(cx, cy - unit)
        path.lineTo(cx + unit, cy + unit * 0.15)
        path.lineTo(cx + unit * 0.6, cy + unit * 0.15)
        path.lineTo(cx + unit * 0.6, cy + unit)
        path.lineTo(cx - unit * 0.6, cy + unit)
        path.lineTo(cx - unit * 0.6, cy + unit * 0.15)
        path.closeSubpath()
        painter.drawPath(path)
    else:
        painter.drawRoundedRect(QRectF(cx - unit, cy - unit * 0.8, unit * 2, unit * 1.5), unit * 0.5, unit * 0.5)


def _joycon_shoulders(painter: QPainter, body: QRectF, state: ViewState, left: bool) -> None:
    """L or R rides the top edge as a curved bar, ZL/ZR as the strip behind it."""

    digital = ("L" if left else "R") in state.pressed
    analog = state.trigger_l if left else state.trigger_r
    start = body.width() * (0.12 if left else 0.10)
    band = QRectF(body.left() + start, body.top() - 5.0, body.width() * 0.74, 6.0)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#20252f"))
    painter.drawRoundedRect(QRectF(band.left() + 1.5, band.top() - 4.0, band.width() - 3.0, 4.0), 1.5, 1.5)
    if analog > 0:
        painter.setBrush(HOT)
        painter.drawRoundedRect(
            QRectF(band.left() + 1.5, band.top() - 4.0, (band.width() - 3.0) * min(1.0, analog), 4.0),
            1.5,
            1.5,
        )
    gradient = QLinearGradient(band.topLeft(), band.bottomLeft())
    gradient.setColorAt(0.0, HOT if digital else QColor("#4b5468"))
    gradient.setColorAt(1.0, HOT if digital else QColor("#2b303d"))
    painter.setPen(QPen(EDGE if digital else QColor(255, 255, 255, 46), 1.0))
    painter.setBrush(gradient)
    painter.drawRoundedRect(band, 3.0, 3.0)


def _shoulder_pills(
    painter: QPainter,
    body: QRectF,
    state: ViewState,
    *,
    left: bool,
    both: bool = False,
) -> None:
    pills: list[tuple[float, str, bool, float]] = []
    if both or left:
        pills.append((body.left() + body.width() * 0.06, "ZL", "ZL" in state.pressed, state.trigger_l))
        pills.append((body.left() + body.width() * 0.18, "L", "L" in state.pressed, 1.0 if "L" in state.pressed else 0.0))
    if both or not left:
        pills.append((body.right() - body.width() * 0.28, "R", "R" in state.pressed, 1.0 if "R" in state.pressed else 0.0))
        pills.append((body.right() - body.width() * 0.16, "ZR", "ZR" in state.pressed, state.trigger_r))
    for x, name, down, analog in pills:
        pill = QRectF(x, body.top() + body.height() * 0.08, 18, 9)
        painter.setPen(QPen(EDGE, 1.0))
        painter.setBrush(HOT if down or analog > 0.2 else QColor("#2a303c"))
        painter.drawRoundedRect(pill, 4, 4)
        if 0 < analog < 1:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(HOT)
            painter.drawRoundedRect(QRectF(pill.left(), pill.bottom() - 2, pill.width() * analog, 2), 1, 1)
        painter.setPen(QColor("#10141c") if down else DIM)
        font = painter.font()
        font.setPixelSize(6)
        painter.setFont(font)
        painter.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), name)


def _motion_pip(painter: QPainter, cx: float, cy: float, gyro: tuple[float, float, float]) -> None:
    active = any(abs(axis) > 2.0 for axis in gyro)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(HOT if active else DIM)
    painter.drawEllipse(QPointF(cx, cy), 2.5, 2.5)


def _round(painter: QPainter, rect: QRectF, radius: float, fill: QColor, edge: QColor) -> None:
    painter.setPen(QPen(edge, 1.3))
    painter.setBrush(fill)
    painter.drawRoundedRect(rect, radius, radius)


def _caption(painter: QPainter, rect: QRectF, text: str) -> None:
    painter.setPen(DIM)
    painter.drawText(QRectF(rect.left(), rect.bottom() - 16, 120, 16), text)


def _paint_box(painter: QPainter, rect: QRectF, quat, *, tall: bool) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#141820"))
    painter.drawRoundedRect(rect, 6, 6)
    hx, hy, hz = (0.28, 0.9, 0.18) if tall else (0.85, 0.42, 0.18)
    corners = []
    for x in (-hx, hx):
        for y in (-hy, hy):
            for z in (-hz, hz):
                corners.append(rotate_vec(quat, (x, y, z)))
    origin = rect.center()

    def project(point):
        return QPointF(origin.x() + (point[0] - point[2] * 0.45) * 28, origin.y() - (point[1] + point[2] * 0.25) * 22)

    edges = (
        (0, 1), (2, 3), (4, 5), (6, 7),
        (0, 2), (1, 3), (4, 6), (5, 7),
        (0, 4), (1, 5), (2, 6), (3, 7),
    )
    # Corner order is x, y, z with x fastest? 
    # loops: x outer? I appended x, then y, then z so index:
    # 0 - - -, 1 - - +, 2 - + -, 3 - + +, 4 + - -, 5 + - +, 6 + + -, 7 + + +
    # That does not match the edge list. Rebuild edges from that order.
    edges = (
        (0, 1), (2, 3), (4, 5), (6, 7),  # z
        (0, 2), (1, 3), (4, 6), (5, 7),  # y
        (0, 4), (1, 5), (2, 6), (3, 7),  # x
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(HOT, 1.3))
    for a, b in edges:
        painter.drawLine(project(corners[a]), project(corners[b]))
