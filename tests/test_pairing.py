import pytest

from joycon2link.config import AppConfig, dump_config, load_config
from joycon2link.protocol.commands import assert_no_pairing_write, session_writes
from joycon2link.protocol.pairing import (
    CMD_BLUETOOTH_PAIRING,
    HOST_PUBLIC_KEY,
    confirm_ltk,
    derive_ltk,
    display_address,
    exchange_addresses,
    exchange_keys,
    finalise,
    parse_controller_address,
    parse_controller_key,
)

CONSOLE = bytes.fromhex("5e1185ebf148")  # 48:F1:EB:85:11:5E on the wire


def test_step_one_matches_the_documented_frame():
    assert exchange_addresses(CONSOLE) == bytes(
        [0x15, 0x91, 0x01, 0x01, 0x00, 0x0E, 0x00, 0x00, 0x00, 0x02, 0x5E, 0x11, 0x85, 0xEB, 0xF1, 0x48,
         0x5E, 0x11, 0x85, 0xEB, 0xF1, 0x48]
    )


def test_steps_two_to_four_carry_the_key_and_the_commit_byte():
    step2 = exchange_keys()
    assert step2[:9] == bytes([0x15, 0x91, 0x01, 0x04, 0x00, 0x11, 0x00, 0x00, 0x00])
    assert step2[9:] == HOST_PUBLIC_KEY
    step3 = confirm_ltk(bytes([0xAA]) * 16)
    assert step3[:9] == bytes([0x15, 0x91, 0x01, 0x02, 0x00, 0x11, 0x00, 0x00, 0x00])
    assert step3[9:] == bytes([0xAA]) * 16
    assert finalise() == bytes([0x15, 0x91, 0x01, 0x03, 0x00, 0x01, 0x00, 0x00, 0x00])


def test_ltk_is_the_xor_of_both_public_keys():
    controller = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    ltk = derive_ltk(controller)
    assert len(ltk) == 16
    assert bytes(a ^ b for a, b in zip(ltk, controller)) == HOST_PUBLIC_KEY


def test_replies_are_read_from_the_end_and_zero_fills_are_refused():
    assert parse_controller_key(bytes([0x15, 0x91, 0x01, 0x04]) + bytes(range(16))) == bytes(range(16))
    assert parse_controller_key(bytes([0x15, 0x91, 0x01, 0x04]) + bytes(16)) is None
    assert parse_controller_address(bytes([0x15, 0x91, 0x01, 0x01, 0x00]) + CONSOLE) == CONSOLE
    assert parse_controller_address(b"\x02\x91\x01\x01") is None


def test_addresses_print_most_significant_byte_first():
    assert display_address(CONSOLE) == "48:F1:EB:85:11:5E"


def test_session_writes_still_refuse_to_pair_but_the_handshake_does_not():
    for payload in session_writes(led_mask=0x01, rumble_sample=0x03):
        assert_no_pairing_write(payload)
    for payload in (
        exchange_addresses(CONSOLE),
        exchange_keys(),
        confirm_ltk(bytes(16)),
        finalise(),
    ):
        assert payload[0] == CMD_BLUETOOTH_PAIRING
        with pytest.raises(RuntimeError):
            assert_no_pairing_write(payload)


def test_pairing_record_roundtrips_through_the_config(tmp_path):
    cfg = AppConfig()
    assert cfg.claim_pairing is True
    cfg.paired_hosts["aa:bb:cc:dd:ee:01"] = "11:22:33:44:55:66"
    cfg.console_hosts["aa:bb:cc:dd:ee:01"] = "48:F1:EB:85:11:5E"
    path = tmp_path / "joycon2link.toml"
    path.write_text(dump_config(cfg), encoding="utf-8")
    loaded = load_config(path)
    assert loaded.claim_pairing is True
    assert loaded.paired_hosts["aa:bb:cc:dd:ee:01"] == "11:22:33:44:55:66"
    assert loaded.console_hosts["aa:bb:cc:dd:ee:01"] == "48:F1:EB:85:11:5E"


def test_a_hanging_subscription_cannot_stall_the_session():
    import asyncio
    import time

    from joycon2link.ble.radio import subscribe_command_replies

    class Char:
        def __init__(self, handle, props=0x10):
            self.handle = handle
            self.properties = props

    class Service:
        def __init__(self, chars):
            self.characteristics = chars

    class HangingPeer:
        def __init__(self):
            self.services = [Service([Char(0x000A), Char(0x001A)])]
            self.calls = 0

        async def subscribe(self, characteristic, handler):
            self.calls += 1
            await asyncio.sleep(30)

    class WorkingPeer:
        def __init__(self):
            self.services = [Service([Char(0x000A), Char(0x001A), Char(0x001E)])]
            self.subscribed = []

        async def subscribe(self, characteristic, handler):
            self.subscribed.append(characteristic.handle)

    input_char = Char(0x000A)

    async def run():
        started = time.monotonic()
        hanging = HangingPeer()
        count = await subscribe_command_replies(hanging, input_char, lambda _v: None, notify_mask=0x10)
        return count, time.monotonic() - started, hanging

    count, elapsed, hanging = asyncio.run(run())
    assert count == 0
    assert elapsed < 2.0, elapsed
    assert hanging.calls == 1

    async def run_ok():
        peer = WorkingPeer()
        count = await subscribe_command_replies(peer, input_char, lambda _v: None, notify_mask=0x10)
        return count, peer

    count, peer = asyncio.run(run_ok())
    assert count == 2
    assert peer.subscribed == [0x001A, 0x001E]
    assert 0x000A not in peer.subscribed
