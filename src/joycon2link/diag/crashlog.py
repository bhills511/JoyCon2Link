"""Crash forensics: make a native fault leave a readable trace.

The app is built with no console, so a native crash (0xC0000005 access
violation, 0xC0000409 fail-fast) used to make the process vanish with the log
just stopping mid-line. Nothing was written, so there was nothing to read.

`faulthandler` fixes that: it installs a handler for the fault signals and
dumps the Python stack of every thread to a file at the moment of the fault.
That does not stop the crash, it just says which Python frame was running when
native code died, which is what makes the next crash diagnosable.

Two things are deliberately separate:

* The fault dump goes to its own file next to the log. `faulthandler` writes
  through a bare file descriptor, bypassing logging, so it still works while
  the logging machinery is in an unknown state.
* Uncaught exceptions in any thread go to the same file through
  `threading.excepthook`, since a worker thread dying there used to be silent.

Kept as a module so both entry points can arm it before anything heavy is
imported, and so the tests can point it at a temp path.
"""

from __future__ import annotations

import faulthandler
import sys
import threading
from pathlib import Path

_FAULT_FILE = "_joycon2link_fault_file"
_DUMP_NAME = "joycon2link.fault.log"


def _dump_path(log_path: Path) -> Path:
    """The fault log beside the ordinary log, named so it is obviously a crash."""

    return Path(log_path).parent / _DUMP_NAME


def install(log_path: Path | None = None) -> Path | None:
    """Arm faulthandler and the thread exception hook.

    Returns the path of the dump file, or None when the file could not be
    opened (a read-only install directory, for example). Failing to arm must
    never take the app down, so every error here is swallowed: this is a
    diagnostic, not a feature.
    """

    if marker := getattr(sys, _FAULT_FILE, None):
        # Already armed; return the path that is in use.
        return Path(marker.name) if hasattr(marker, "name") else None

    path = _dump_path(log_path) if log_path is not None else Path("joycon2link.fault.log")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a", encoding="utf-8", errors="replace")
    except OSError:
        return None

    try:
        faulthandler.enable(file=handle, all_threads=True)
    except (ValueError, RuntimeError, OSError):
        handle.close()
        return None

    # Keep the handle alive for the life of the process: faulthandler holds the
    # raw descriptor, so garbage collecting this object would close the fd it
    # is writing to.
    setattr(sys, _FAULT_FILE, handle)

    previous = threading.excepthook

    def _hook(args: threading.ExceptHookArgs) -> None:
        # A thread that dies on an uncaught exception used to disappear without
        # a word in a windowed build. Record it, then hand it to whatever was
        # installed before (normally the default, which prints to stderr).
        if args.exc_type is SystemExit:
            return
        try:
            name = args.thread.name if args.thread is not None else "?"
            handle.write(
                f"--- uncaught exception in thread {name} ---\n"
            )
            handle.flush()
            faulthandler.dump_traceback(file=handle, all_threads=True)
            handle.flush()
        except Exception:
            pass
        previous(args)

    threading.excepthook = _hook

    try:
        handle.write(
            f"--- fault log armed (pid {__import__('os').getpid()}) ---\n"
        )
        handle.flush()
    except Exception:
        pass

    return path


def dump_now(reason: str = "manual", *, all_threads: bool = True) -> None:
    """Write every thread's stack to the fault log right now.

    For suspected hangs and for marking a checkpoint before a risky operation.
    """

    handle = getattr(sys, _FAULT_FILE, None)
    if handle is None:
        return
    try:
        handle.write(f"--- stack dump: {reason} ---\n")
        handle.flush()
        faulthandler.dump_traceback(file=handle, all_threads=all_threads)
        handle.flush()
    except Exception:
        pass


def is_armed() -> bool:
    return getattr(sys, _FAULT_FILE, None) is not None
