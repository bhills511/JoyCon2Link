from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.protocol.ids import Model
from joycon2link.protocol.leds import assign_players


def _attach(hub, address, model):
    hub.attach(address, model, interval_ms=7.5, latency=0, supervision_ms=2000, dle_tx_octets=251, mtu=247)


def test_dual_pair_shares_player_one_and_split_does_not():
    pair = assign_players(
        [
            ("r", "right", "dual"),
            ("l", "left", "dual"),
        ]
    )
    assert pair == {"r": 0x01, "l": 0x01}
    split = assign_players(
        [
            ("l", "left", "sideways"),
            ("r", "right", "sideways"),
        ]
    )
    assert split["r"] == 0x01
    assert split["l"] == 0x02
    assert split["r"] != split["l"]
    mixed = assign_players(
        [
            ("r", "right", "dual"),
            ("l", "left", "sideways"),
        ]
    )
    assert mixed["r"] == 0x01
    assert mixed["l"] == 0x02


def test_hub_reapplies_masks_when_the_mode_changes():
    hub = Hub(AppConfig())
    right = "aa:bb:cc:dd:ee:01"
    left = "aa:bb:cc:dd:ee:02"
    _attach(hub, right, Model.RIGHT)
    _attach(hub, left, Model.LEFT)
    assert hub.led_mask_for(right) == 0x01
    assert hub.led_mask_for(left) == 0x01
    hub.set_mode(right, "sideways")
    hub.set_mode(left, "sideways")
    assert hub.led_plan()[right] == 0x01
    assert hub.led_plan()[left] == 0x02
    assert ("led", 0x02) in hub.drain_feedback(left)
    # A reconnect asks again. The mask is still the split pattern.
    hub.detach(left, "link lost")
    _attach(hub, left, Model.LEFT)
    assert hub.led_mask_for(left) == 0x02
    assert hub.led_mask_for(right) == 0x01
