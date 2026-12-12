from joycon2link.config import AppConfig
from joycon2link.hub import Hub
from joycon2link.protocol.ids import Model
from joycon2link.protocol.report import Button
from joycon2link.setup.lichii import LichiiMappings, install_mappings


def test_lichii_install_keeps_other_settings_and_maps_both_player_orders(tmp_path):
    config = tmp_path / "qt-config.ini"
    original = (
        b"[Controls]\r\nudp_input_servers=\"127.0.0.1:26762,127.0.0.1:26760\"\r\n"
        b"player_2_type=3\r\nplayer_0_button_a=old\r\n[Core]\r\nuse_multi_core=true\r\n"
    )
    config.write_bytes(original)
    cfg = AppConfig(dual_motion="left")
    grip = {"layout": "dual", "left": "dual", "right": "dual"}
    backup = install_mappings(config, cfg, grip)
    assert backup.read_bytes() == original
    text = config.read_text()
    assert "player_0_type=1" in text
    assert "player_0_connected=true" in text and "player_1_connected=false" in text
    assert "port:26760,pad:4,button:16" in text
    assert "port:26760,pad:4,button:128" in text
    assert "port:26760,pad:5,axis_x:2,axis_y:3" in text
    assert "player_2_type=3" in text and "[Core]\nuse_multi_core=true" in text
    assert len(list((tmp_path / "input").glob("JoyCon2Link*.ini"))) == 9
    assert install_mappings(config, cfg, grip) is None

    for layout, expected in (("l_p1", ("2", "0")), ("r_p1", ("0", "2"))):
        grip = {"layout": layout, "left": "single", "right": "sideways"}
        install_mappings(config, cfg, grip)
        text = config.read_text()
        for index, controller_type in enumerate(expected):
            assert f"player_{index}_type={controller_type}\n" in text
            assert f"player_{index}_connected=true" in text
        assert "pad:4,motion:0" in text and "pad:5,motion:0" in text


def test_lichii_native_bindings_match_the_dsu_rail_and_face_bits():
    hub = Hub(AppConfig())
    mappings = LichiiMappings(hub.cfg, [])
    for model, address, slot, buttons, binding_names in (
        (Model.LEFT, "aa:bb:cc:dd:ee:01", 1, Button.UP | Button.SL_L, ("dup", "slleft")),
        (Model.RIGHT, "aa:bb:cc:dd:ee:02", 0, Button.X | Button.SR_R, ("x", "srright")),
    ):
        hub.attach(
            address, model, interval_ms=7.5, latency=0, supervision_ms=2000,
            dle_tx_octets=251, mtu=247,
        )
        report = bytearray(64)
        report[4:8] = int(buttons).to_bytes(4, "little")
        hub.on_report(address, bytes(report))
        for mode in ("dual", "single"):
            hub.set_mode(address, mode)
            sample = hub.take_output()[2][slot]
            mask = sample.buttons0 | (sample.buttons1 << 8)
            profile = mappings.dual() if mode == "dual" else mappings.single(model.value, slot, mode)
            expected = sum(int(profile[f"button_{name}"].split("button:")[1][:-1]) for name in binding_names)
            assert mask == expected
