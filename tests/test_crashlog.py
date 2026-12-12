"""The fault log has to exist and be writable, or a native crash stays invisible."""

import subprocess
import sys

from joycon2link.diag import crashlog


def _arm(tmp_path):
    # install() is process-wide and idempotent, so each test that needs a fresh
    # file runs in its own interpreter rather than fighting over the global.
    return crashlog.install(tmp_path / "joycon2link.log")


def test_install_creates_the_dump_beside_the_log(tmp_path):
    path = _arm(tmp_path)
    assert path is not None
    assert path.name == "joycon2link.fault.log"
    assert path.parent == tmp_path
    assert path.exists(), "the dump file must exist, or nothing can be written"
    assert crashlog.is_armed()


def test_dump_now_writes_a_stack(tmp_path):
    path = _arm(tmp_path)
    crashlog.dump_now("unit-test")
    text = path.read_text(encoding="utf-8", errors="replace")
    assert "--- stack dump: unit-test ---" in text
    # faulthandler always names the current frame at least once.
    assert "test_crashlog.py" in text or "File \"" in text


def test_fault_log_config_flag_defaults_on():
    from joycon2link.config import AppConfig

    assert AppConfig().fault_log is True


def test_a_real_native_fault_leaves_a_traceback(tmp_path):
    """A hard access violation must produce a dump and a non-zero exit.

    Run in a child process on purpose: this crashes the interpreter by design,
    so it cannot share the test runner's.
    """

    script = tmp_path / "boom.py"
    script.write_text(
        "import ctypes, sys\n"
        "from pathlib import Path\n"
        "from joycon2link.diag import crashlog\n"
        "crashlog.install(Path(sys.argv[1]) / 'joycon2link.log')\n"
        "ctypes.string_at(0)  # null-deref: raises a native access violation\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, str(script), str(tmp_path)],
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0, "the child was supposed to die on the fault"
    dump = tmp_path / "joycon2link.fault.log"
    assert dump.exists(), "no fault log was written"
    text = dump.read_text(encoding="utf-8", errors="replace")
    assert "Fatal Python error" in text or "Windows fatal exception" in text
