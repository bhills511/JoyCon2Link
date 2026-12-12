"""One controller, one connect guard, whatever address form the radio heard."""

from __future__ import annotations

from joycon2link.ble.address import guard_key
from joycon2link.hub import Hub
from joycon2link.config import AppConfig
from joycon2link.protocol.ids import Model


def test_both_address_forms_collapse_to_one_key():
    public = "c8:91:43:9f:f2:32/p"
    random = "c8:91:43:9f:f2:32/r"
    bare = "c8:91:43:9f:f2:32"
    assert guard_key(public) == guard_key(random) == guard_key(bare) == "c8:91:43:9f:f2:32"
    assert guard_key("C8:91:43:9F:F2:32/P") == "c8:91:43:9f:f2:32"


def test_a_live_session_is_visible_under_either_address_form():
    hub = Hub(AppConfig())
    hub.attach(
        "c8:91:43:9f:f2:32/p",
        Model.LEFT,
        interval_ms=7.5,
        latency=0,
        supervision_ms=2000,
        dle_tx_octets=251,
        mtu=247,
    )

    def live_session(address: str):
        key = guard_key(address)
        for live in hub.controllers.values():
            if live.connected and guard_key(live.address) == key:
                return live
        return None

    assert live_session("c8:91:43:9f:f2:32/r") is not None
    assert live_session("c8:91:43:9f:f2:32/r").address == "c8:91:43:9f:f2:32/p"
    assert live_session("c8:91:43:9f:41:4f/r") is None


def test_guard_dict_allows_one_loop_per_hand_only():
    from joycon2link.ble.radio import guard_conflict

    busy: dict[str, str] = {}
    busy[guard_key("c8:91:43:9f:f2:32/p")] = "c8:91:43:9f:f2:32/p"
    # The same left hand under its random form is refused.
    assert guard_conflict(busy, "c8:91:43:9f:f2:32/r") == "c8:91:43:9f:f2:32/p"
    # The right hand is a different controller and may connect.
    assert guard_conflict(busy, "c8:91:43:9f:41:4f/r") is None


def test_a_powered_off_hand_retires_its_guard():
    from joycon2link.ble.radio import MAX_CONNECT_FAILURES, should_retire

    assert not should_retire(0)
    assert not should_retire(MAX_CONNECT_FAILURES - 1)
    assert should_retire(MAX_CONNECT_FAILURES)
    assert should_retire(3, limit=3)



def test_second_controller_gets_a_looser_interval():
    from joycon2link.ble.radio import dual_interval

    assert dual_interval(0, 7.5, 15.0) == 7.5
    assert dual_interval(1, 7.5, 15.0) == 15.0
    assert dual_interval(2, 7.5, 15.0) == 15.0
    assert dual_interval(1, 7.5, 0) == 7.5
