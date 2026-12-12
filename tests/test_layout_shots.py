"""Offscreen renders of the controller cards at the sizes that failed on hardware."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.protocol.ids import Model
from joycon2link.ui.gui import MainWindow
from joycon2link.ui.pad_art import PadCanvas

SHOTS = (
    (960, 640, "layout-960x640.png"),
    (1280, 800, "layout-1280x800.png"),
    (1920, 1040, "layout-1920x1040.png"),
)


def _window():
    app = QApplication.instance() or QApplication([])
    hub = Hub(AppConfig())
    hub.dsu_endpoint = "127.0.0.1:26760"
    hub.attach(
        "aa:bb:cc:dd:ee:02",
        Model.LEFT,
        interval_ms=7.5,
        latency=0,
        supervision_ms=2000,
        dle_tx_octets=251,
        mtu=247,
    )
    hub.attach(
        "aa:bb:cc:dd:ee:01",
        Model.RIGHT,
        interval_ms=7.5,
        latency=0,
        supervision_ms=2000,
        dle_tx_octets=251,
        mtu=247,
    )
    body = bytearray(64)
    body[0:4] = (1).to_bytes(4, "little")
    hub.on_report("aa:bb:cc:dd:ee:02", bytes(body), host_time=0.0)
    hub.on_report("aa:bb:cc:dd:ee:01", bytes(body), host_time=0.01)
    hub.on_hid_sample(
        "0e6f:0186:30317d80ab45",
        model=Model.PRO,
        kind="generic",
        buttons=0,
        left=(0.0, 0.0),
        right=(0.0, 0.0),
        motion=None,
        battery_mv=None,
        path="pdp",
        vendor=0x0E6F,
        product=0x0186,
        product_name="Lic Pro Controller",
    )
    window = MainWindow(hub, __import__("threading").Event())
    return app, window


def _overlaps(root: QWidget) -> list[str]:
    found: list[str] = []

    def walk(widget: QWidget) -> None:
        children = [
            child
            for child in widget.children()
            if isinstance(child, QWidget) and not child.isHidden() and child.width() > 8 and child.height() > 8
        ]
        boxes: list[tuple[QWidget, QRect]] = []
        for child in children:
            rect = child.geometry().adjusted(3, 3, -3, -3)
            if rect.width() < 4 or rect.height() < 4:
                continue
            for other, other_rect in boxes:
                if rect.intersects(other_rect):
                    found.append(f"{child.objectName() or child.metaObject().className()} overlaps {other.objectName() or other.metaObject().className()}")
            boxes.append((child, rect))
            walk(child)

    walk(root)
    return found


def test_cards_keep_their_aspect_at_three_window_sizes(tmp_path):
    app, window = _window()
    art = tmp_path
    os.makedirs("/opt/cursor/artifacts", exist_ok=True)
    try:
        window.show()
        for width, height, name in SHOTS:
            window.resize(width, height)
            app.processEvents()
            window._sync_cards(window.hub.snapshot().controllers)
            app.processEvents()
            overlaps = _overlaps(window.card_host)
            assert overlaps == [], overlaps
            canvases = window.findChildren(PadCanvas)
            assert len(canvases) >= 3
            for canvas in canvases:
                assert canvas.height() >= 160
                assert canvas.height() <= 260
                ratio = canvas.width() / canvas.height()
                design = canvas.design_ratio
                assert abs(ratio - design) / design < 0.05, (canvas.kind, ratio, design)
            image = window.grab()
            image.save(str(art / name))
            image.save(f"/opt/cursor/artifacts/{name}")
        assert window.card_host.maximumWidth() == 1100
        assert window.pair_card is not None
    finally:
        window.shutdown()
