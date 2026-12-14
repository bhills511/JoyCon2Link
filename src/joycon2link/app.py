"""Process entry: DSU server, virtual pad, and the BLE radio."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading

from joycon2link.config import AppConfig, bundle_root, load_config
from joycon2link.dsu.server import DsuServer
from joycon2link.hub import Hub
from joycon2link.output.lichii_direct import LichiiDirect
from joycon2link.output.vigem import VirtualPads
from joycon2link.ui.status import format_status

log = logging.getLogger(__name__)


def configure_logging(cfg: AppConfig) -> None:
    from joycon2link.ui.console_window import configure_process_logging, set_console_visible

    path = bundle_root() / cfg.log_path
    configure_process_logging(path)
    if cfg.show_console:
        set_console_visible(True)


class LayoutFeedback(asyncio.DatagramProtocol):
    def __init__(self, hub):
        self.hub = hub
        self.last = -1.0

    def datagram_received(self, data, addr):
        if addr[0] != "127.0.0.1" or data not in (b"J2LF\x01\x00", b"J2LF\x01\x01"):
            return
        now = self.hub.clock()
        if now - self.last < 0.15:
            return
        self.last = now
        for info in self.hub.snapshot().controllers:
            if not info["connected"] or info["model"] not in ("left", "right"):
                continue
            address = info["address"]
            self.hub._feedback_one(address, "led", 15)
            self.hub._feedback_one(address, "rumble", "mouse_toggle")
            self.hub._feedback_one(address, "led", 3 if data[-1] and info["model"] == "right" else 1)


async def _serve(cfg: AppConfig, hub: Hub, stop: asyncio.Event) -> None:
    from joycon2link.output.steam_watch import SteamWatch, steam_running, virtual_pad_allowed

    direct_active = hub.direct is not None
    pad_mode = cfg.virtual_with_direct
    virtual = cfg.virtual if not direct_active or pad_mode != "off" else "none"
    pads = VirtualPads(virtual, on_vibration=hub.apply_pad_rumble)
    steam = SteamWatch().start() if direct_active and pad_mode == "auto" else None
    pad_gate = {"allowed": None}
    from joycon2link.output.focus import FocusHandoff, handoff_active

    focus = None
    if handoff_active(cfg.focus_handoff, direct_active):
        if steam is None:
            steam = SteamWatch().start()
        focus = FocusHandoff(steam=lambda: bool(steam and steam.running))
        hub.focus = focus
        log.info("focus hand-off: on. Lichii in front gets Lichii Direct, other windows get the Xbox pad; "
                 "Home taps Guide for the Steam overlay, Capture+Home is HOME in Lichii")

    def pads_allowed() -> bool:
        if focus is not None and pad_mode != "off":
            # The hand-off already keeps the pad idle while Lichii is in front.
            if pad_gate["allowed"] is not True:
                pad_gate["allowed"] = True
                log.info("virtual Xbox pad: on (focus hand-off routes input by window)")
            return True
        allowed = virtual_pad_allowed(direct_active, pad_mode, bool(steam and steam.running))
        if allowed != pad_gate["allowed"]:
            pad_gate["allowed"] = allowed
            if not direct_active:
                log.info("virtual Xbox pad: on")
            elif allowed:
                log.info("virtual Xbox pad: on (%s). In Lichii bind player 1 to Lichii Direct, not the Xbox pad, "
                         "to avoid double input", "Steam is running" if pad_mode == "auto" else "always")
            else:
                log.info("virtual Xbox pad: off while Lichii Direct is on (%s)",
                         "Steam is not running" if pad_mode == "auto" else "set to never")
        return allowed

    from joycon2link.input.hidhide_auto import HidHideManager

    cloak = HidHideManager(cfg, steam=steam_running)
    hub.cloak = cloak
    hub.on_grip_enumerated = cloak.schedule_apply
    threading.Thread(target=cloak.startup, daemon=True, name="HidHide").start()
    server: DsuServer | None = None
    if cfg.dsu_enable:
        server = DsuServer(cfg.dsu_host, cfg.dsu_port, server_id=0x4A43324C, on_rumble=hub.apply_rumble)
        port = await server.start()
        hub.dsu_endpoint = f"{cfg.dsu_host}:{port}"
        hub.set_dsu(f"{hub.dsu_endpoint}  no live players")
    else:
        hub.set_dsu("disabled")

    # Wake on new input instead of polling. A 1 ms asyncio.sleep loop on the
    # Windows Proactor loop starves Bumble's USB thread callbacks.
    wake = asyncio.Event()
    loop = asyncio.get_running_loop()
    feedback = None
    if hub.direct is not None:
        try:
            feedback, _ = await loop.create_datagram_endpoint(
                lambda: LayoutFeedback(hub), local_addr=("127.0.0.1", 26772))
        except OSError as exc:
            log.warning("Layout feedback unavailable: %s", exc)
    hub.on_output = lambda: loop.call_soon_threadsafe(wake.set)

    pushed = {"slots": 0}

    async def pump() -> None:
        last = -1
        while not stop.is_set():
            try:
                await asyncio.wait_for(wake.wait(), 0.25)
            except asyncio.TimeoutError:
                pass
            wake.clear()
            try:
                generation, state, samples = hub.take_output()
                if generation != last:
                    last = generation
                    try:
                        if hub.take_pad_reset():
                            pads.reset()
                        combined, devices = hub.gamepad_targets()
                        if focus is not None:
                            focus.poll()
                            combined, devices = focus.filter_targets(combined, devices)
                        if not pads_allowed():
                            combined, devices = None, {}
                        pads.sync(combined, devices, reasons=hub.pad_reasons())
                        del state
                    except Exception as exc:
                        hub.note(f"virtual pad update failed: {exc}")
                    if server is not None:
                        server.publish(samples)
                        if samples and len(samples) != pushed["slots"]:
                            log.info("dsu: publishing %d motion slot(s)", len(samples))
                        if not samples and pushed["slots"]:
                            log.info("dsu: no motion slots to publish")
                        pushed["slots"] = len(samples)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # A pump that dies silently leaves the pads working but the DSU
                # server mute, which looks like "motion stopped".
                log.exception("output pump failed: %s", exc)
                await asyncio.sleep(0.05)

    async def poll_idle() -> None:
        while not stop.is_set():
            await asyncio.sleep(0.5)
            try:
                hub.poll_idle()
            except Exception:
                log.exception("Idle check failed, will retry")
                await asyncio.sleep(2)

    idle_task = asyncio.create_task(poll_idle())
    pump_task = asyncio.create_task(pump())
    pump_task.add_done_callback(lambda _: idle_task.cancel())

    def report_pump(task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            log.error("output pump stopped: %s", task.exception())

    pump_task.add_done_callback(report_pump)
    from joycon2link.input.hid_watch import HidWatcher

    watcher = HidWatcher(cfg, hub)
    watcher.start()
    from joycon2link.input.grip_usb import GripWatcher
    grip_usb = GripWatcher(hub)
    grip_usb.start()

    async def radio() -> None:
        if cfg.backend in {"auto", "bumble"}:
            from joycon2link.ble.radio import run_radio

            if cfg.backend == "bumble":
                await run_radio(cfg, hub, stop)
                return
            from joycon2link.ble.dongles import DongleSelectionError, choose_dongle
            from joycon2link.ble.radio import enumerate_usb

            try:
                devices = await asyncio.to_thread(enumerate_usb)
                choose_dongle(devices)
            except DongleSelectionError:
                hub.note("Auto: no supported dedicated adapter found. Trying Windows Bluetooth.")
            except (ImportError, OSError):
                log.exception("Auto: could not enumerate dedicated adapters")
            else:
                try:
                    await run_radio(cfg, hub, stop)
                    return
                except Exception:
                    if stop.is_set():
                        return
                    log.exception("Auto: dedicated adapter unavailable")
                    hub.note("Auto: dedicated adapter did not start. Trying Windows Bluetooth.")
        hub.dedicated = False
        if cfg.backend in {"auto", "winrt"}:
            from joycon2link.ble.winrt_radio import run_winrt_radio

            try:
                await run_winrt_radio(cfg, hub, stop)
                return
            except Exception:
                log.exception("Windows Bluetooth unavailable")
                hub.set_dongle("Windows Bluetooth unavailable")
                hub.set_banner("Open Setup to select a different Bluetooth connection.")
                await stop.wait()
        else:
            hub.set_dongle("USB grip and gamepads. Bluetooth scanning is off.")
            hub.note("Pair DualShock, Pro, and other pads in Windows Settings.")
            await stop.wait()

    try:
        await radio()
    finally:
        if feedback is not None:
            feedback.close()
        grip_usb.stop()
        watcher.stop()
        stop.set()
        pump_task.cancel()
        idle_task.cancel()
        await asyncio.gather(pump_task, idle_task, return_exceptions=True)
        hub.release_mouse_buttons()
        pads.close()
        if steam is not None:
            steam.stop()
        hub.on_grip_enumerated = None
        await asyncio.to_thread(cloak.shutdown)
        if server is not None:
            server.close()


async def console_main(cfg: AppConfig, hub: Hub) -> None:
    stop = asyncio.Event()

    async def printer() -> None:
        while not stop.is_set():
            text = format_status(hub.snapshot())
            sys.stdout.write("\x1b[H\x1b[2J" + text + "\n")
            sys.stdout.flush()
            await asyncio.sleep(0.25)

    printer_task = asyncio.create_task(printer())
    try:
        await _serve(cfg, hub, stop)
    except asyncio.CancelledError:
        raise
    except KeyboardInterrupt:
        stop.set()
    finally:
        stop.set()
        printer_task.cancel()


def run(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    config_path = None
    if "--config" in argv:
        index = argv.index("--config")
        config_path = argv[index + 1]
        del argv[index : index + 2]
    from pathlib import Path

    cfg = load_config(Path(config_path) if config_path else None)

    # Arm the fault log before anything heavy is imported. A native crash in the
    # BLE/USB layer otherwise kills the process with the text log stopping
    # mid-line and nothing written to say where it died.
    from joycon2link.diag import crashlog

    configured = getattr(cfg, "fault_log", True)
    if configured:
        crashlog.install(bundle_root() / cfg.log_path)

    configure_logging(cfg)
    if crashlog.is_armed():
        log.info("fault log armed; a native crash will dump stacks beside the log")

    if "--help" in argv or "-h" in argv:
        print(
            "JoyCon2Link\n"
            "  python -m joycon2link              window and system tray\n"
            "  python -m joycon2link --minimized  start in the tray\n"
            "  python -m joycon2link --console    text UI, no window\n"
            "  python -m joycon2link --list-usb   WinUSB devices this process can see\n"
            "  python -m joycon2link --config joycon2link.toml\n"
        )
        return 0

    if "--list-usb" in argv:
        from joycon2link.ble.radio import format_usb_listing

        print(format_usb_listing())
        return 0

    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        # Process lifetime. Windows releases the handle even on a crash.
        handle = kernel.CreateMutexW(None, False, r"Local\JoyCon2Link.Radio")
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == 183:
            ctypes.windll.user32.MessageBoxW(None, "JoyCon2Link is already running. Open it from the system tray.",
                                            "JoyCon2Link", 0x40)
            return 0
    hub = Hub(cfg)

    def start_direct_output() -> None:
        if "--lichii-direct" in argv or cfg.lichii_direct:
            try:
                hub.direct = LichiiDirect()
                log.info("Lichii Direct output enabled on 127.0.0.1:26771")
            except OSError:
                log.exception("Could not start Lichii Direct output")
    if sys.platform == "win32":
        from joycon2link.output.win_mouse import SendInputMouse

        hub.mouse_sink = SendInputMouse()
    # The window is the default. --console is the text UI, for a build machine
    # with no display and for anyone who prefers it.
    if "--console" in argv:
        start_direct_output()
        try:
            asyncio.run(console_main(cfg, hub))
        except KeyboardInterrupt:
            return 0
        return 0

    stop = threading.Event()

    def thread_main() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        aio_stop = asyncio.Event()

        async def watch() -> None:
            while not stop.is_set():
                await asyncio.sleep(0.05)
            aio_stop.set()

        async def both() -> None:
            watcher = asyncio.create_task(watch())
            try:
                await _serve(cfg, hub, aio_stop)
            finally:
                watcher.cancel()

        try:
            loop.run_until_complete(both())
        except Exception:
            log.exception("radio stopped")
            hub.note("radio stopped; see joycon2link.log")
        finally:
            loop.close()

    worker = threading.Thread(target=thread_main, name="joycon2link", daemon=True)

    def start_worker() -> None:
        start_direct_output()
        worker.start()
    try:
        from joycon2link.ui.gui import run_gui

        run_gui(
            hub,
            stop,
            start_worker=start_worker,
            start_minimized="--minimized" in argv,
            skip_setup="--skip-setup" in argv or "--console" in argv,
        )
    except Exception as exc:
        log.exception("window failed")
        print(f"Window failed ({exc}). Run again with --console.", file=sys.stderr)
        stop.set()
        return 1
    stop.set()
    if worker.is_alive():
        worker.join(timeout=6.0)
    return 0
