import subprocess
import sys
from unittest.mock import patch

import pytest

from joycon2link.ble.dongles import UsbDev
from joycon2link.ble.recovery import request_restart

usb = UsbDev(0, 0x2357, 0x0604)


def test_reject_unknown_missing_and_ambiguous():
    with patch("subprocess.run") as run:
        assert not request_restart((0x2357, 0x013c), [UsbDev(0, 0x2357, 0x013c)])
        assert not request_restart(usb.vidpid, [])
        assert not request_restart(usb.vidpid, [usb, usb])
        run.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows recovery")
@pytest.mark.parametrize("outcome", [0, 1, PermissionError(), subprocess.TimeoutExpired("test", 25)])
def test_request_result(outcome):
    with patch("subprocess.run") as run:
        if isinstance(outcome, Exception):
            run.side_effect = outcome
        else:
            run.return_value.returncode = outcome
        assert request_restart(usb.vidpid, [usb]) == (outcome == 0)
        args = run.call_args.args[0]
        assert "VID_2357&PID_0604" in args[-1]
        assert "runas" not in args[-1].lower()
        assert run.call_count == 1
