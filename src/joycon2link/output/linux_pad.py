"""Linux virtual controllers via evdev. Independent of the Bluetooth backend."""
import logging
import time

log = logging.getLogger(__name__)
BUTTONS = dict(a=304, b=305, x=307, y=308, l=310, r=311, minus=314, plus=315,
               home=316, stick_l=317, stick_r=318, capture=167)


def events(state):
    for name, code in BUTTONS.items():
        yield 1, code, int(bool(getattr(state, name)))
    for offset, (x, y) in ((0, state.left_stick), (3, state.right_stick)):
        for index, value in enumerate((x, -y)):
            yield 3, offset + index, round(max(-1., min(1., value)) * 32767)
    yield 3, 2, 255 if state.zl else 0
    yield 3, 5, 255 if state.zr else 0
    yield 3, 16, int(state.right) - int(state.left)
    yield 3, 17, int(state.down) - int(state.up)


def create_device():
    from evdev import AbsInfo, UInput
    axes = [(code, AbsInfo(0, -32767, 32767, 0, 0, 0)) for code in (0, 1, 3, 4)]
    axes += [(code, AbsInfo(0, 0, 255, 0, 0, 0)) for code in (2, 5)]
    axes += [(code, AbsInfo(0, -1, 1, 0, 0, 0)) for code in (16, 17)]
    return UInput({1: list(BUTTONS.values()), 3: axes}, name="JoyCon2Link Gamepad",
                  vendor=0x045e, product=0x028e, version=0x0114, bustype=3)


class LinuxPad:
    def __init__(self):
        self.device = None
        self.last = {}
        self.retry = 0.

    def write(self, state):
        if self.device is None and time.monotonic() < self.retry:
            return
        try:
            if self.device is None:
                self.device = create_device()
            dirty = False
            for kind, code, value in events(state):
                if self.last.get((kind, code)) != value:
                    self.device.write(kind, code, value)
                    self.last[kind, code] = value
                    dirty = True
            if dirty:
                self.device.syn()
        except (ImportError, OSError) as exc:
            if not self.retry:
                log.warning("Virtual gamepad unavailable. Check /dev/uinput permissions: %s", exc)
            self.unplug()
            self.retry = time.monotonic() + 10

    def unplug(self):
        if self.device is not None:
            self.device.close()
            self.device = None
        self.last.clear()
