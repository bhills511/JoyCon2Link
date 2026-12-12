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
