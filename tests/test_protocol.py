import struct
from pathlib import Path

from joycon2link.protocol.advertise import manufacturer_from_ad, parse_manufacturer
from joycon2link.protocol.commands import assert_no_pairing_write, feature_mask, session_writes
from joycon2link.protocol.ids import PRODUCT_LEFT, PRODUCT_PRO, PRODUCT_RIGHT
from joycon2link.protocol.report import Button, parse_input_report, unpack_stick
from joycon2link.protocol.rumble import FULL_AMPLITUDE, encode_rumble_packet, unpack_subframe

ROOT = Path(__file__).resolve().parents[1]


def _stick_bytes(x: int, y: int) -> bytes:
    value = (x & 0xFFF) | ((y & 0xFFF) << 12)
    return value.to_bytes(3, "little")


def _report(**kwargs) -> bytes:
    data = bytearray(64)
    data[0:4] = int(kwargs.get("counter", 7)).to_bytes(4, "little")
    data[4:8] = int(kwargs.get("buttons", 0)).to_bytes(4, "little")
    data[0x0A:0x0D] = _stick_bytes(*kwargs.get("left", (2048, 2100)))
    data[0x0D:0x10] = _stick_bytes(*kwargs.get("right", (1900, 2000)))
    data[0x1F:0x21] = int(kwargs.get("battery", 3500)).to_bytes(2, "little")
    data[0x21] = kwargs.get("charging", 0)
    accel = kwargs.get("accel", (0, 0, 4096))
    gyro = kwargs.get("gyro", (0, 0, 0))
    for index, value in enumerate(accel):
        data[0x30 + 2 * index : 0x32 + 2 * index] = int(value).to_bytes(2, "little", signed=True)
    for index, value in enumerate(gyro):
        data[0x36 + 2 * index : 0x38 + 2 * index] = int(value).to_bytes(2, "little", signed=True)
    return bytes(data)


def test_buttons_and_sticks_follow_the_common_report():
    report = parse_input_report(_report(buttons=Button.A | Button.ZL | Button.LEFT, counter=99))
    assert report.counter == 99
    assert Button.A in report.buttons
    assert Button.ZL in report.buttons
    assert Button.LEFT in report.buttons
    assert Button.Y not in report.buttons
    assert report.left_stick == (2048, 2100)
    assert report.right_stick == (1900, 2000)
    assert report.accel == (0, 0, 4096)
    assert report.battery_mv == 3500
    assert report.imu_present


def test_stick_packing_matches_joycon2android():
    # X in the low 12 bits, Y in the next 12. Rest values they measured are ~2000.
    assert unpack_stick(_stick_bytes(2080, 2157)) == (2080, 2157)


def test_alternate_stick_offset_is_explicit():
    data = bytearray(_report())
    data[0x08:0x0B] = _stick_bytes(111, 222)
    default = parse_input_report(bytes(data))
    alt = parse_input_report(bytes(data), stick_offset=0x08)
    assert default.left_stick != (111, 222)
    assert alt.left_stick == (111, 222)


def test_short_report_has_no_imu():
    report = parse_input_report(b"\x01\x00\x00\x00\x01\x00\x00\x00")
    assert report.buttons == Button.Y
    assert report.accel is None


def test_advertisement_product_ids_and_sync_bit():
    # Company id stripped, as joycon2android quotes it. Product 0x2066 is Right.
    payload = bytes.fromhex("0100037e056620000100" + "00" * 6 + "0f")
    info = parse_manufacturer(payload)
    assert info is not None
    assert info.model.value == "right"
    assert info.product_id == PRODUCT_RIGHT
    assert info.sync_advertisement
    assert not info.wake

    full = b"\x53\x05" + payload
    assert parse_manufacturer(full) == info

    paired = bytearray(payload)
    paired[0x0A:0x10] = bytes.fromhex("5f1185ebf148")
    paired_info = parse_manufacturer(bytes(paired))
    assert paired_info is not None
    assert not paired_info.sync_advertisement

    left = bytearray(payload)
    left[5:7] = PRODUCT_LEFT.to_bytes(2, "little")
    assert parse_manufacturer(bytes(left)).model.value == "left"
    pro = bytearray(payload)
    pro[5:7] = PRODUCT_PRO.to_bytes(2, "little")
    assert parse_manufacturer(bytes(pro)).model.value == "pro"


def test_manufacturer_ad_structure():
    payload = bytes.fromhex("53050100037e056720000100" + "00" * 6 + "0f00")
    ad = bytes([len(payload) + 1, 0xFF]) + payload
    assert manufacturer_from_ad(ad) == payload
    assert parse_manufacturer(manufacturer_from_ad(ad)).model.value == "left"


def test_session_never_sends_pairing_command():
    writes = session_writes(led_mask=0x01, rumble_sample=0x03)
    assert writes[0][3] == 0x02  # set mask
    assert writes[1][3] == 0x04  # activate
    assert writes[0][8] == 0xFF  # IMU included
    assert writes[2][0] == 0x09
    assert writes[2][8] == 0x01
    for payload in writes:
        assert payload[0] != 0x15
        assert_no_pairing_write(payload)
    assert feature_mask(0x04, activate=True)[8] == 0x04


def test_rumble_subframe_bitfield():
    packet = encode_rumble_packet(3, FULL_AMPLITUDE)
    # SDL's driver identifies a Joy-Con with 0x01 here, a Pro with 0x02.
    assert packet[0] == 0x01
    assert packet[1] == 0x53
    high_freq, high_amp, low_freq, low_amp = unpack_subframe(packet[2:7])
    assert (high_freq, high_amp, low_freq, low_amp) == (0x187, FULL_AMPLITUDE, 0x112, FULL_AMPLITUDE)
    assert packet[7:] == bytes(10), "one frame, the rest zeroed as SDL does"
    assert len(packet) == 17


def test_shipped_firmware_is_rtl8821c():
    from bumble.drivers.rtk import Firmware

    blob = (ROOT / "firmware" / "rtl8821c_fw.bin").read_bytes()
    parsed = Firmware(blob)
    # PROJECT_ID_8821C. Bumble selects rtl8821c_fw.bin for LMP 0x8821 / HCI 0x0c08.
    assert parsed.project_id == 10
    assert blob.startswith(b"Realtech")
    config = (ROOT / "firmware" / "rtl8821c_config.bin").read_bytes()
    assert int.from_bytes(config[:4], "little") == 0x8723AB55


def test_counter_is_little_endian_uint32():
    raw = _report(counter=0x01020304)
    assert struct.unpack_from("<I", raw, 0)[0] == 0x01020304
    assert parse_input_report(raw).counter == 0x01020304
