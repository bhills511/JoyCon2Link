r"""Steam-friendly Joy-Con hiding: cloak the raw Joy-Con 2 HID nodes while JoyCon2Link runs.

Steam Input (and most other apps) opens every gamepad it can see. With the raw
Joy-Con 2 / grip HID nodes hidden by HidHide and JoyCon2Link allow-listed,
other apps only see the virtual Xbox 360 pad this program creates, so Steam
Input can stay on.

HidHide needs administrator rights to change. This module never elevates by
itself during play: it either runs the helper directly (JoyCon2Link already
elevated) or starts the scheduled task installed by the one-time setup.
Everything it changed is restored on exit, and a crash is undone on the next
start (the helper keeps the original state in ProgramData).

Note: HidHide only filters HID. The Joy-Con vendor interface (MI_01, WinUSB)
is not hidden, so whoever holds it today still holds it.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

TASK_FULL = r"\JoyCon2Link\HidHide helper"
HELPER_VERSION = 2   # 2: release_vendor without the broken regex, dry-run actions
JOYCON_PATTERN = re.compile(
    r"VID_057E&PID_(2066|2067|2069|2073)|VID&0002057E_PID&(2066|2067|2069|2073)", re.I
)
SETUP_NEEDED = "not hidden: one-time setup needed (Settings > General > Set up hiding, asks for admin once)"


def is_joycon_instance(path: str) -> bool:
    return bool(JOYCON_PATTERN.search(path or ""))


def state_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "JoyCon2Link" / "hidhide"


def saved_state_path() -> Path:
    return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "JoyCon2Link" / "hidhide-saved.json"


def is_elevated() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run(argv: list[str], timeout: float) -> tuple[int, str]:
    from joycon2link.ui.console_window import hidden_subprocess_kwargs

    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              check=False, **hidden_subprocess_kwargs())
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)


class HidHideManager:
    RESULT_TIMEOUT_S = 15.0
    DEBOUNCE_S = 1.0

    def __init__(self, cfg, *, runner=None, elevated=None, platform=None, exe=None,
                 base: Path | None = None, saved: Path | None = None, cli=None,
                 steam=None, sleep=time.sleep):
        self.cfg = cfg
        self.runner = runner or _run
        self._elevated = elevated
        self.platform = platform or sys.platform
        self.exe = exe or sys.executable
        self.base = base or state_dir()
        self.saved = saved or saved_state_path()
        self._cli = cli
        self.steam = steam or (lambda: False)
        self.sleep = sleep
        self.applied = False
        self.hidden: list[str] = []
        self.status = "not hidden: setting is off"
        self.on_status = None
        self.update_needed = False
        self.vendor_status = ""
        self.setup_runs = 0          # bumped when the one-time setup finished ok
        self.helper_version = 0
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None

    # ---- environment ------------------------------------------------------
    def elevated(self) -> bool:
        return is_elevated() if self._elevated is None else self._elevated

    def cli_present(self) -> bool:
        if self._cli is not None:
            return bool(self._cli)
        from joycon2link.input.hidhide import hidhide_cli

        return hidhide_cli() is not None

    def task_installed(self) -> bool:
        code, _ = self.runner(["schtasks", "/query", "/tn", TASK_FULL], 10)
        return code == 0

    def blocker(self) -> str | None:
        """Why hiding cannot run right now, or None."""
        if self.platform != "win32":
            return "not hidden: HidHide is Windows-only"
        if not self.cli_present():
            return "not hidden: HidHide is not installed (install HidHide 1.2 or newer)"
        if not self.elevated() and not self.task_installed():
            return SETUP_NEEDED
        return None

    def _set_status(self, text: str) -> None:
        self.status = text
        log.info("Joy-Con hiding: %s", text)
        callback = self.on_status
        if callback:
            callback(text)

    # ---- one request ------------------------------------------------------
    def _launch(self) -> str | None:
        if self.elevated():
            from joycon2link.setup.hidhide_helper import HELPER_PS1

            script = self.base / "hidhide-helper.ps1"
            script.write_text(HELPER_PS1, encoding="utf-8")
            code, out = self.runner(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                                     "Bypass", "-File", str(script), "-StateDir", str(self.base)], 60)
            return None if code in (0, 1, 2, 3, 4) else f"helper did not run ({out.strip()[:120]})"
        code, out = self.runner(["schtasks", "/run", "/tn", TASK_FULL], 15)
        return None if code == 0 else f"helper task did not start ({out.strip()[:120]})"

    def request(self, action: str, **extra) -> tuple[bool, str, list[str]]:
        with self._lock:
            self.base.mkdir(parents=True, exist_ok=True)
            ident = uuid.uuid4().hex
            payload = {"id": ident, "action": action, "exe": self.exe}
            payload.update(extra)
            result = self.base / "result.json"
            try:
                result.unlink()
            except OSError:
                pass
            (self.base / "request.json").write_text(json.dumps(payload), encoding="utf-8")
            error = self._launch()
            if error:
                return False, error, []
            deadline = time.monotonic() + self.RESULT_TIMEOUT_S
            while time.monotonic() < deadline:
                try:
                    data = json.loads(result.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    data = None
                if data and data.get("id") == ident:
                    hidden = data.get("hidden") or []
                    if isinstance(hidden, str):
                        hidden = [hidden]
                    return bool(data.get("ok")), str(data.get("message", "")), [str(p) for p in hidden]
                self.sleep(0.1)
            return False, "helper did not answer in time", []

    # ---- lifecycle --------------------------------------------------------
    def apply(self, reason: str = "startup") -> bool:
        if not getattr(self.cfg, "hide_joycons", True):
            self._set_status("not hidden: setting is off")
            return False
        blocked = self.blocker()
        if blocked:
            self._set_status(blocked)
            return False
        ok, message, hidden = self.request("apply", restart_new=bool(self.steam()))
        if not ok:
            self._set_status(f"not hidden: {message}")
            return False
        self.applied = True
        self.hidden = hidden
        self._note_helper(message)
        if hidden:
            self._set_status(f"hidden from other apps ({len(hidden)} Joy-Con node(s); {reason})")
        else:
            self._set_status("on: no Joy-Con HID node present yet; hides each one as it appears")
        return True

    def restore(self, reason: str = "exit") -> bool:
        if not self.applied and not self.saved.exists():
            return True
        blocked = self.blocker()
        if blocked:
            log.warning("Joy-Con hiding: cannot restore HidHide (%s); it stays as it was", blocked)
            return False
        ok, message, _ = self.request("restore")
        if ok:
            self.applied = False
            self.hidden = []
            self._set_status(f"not hidden: HidHide restored ({reason})")
        else:
            log.warning("Joy-Con hiding: restore failed: %s", message)
        return ok

    def startup(self) -> None:
        try:
            if getattr(self.cfg, "hide_joycons", True):
                self.apply("startup")
            elif self.saved.exists():
                self.restore("left over from an earlier run")
            else:
                self._set_status("not hidden: setting is off")
        except Exception:
            log.exception("Joy-Con hiding: startup failed")

    def shutdown(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        try:
            self.restore("exit")
        except Exception:
            log.exception("Joy-Con hiding: restore on exit failed")

    def _note_helper(self, message: str) -> None:
        found = re.search(r"helper version (\d+)", message or "")
        version = int(found.group(1)) if found else 1
        self.helper_version = version
        if version < HELPER_VERSION and not self.update_needed:
            self.update_needed = True
            log.info("Joy-Con hiding: the installed helper is older than this version; run "
                     "Settings > General > Set up hiding once to update it")
        elif version >= HELPER_VERSION:
            self.update_needed = False

    def release_vendor(self, product: int) -> bool:
        # Ask the helper to restart one hand's Joy-Con vendor interface (MI_01) so a program
        # that grabbed it first lets go. Only with hiding on; never touches the HID interface.
        if not getattr(self.cfg, "hide_joycons", True):
            self.vendor_status = "not released: hiding is off in Settings"
            return False
        blocked = self.blocker()
        if blocked:
            self.vendor_status = blocked
            return False
        ok, message, _ = self.request("release_vendor", products=[int(product)])
        if ok:
            self._note_helper(message)
        if not ok and ("unknown action" in message or "Unrecognized escape" in message
                       or "helper failed: parsing" in message):
            self.update_needed = True
            self.vendor_status = ("helper update needed (Settings > General > Set up hiding, asks for admin once)")
        else:
            self.vendor_status = message if not ok else "released"
        log.info("Joy-Con vendor interface release: %s", self.vendor_status)
        return ok

    def schedule_apply(self, *_args) -> None:
        """The grip enumerated a hand: hide its (possibly new) HID node."""
        if not getattr(self.cfg, "hide_joycons", True):
            return
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(self.DEBOUNCE_S, self._reapply)
        self._timer.daemon = True
        self._timer.start()

    def _reapply(self) -> None:
        try:
            self.apply("grip re-enumerated")
        except Exception:
            log.exception("Joy-Con hiding: re-apply failed")

    def set_enabled(self, enabled: bool) -> None:
        self.cfg.hide_joycons = enabled
        target = self._reapply if enabled else (lambda: self.restore("turned off in Settings"))
        threading.Thread(target=target, daemon=True, name="HidHide").start()

    # ---- one-time setup ---------------------------------------------------
    def install(self) -> str:
        """Ask Windows for admin once and install the helper task."""
        if self.platform != "win32":
            return "HidHide setup is Windows-only."
        from joycon2link.setup.hidhide_helper import HELPER_PS1, INSTALL_PS1, RUN_HIDDEN_VBS

        folder = self.base / "setup"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            (folder / "install-result.txt").unlink()
        except OSError:
            pass
        (folder / "hidhide-helper.ps1").write_text(HELPER_PS1, encoding="utf-8")
        (folder / "run-hidden.vbs").write_text(RUN_HIDDEN_VBS, encoding="utf-8")
        (folder / "install.ps1").write_text(INSTALL_PS1, encoding="utf-8")
        user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
        args = (f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{folder / "install.ps1"}" '
                f'-Source "{folder}" -User "{user}"')
        try:
            import ctypes

            code = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", args, None, 0)
        except Exception as exc:
            return f"Setup did not start ({exc})."
        if code <= 32:
            return "Setup was cancelled or refused admin rights."
        for _ in range(60):
            out = folder / "install-result.txt"
            if out.exists():
                text = out.read_text(encoding="utf-8-sig", errors="replace").strip()
                if text == "ok":
                    self.update_needed = False
                    self.setup_runs += 1
                    return "Hiding is set up. JoyCon2Link can now hide the Joy-Cons without asking again."
                return f"Setup failed: {text}"
            self.sleep(0.5)
        return "Setup is still running; check again in a moment."
