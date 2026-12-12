"""Keep one JoyCon2Link controller session per Windows desktop session."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes


class InstanceCheckError(OSError):
    """Windows could not create or open the controller-session mutex."""


@contextmanager
def single_instance():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexExW
    create.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong]
    create.restype = ctypes.c_void_p
    close = kernel.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    ctypes.set_last_error(0)
    handle = create(None, r"Local\JoyCon2Link.ControllerSession", 0, 0x00100000)
    error = ctypes.get_last_error()
    if not handle and error != 5:  # An elevated copy may deny opening its existing mutex.
        raise InstanceCheckError(str(ctypes.WinError(error)))
    try:
        yield bool(handle) and error != 183
    finally:
        if handle:
            close(handle)


def show_instance_notice(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, "JoyCon2Link", 0x40)
