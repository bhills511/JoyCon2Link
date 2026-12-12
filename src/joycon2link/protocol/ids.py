"""Public identifiers for Switch 2 controllers over BLE.

Sources (public reverse engineering, not a Nintendo spec):
- ndeadly/switch2_controller_research bluetooth_interface.md and hid_reports.md
- JoeGeC/joycon2android docs/protocol.md (hardware-measured product IDs and the
  common-report layout this project treats as the default)
"""

from __future__ import annotations

from enum import Enum

NINTENDO_COMPANY_ID = 0x0553
NINTENDO_VENDOR_ID = 0x057E

# Product IDs inside the manufacturer payload. Left/right/GameCube were
# confirmed on hardware by joycon2android; Pro is community RE.
PRODUCT_RIGHT = 0x2066
PRODUCT_LEFT = 0x2067
PRODUCT_PRO = 0x2069
PRODUCT_GAMECUBE = 0x2073

INPUT_SERVICE = "ab7de9be-89fe-49ad-828f-118f09df7fd0"
# Common input report (USB report 0x05, report id omitted on BLE).
CHAR_INPUT = "ab7de9be-89fe-49ad-828f-118f09df7fd2"
# Commands. Write without response. Do not use the lookalike ...7fdf.
CHAR_COMMAND = "649d4ac9-8eb7-4e6c-af44-1ea54fe5f005"
# Console init writes 85 00 here. Best-effort; the connection interval is what
# actually sets the report rate on the common report.
DESC_REPORT_RATE = "679d5510-5a24-4dee-9557-95df80486ecb"
CHAR_VIB_LEFT = "289326cb-a471-485d-a8f4-240c14f18241"
CHAR_VIB_RIGHT = "fa19b0fb-cd1f-46a7-84a1-bbb09e00c149"
CHAR_VIB_PRO = "cc483f51-9258-427d-a939-630c31f72b05"

# Feature mask bits (command 0x0C). 0x04 is the IMU.
FEATURE_BUTTONS = 0x01
FEATURE_STICKS = 0x02
FEATURE_IMU = 0x04
FEATURE_MOUSE = 0x10
FEATURE_RUMBLE = 0x20
FEATURE_MAG = 0x80
FEATURE_ALL = 0xFF

# joycon2android measured scale. 4096 LSB = 1 g, and at rest gravity is 1.00 g.
ACCEL_LSB_PER_G = 4096.0
# ±2000 °/s over a signed 16-bit count. 2000/32767 ≈ 0.061036 °/s per LSB.
GYRO_DPS_PER_LSB = 2000.0 / 32767.0
# Alternate figure published by joycon2cpp ("48000 = 360 °/s"). About 8× smaller.
# Not the default. Set motion.gyro_dps_per_lsb if hardware shows the other scale.
GYRO_DPS_PER_LSB_JOYCON2CPP = 360.0 / 48000.0


class Model(Enum):
    LEFT = "left"
    RIGHT = "right"
    PRO = "pro"
    GAMECUBE = "gamecube"

    @property
    def label(self) -> str:
        return {
            Model.LEFT: "Joy-Con 2 (L)",
            Model.RIGHT: "Joy-Con 2 (R)",
            Model.PRO: "Pro Controller 2",
            Model.GAMECUBE: "NSO GameCube",
        }[self]


def model_from_product(product_id: int) -> Model | None:
    return {
        PRODUCT_LEFT: Model.LEFT,
        PRODUCT_RIGHT: Model.RIGHT,
        PRODUCT_PRO: Model.PRO,
        PRODUCT_GAMECUBE: Model.GAMECUBE,
    }.get(product_id)


def vibration_uuid(model: Model) -> str:
    if model is Model.LEFT:
        return CHAR_VIB_LEFT
    if model is Model.RIGHT:
        return CHAR_VIB_RIGHT
    return CHAR_VIB_PRO
