from unittest.mock import Mock
import struct

from joycon2link.output.lichii_direct import LichiiDirect


def test_optical_packet_keeps_raw_counters_and_surface_state(monkeypatch):
    socket = Mock()
    monkeypatch.setattr("joycon2link.output.lichii_direct.socket.socket", lambda *_: socket)
    direct = LichiiDirect()
    direct.send_optical(1, 65535, 2, on_surface=True)
    packet, endpoint = socket.sendto.call_args.args
    assert endpoint == ("127.0.0.1", 26771)
    assert struct.unpack("<4sBBBBHH", packet) == (b"J2LM", 1, 1, 1, 0, 65535, 2)
    direct.send_optical(0, 4, 5, on_surface=False)
    assert socket.sendto.call_args.args[0][5:8] == bytes((0, 0, 0))


def test_direct_resort_pushes_keep_contact_and_direction(monkeypatch):
    from joycon2link.config import AppConfig
    from joycon2link.hub import Hub
    from joycon2link.protocol.ids import Model
    from joycon2link.protocol.mouse import MouseSample, wrap_delta

    sock = Mock()
    monkeypatch.setattr("joycon2link.output.lichii_direct.socket.socket", lambda *_: sock)
    hub = Hub(AppConfig(mouse_target="game", mouse_policy="automatic"))
    hub.direct = LichiiDirect()
    monkeypatch.setattr(hub.direct, "requested", lambda side: side == 1)
    hub.attach("right", Model.RIGHT, interval_ms=7.5, latency=0, supervision_ms=None,
               dle_tx_octets=None, mtu=None)
    # Representative per-window Y totals and distance bounds from six strokes.
    # The capture is aggregated, not an exact replay of individual reports.
    for dy, distance in [(2278, 0xa6), (12921, 0x2ac), (5125, 0x7b2),
                         (-2428, 0x97), (-7307, 0x38a), (-4304, 0x494)]:
        start = 65000 if dy > 0 else 200
        sock.reset_mock()
        for i, (y, lod) in enumerate([(start, 0x0c10), (start, 0x008b),
                                      (start + dy, distance), (start + dy, 0x0c0f)]):
            sample = MouseSample(800, y & 0xffff, 0x11ff if lod >= 0xc00 else 0x113d, lod)
            hub._drive_mouse("right", sample, 1 + i * 0.0075)
        packets = [struct.unpack("<4sBBBBHH", c.args[0]) for c in sock.sendto.call_args_list]
        assert [p[3] for p in packets] == [0, 1, 1, 0]
        assert wrap_delta(packets[1][-1], packets[2][-1]) == dy
