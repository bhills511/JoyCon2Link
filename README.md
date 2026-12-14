# JoyCon2Link

JoyCon2Link is an independent program. It is not affiliated with, endorsed by, or supported by Nintendo. Names of controllers are used only to say which hardware it talks to.

It feeds those controllers to PC games and to Switch emulators (Eden, Lichii, and other yuzu-family builds) as a virtual Xbox pad plus a motion stream on `127.0.0.1:26760`.

## Version 0.2.4

This release keeps the 0.2.3 controls and Lichii Direct protocol. Dedicated Bluetooth adapters now stagger simultaneous Joy-Con connections, retry a failed initial setup sooner, and respond to a new wake signal during a retry delay. The second controller can take about three seconds longer to connect. The 7.5 ms option remains available.

After an extended idle period, the left controller sometimes lost its Bluetooth link shortly after reconnecting in hardware tests. If that happens, press a regular button on the affected controller to wake it again. The Reporting tab can prepare a GitHub issue for you to review. Help lists confirmed and unconfirmed adapters separately.

## Quick setup

1. Open **Connection setup**. Leave **Auto (recommended)** selected to try a detected supported dedicated adapter first and fall back to Windows Bluetooth if the adapter cannot start. Choose Windows Bluetooth explicitly to use the Windows-selected receiver, or select a dedicated adapter from the detected options.
2. Pair one Joy-Con at a time. For Windows Bluetooth, hold **SYNC** and add it through Windows Bluetooth settings. For a dedicated adapter, click **Pair controller** in JoyCon2Link and hold **SYNC**.
3. Check that both controller cards respond to buttons and motion before opening a game. If a receiver starts but the controllers never report, open **Connection setup** and choose another available path. The app keeps the active adapter during normal play.
4. For a compatible Lichii build, enable **JoyCon2Link Direct output** in the wizard and **JoyCon2Link Direct** under Lichii **Settings → Controls → Advanced**. Restart Lichii to start the receiver. In Lichii's Player 1 controls, use **Join Joy-Cons on P1** or **Split Joy-Cons across P1 and P2**. The default toggle is **Minus + left stick click** on the left Joy-Con. For Manual/DSU use **Emulator setup** instead.

Open **Emulator setup → Install or update Lichii Direct** to download a verified Windows build. No compiler or source patch is required. The installer checks the latest GitHub release when you click the button. If the latest release has no compatible Direct asset, new installations can use the pinned 0.2.4 build.

Each version lives under `%LOCALAPPDATA%\JoyCon2Link-Direct`. Direct versions use a separate data folder by default. You can select an existing Lichii user folder instead. This creates a directory junction, so both programs can change the same settings and saves. Back up shared data first and run only one copy at a time. Opening an older version rolls back the program, not your saves.

Select **Open folder**, run `lichii.exe`, enable Direct in JC2L and in Lichii under **Controls → Advanced**, then restart Lichii. **Check existing Lichii** and **Install Lichii Direct from ZIP** remain available in the connection wizard. Use only trusted archives.

For a dedicated adapter, **Set up dedicated adapter with Zadig** opens an Akeo-signed copy of Zadig you already have, or opens the official download page. In Zadig, select the dedicated adapter's Bluetooth interface and choose WinUSB. Windows-managed BLE needs no driver change.

The connection paths are:

1. **Low latency.** A dedicated USB Bluetooth dongle on a Realtek **RTL8761B / RTL8761BU** (the TP-Link UB500, USB `2357:0604`, or a generic board at `0BDA:8771`). [Zadig](https://zadig.akeo.ie/) replaces that dongle's Bluetooth driver with WinUSB, and [Bumble](https://github.com/google/bumble) asks the controller for **7.5 ms**. After that, the dongle is not normal Windows Bluetooth: headphones and mice on it stop until you put the vendor driver back (the wizard lists the Device Manager steps). The **RTL8821CU** (Archer T2UB Nano, `2357:013C` / `0BDA:C820`) did **not** work.
2. **Windows Bluetooth (BLE).** Use the receiver managed by Windows (`radio.backend = "winrt"`). No driver replacement is needed. Windows selects the adapter and connection interval. Windows 10 and 11 hardware coverage still needs validation across receivers.
3. **Pads only.** DualShock 4 (`054c:05c4`, `054c:09cc`), DualSense (`054c:0ce6`, `054c:0df2`), Switch Pro and Joy-Con 1 (`057e:2009`, `2006`, `2007`), and common Switch-mode pads (PowerA, HORI, PDP, 8BitDo) pair in Windows Settings (`radio.backend = "hid"`). No Zadig and no Joy-Con 2 radio. Extra ids go in `[hid] allow`. Microsoft `045e` devices and anything whose instance path is ViGEm, `ROOT`, or an XInput `&IG_` node are never opened, so the virtual Xbox pads this program creates cannot spawn more of themselves.

ViGEmBus, installed once from <https://github.com/nefarius/ViGEmBus/releases>, is what creates the virtual Xbox pad. HidHide is optional. Each HID pad card has “Hide original from games (HidHide)”, off until you turn it on. It allow-lists this program and hides that physical device. If HidHide is not installed, the card says so and leaves the pad visible.

In Direct mode, select Settings → Mouse → Game to send physical optical counts to patched Lichii. Automatic mode follows the active game mouse session. Windows cursor mode and Manual output can send desktop mouse events.


## What was checked on hardware, and what was not

Joy-Con 2 controllers on a TP-Link UB500 (RTL8761BU, USB `2357:0604`, WinUSB + Bumble `driver=rtk`, firmware `rtl8761bu_fw.bin` / `rtl8761bu_config.bin`) negotiate **7.5 ms** on both hands. Auto-detect prefers that chip. An RTL8821CU can still be selected by USB id, and the log says that chip did not work.

| Piece | Status |
| --- | --- |
| Common-report parsing (buttons, 12-bit sticks, IMU at `0x30`) | Unit-tested against the public layouts |
| Advertisement product IDs (`0x2066` right, `0x2067` left, `0x2069` pro) | Unit-tested |
| Accel map `(-x, -z, +y)` | **Hardware-checked.** Flat reads wire `y=-1`, tip-up reads `z=+1`, SL/SR rail down reads `x=+1` on L and `-1` on R |
| Gyro map `(+x, -z, +y)` | **Hardware-checked.** Yuzu/Eden `udp_client` uses gyro `(pitch, roll, -yaw)` and accel `(x, -z, y)`, so DSU roll/yaw are opposite the right-hand rule. The other sign caused phantom punches in Switch Sports |
| Gyro scale `2000/32767` °/s per LSB | From joycon2android's measurement. joycon2cpp publishes `360/48000` instead (`motion.gyro_dps_per_lsb = 0.0075` if motion is about 8× too fast) |
| Gyro bias window (240 still samples, 2.4 °/s) | Unit-tested |
| DSU packet layout, CRC, and a live UDP client that only receives its own slot | Unit-tested on loopback |
| Dongle picker prefers `2357:0604` / `0bda:8771` (RTL8761BU) and does not auto-select an RTL8821CU | Unit-tested. The 7.5 ms link on a UB500 was checked on hardware. The 8821CU was not a working link |
| Shipped Realtek firmware | Redistributable in binary form under `NOTICE` and `firmware/LICENCE.rtlwifi_firmware.txt`. Not a MIT file |
| Optical mouse bytes at common-report `0x10`, Windows Bluetooth GATT session, sideways grip, DS4/Pro motion axes, rumble and lamp commands | **Not confirmed on this hardware.** See the module notes |
| Bumble on the UB500, both Joy-Cons at 7.5 ms | **Checked on hardware** |

Command `0x15` (the console's pairing write) is never sent. A bad `0x15` can replace the Switch's pairing entry. Because of that, a Joy-Con will not wake this PC with a normal button press. Hold **SYNC** until the LED starts searching, each time you want it to connect, including after a drop.

## The dongle

Use this only for the low-latency path. WinUSB takes the dongle off Windows Bluetooth.

| | RTL8761BU (use this) | RTL8821CU (did not work) |
| --- | --- | --- |
| Example | TP-Link UB500 | Archer T2UB Nano |
| Chip | Realtek RTL8761B / RTL8761BU | Realtek RTL8821CU |
| USB ids | `2357:0604`, `0BDA:8771` | `2357:013C`, `0BDA:C820`, `0BDA:B820`, `0BDA:C82A` |
| What to bind | The Bluetooth interface, driver **WinUSB** | Do not pick this for a new setup |

Bluetooth 4.2 is enough for a 7.5 ms interval. It has no 2M PHY, so the link stays on 1M. Data Length Extension (a 4.2 feature) is requested at 251 bytes / 2120 µs.

Bumble 0.0.236 knows `2357:0604` and does **not** know `2357:013C` or `0BDA:C820`. The program forces `driver=rtk` and then matches the chip from the HCI version (LMP subversion `0x8821`, HCI revision `0x000C`, version `0x08`), which selects `rtl8821c_fw.bin` and `rtl8821c_config.bin`. Those files are in `firmware/` and are Realtek's, under `firmware/LICENCE.rtlwifi_firmware.txt`, not the MIT license.

While WinUSB owns the T2UB's Bluetooth interfaces, Windows cannot use that radio. Mice and headsets keep working on the 5.4 adapter. The T2UB's Wi-Fi keeps working only if you do **not** replace MI_02 or the parent "USB Composite Device".

## Zadig: Bluetooth only

1. Plug in the Archer T2UB Nano. Leave the Bluetooth 5.4 adapter on its Realtek/Windows driver. If you are unsure which device is which, unplug the 5.4 adapter until this section is done, then plug it back.
2. Install [Zadig](https://zadig.akeo.ie/) (2.8 or later).
3. **Options → List All Devices.**
4. In the dropdown, find the T2UB's Bluetooth function. Check the USB ID shown under the dropdown:
   - Accept `0BDA C820` or `2357 013C`.
   - Reject `2357 0604` and `0BDA 8771`. That is the 5.4 adapter.
5. The composite device has three interfaces. You want the Bluetooth ones, not Wi-Fi:
   - **Interface 0 (`MI_00`)** — Bluetooth, class Wireless Controller (`E0/01/01`), three endpoints. This is the HCI interface. Replace its driver with **WinUSB**.
   - **Interface 1 (`MI_01`)** — Bluetooth SCO, same class, two endpoints. If Zadig lists it separately, replace it with WinUSB too. BLE does not use SCO, and the program keeps going if Windows still owns it, but a failed claim on some stacks aborts the open.
   - **Interface 2 (`MI_02`)** — Wi-Fi. The name is usually "802.11ac", "Wireless LAN", or "RTL8821CU". **Do not select it.** Leave the Realtek network driver.
   - **USB Composite Device** (the parent, no `MI_xx`) — **do not select it.** Replacing the parent takes Wi-Fi and Bluetooth together.
   - Windows often folds MI_00 and MI_01 into one Bluetooth devnode whose hardware id ends in `MI_00`. Replacing that one devnode is the right move. Confirm the id is `2357:013C` or `0BDA:C820`, not `2357:0604`.
6. The right-hand driver box should say **WinUSB**. Click **Replace Driver** and wait until it finishes. Repeat for MI_01 only if it was a separate entry.
7. In Device Manager, View → Devices by connection. Under the T2UB you should see WinUSB on the Bluetooth function and the Realtek Wi-Fi adapter still present. Wi-Fi should still connect.

`JoyCon2Link.exe --list-usb` prints what libusb can enumerate. The T2UB line is marked as a candidate and should list an `e0/01/01` interface (`MI_00`). A `2357:0604` line may also show up; it is marked DENIED and the program will not open it. If the T2UB line has only a vendor-class interface (`ff/ff/ff`, `MI_02`) and no `e0/01/01`, WinUSB was applied to Wi-Fi instead of Bluetooth. Put that interface back, then bind MI_00.

## Put the Windows driver back

Do this if Wi-Fi died, if you replaced the wrong device, or if you want the T2UB's Bluetooth back on Windows.

1. Device Manager → **View → Devices by connection**.
2. Expand the T2UB (or "USB Composite Device" that appeared when you plugged it in).
3. Right-click the entry whose driver is WinUSB and whose hardware id is `USB\VID_2357&PID_013C&MI_00` or `USB\VID_0BDA&PID_C820&MI_00` (and MI_01 if you changed that one). **Uninstall device.**
4. If a checkbox says **Delete the driver software for this device**, check it. That removes the WinUSB binding Zadig installed for that interface. Do not uninstall the Wi-Fi adapter (`MI_02`) unless you also replaced that by mistake; if you did, uninstall only that WinUSB instance the same way.
5. Unplug the T2UB, wait five seconds, plug it back in.
6. Windows should load the TP-Link / Realtek Bluetooth driver again. If the radio does not come back, install the Archer T2UB Nano driver package from TP-Link (the Windows 10 package includes both Wi-Fi and Bluetooth) and reboot once.
7. The 5.4 adapter, if you never changed it, needs nothing. If you did change it, repeat steps 3–6 on `USB\VID_2357&PID_0604` and then install the UB500 / "Bluetooth 5.4" driver, or use Device Manager → Update driver → Search automatically.

Zadig has no separate "undo" button. Uninstalling the WinUSB device and deleting its driver software is the undo.

## Run it

Install [ViGEmBus](https://github.com/nefarius/ViGEmBus/releases) once (the x64 setup). `vgamepad`, if you run from source, can install it too; accept the installer.

From a built folder:

```bat
JoyCon2Link.exe
JoyCon2Link.exe --console
JoyCon2Link.exe --list-usb
```

From source, on the same PC, with Python 3.11 or 3.12 x64:

```bat
py -3 -m pip install -e ".[win]"
py -3 -m joycon2link
```

The window is the normal way to run it. The system tray is always there: closing the window or minimizing it hides to the tray (both can be turned off under Settings). The tray menu shows or hides the window, a one-line connection summary, Recalibrate, the saved grip switch, and Quit. Settings → Start minimized and Start with Windows are optional; the startup entry launches `JoyCon2Link.exe --minimized`. `--console` is the text UI and does not open the window.

Hold **SYNC** on the right Joy-Con, then the left, or press **Pair**, until each card shows a negotiated interval near **7.5 ms** and a report rate around **100 Hz or higher** (133 Hz is one report per 7.5 ms event). Jitter of a few milliseconds is normal. A steady ~16 Hz with a 60 ms interval means the link did not take the update; the log will say the controller rejected it and which fallback was used. Axis maps, stick deadzone, the DSU port, and the recalibrate hold live under Settings and are written back to `joycon2link.toml`. The DSU port is picked up on the next start.

Rest both controllers on a table for about two seconds. The gyro line changes from `learning` to `locked`.

To recalibrate after you move the desk: hold **Capture** on the left Joy-Con, **C** on the right, either, or both, for the time under Settings (about 2 seconds, from 0.5 to 5). The window counts down from 3 while the controllers tick and the player lights blink. Set them flat. They sample for about a second, replace the gyro bias, and treat that pose as flat. A distinct rumble means they moved and nothing was saved. Past the hold, Capture and C stop reaching the game unless "Keep sending Capture / C" is on. The tray's Recalibrate item skips the hold and starts the countdown. The right-hand C button is the common-report bit named CHAT; confirm that on your firmware if C does not arm the gesture.

A left and a right Joy-Con in **dual** mode (the default) share one virtual Xbox 360 pad: the combined target is created when a dual-mode controller is connected and removed when none remain. A Joy-Con set to sideways, and each DualShock or Pro pad, gets its own target keyed by address. That target is removed when the controller leaves sideways mode, disconnects, or the app exits. Reconnecting reuses it. A sideways left Joy-Con plus a dual right Joy-Con is two targets (the right hand on the combined pad, the left on its own), not a third idle pad.

The window does not open a console. Settings → “Show a console window” calls AllocConsole; turning it off calls FreeConsole. The tray item “Open log file” opens `joycon2link.log`. The Windows startup entry launches the windowed exe with `--minimized`.

A left and a right Joy-Con in **dual** mode (the default) become one virtual Xbox 360 pad: left stick, d-pad, L/ZL, minus, and capture from the left; right stick, face buttons, R/ZR, plus, and home from the right. The letter on the Joy-Con is the Xbox letter, so Eden's default Xbox profile matches. `output.virtual` can be `ds4`, `both`, or `none`. On a DS4, vgamepad's Y byte runs the other way and is flipped for that output only. If a DS4 profile still feels upside down, use `xbox360`.

A Joy-Con pair has a one-click layout on its card, in the tray, and on an optional hotkey (`players.hotkey`, empty until you set one, for example `ctrl+alt+j`). **Dual = P1** is one virtual pad. **L = P1, R = P2** and **R = P1, L = P2** put each Joy-Con sideways on its own pad. P1 is always the first Xbox 360 pad and DSU slot 0. P2 is always the second pad and slot 1. Changing the preset unplugs those pads and creates them again in that order. In dual mode the combined controls ride slot 0's packet, and both Joy-Cons send their own motion: the right one on slot 0 and the left one on slot 1 by default, or the other way round when `players.dual_motion` is `left`. The window's Emulator setup page states the same mapping. JoyCon2Link does not edit emulator files. Dual and Sideways still appear on Joy-Con cards only; a DS4, DualSense, Pro, or other pad has no grip mode.

The live cards draw each controller (Joy-Con 1, Joy-Con 2, a pro-style pad, a DS4, or a plain gamepad) and light the buttons from the report. Sticks show a deadzone ring. Analog triggers fill. A DS4 touchpad shows the touch points. A small box in the corner follows the mapped gyro and accel, and Recenter runs the same recalibrate as the rest of the window. The drawing updates at 60 fps while the window is open and stops when it is hidden or in the tray. Each HID card can also capture 30 seconds of raw reports into a file next to the log. Unknown pads are decoded from the HID report descriptor when hidapi can read it, otherwise from a short guess, and the first reports are written to the log with their id and length. That PDP layout (`0e6f:0186`) is not a Nintendo report and is not confirmed on hardware yet.

**Sideways / split**, chosen per Joy-Con in the window (saved under `[modes]`), makes that Joy-Con its own horizontal controller: its own ViGEm pad and its own DSU slot. The stick turns 90° (opposite directions on L and R) so a push toward the SL/SR rail is up. Face buttons follow that same turn, and SL/SR are the bumpers. Accel and gyro are rotated, from the checked body frame, so a Joy-Con lying sideways with the rail as the nose looks to the emulator like a normal pad lying flat. Dual stays the default, including for Eden's Dual Joycons motion slots. The sideways grip itself still needs a pass on hardware; the poses it is built from are the checked ones. In dual mode both Joy-Cons are sent the player-1 lamp pattern. In sideways mode each gets its own player number (right is player 1, left is player 2 when both are split). The pattern is sent again after every reconnect and after the recalibrate blink. The lamp command is the one this project already writes; which LEDs a Joy-Con 2 lights for it is not confirmed on hardware. `dsu.sideways_single` is the older motion-only rotation for a lone Joy-Con and does nothing while a Joy-Con is set to sideways.

## Single Joy-Con, held upright

**Single / upright**, chosen per Joy-Con in the card's Mode box (saved under `[modes]` as `single`), gives that Joy-Con its own virtual pad and its own DSU slot with nothing turned: the stick stays the pad's left stick, the face cluster keeps its letters, and accel and gyro reach the emulator in the console frame. That is the grip a racket or bowling game expects, and it is the one difference from sideways, which rotates the stick, buttons and motion 90° so the rail becomes the top edge.

It is a per-device choice rather than a pair preset, so picking a player layout in the tray leaves an upright Joy-Con alone. For two players in a motion game such as Nintendo Switch Sports Resort, put both Joy-Cons in Single, pick **L = P1** so the left hand is player 1, and in Lichii set Controller 1 to `Xbox 360 Controller 0` with `Motion 1` bound to `cemuhookudp` on pad 0, and Controller 2 to `Xbox 360 Controller 1` with `Motion 1` on pad 1. Turn Lichii's own `enable_joycon_driver` off: this program already owns the radio, so the emulator must not try to open the Joy-Cons itself. The pad numbers are what a game binds to, which is why a target now outlives its controller for a few minutes instead of vanishing on a one-second reconnect.

## A saved grip, and switching to it without the mouse

The sideways grip that works for kart is worth keeping. In Settings, **Save current grip as kart** writes the layout, both sideways turns, both steering axes, and both invert flags under `[profiles.kart]` with `active_profile = "kart"`. It names whatever is on screen at that moment, so set the grip the way you play first, then save it. A fresh `kart` profile is also the one the tray item and the hold gesture switch to.

**Switch grip hold** takes SL+SR held on either Joy-Con for 1.5 s (0.4 to 4.0, under Settings) as a request to swap between one combined pad and the saved `kart` profile. The same press again swaps back. SL+SR are the two buttons on the rail that only do anything while the Joy-Con is sideways, so holding both is deliberate in either grip and never happens while driving. Capture / C or stick click can be chosen instead. The bits are read before the sideways remap, so the gesture works the same in both grips. JoyCon2Link cannot see the console's SYNC button, so this is the closest thing to it. The tray menu carries the same switch as **Switch to game profile (kart)**, which becomes **Switch to one combined pad** while a profile is active; the tray shortcut is the way to do it while the window is hidden.

Pro Controller 2 over the Bumble radio is recognized (`0x2069`, community id) and uses the same common report. That path is not hardware-checked.

DualShock 4, a Switch Pro, and Joy-Con 1 pair through Windows Bluetooth or USB, not the UB500. JoyCon2Link reads them with hidapi at the same time as the Bumble radio and sends them to ViGEm and DSU. A full pad (DS4, Pro, most third-party clones) gets its own virtual pad and DSU slot. A report with no IMU still drives buttons and sticks; the motion fields stay empty. After the first session the address is remembered. On the next launch, and after a drop, the program connects again and resends init (report mode, IMU, vibration, player lamps) for classic Switch HID. Joy-Con 2 on the UB500 is remembered too and the radio retries a direct connect. It still never sends pairing command `0x15`. A Joy-Con 2 that only wakes for a host it is bonded to will not reconnect until it is put in SYNC; that is the controller firmware. DS4 and Pro motion-axis maps are the published ones and are **not** checked on hardware here. Each HID card reads on its own thread, blocking inside hidapi, and rumble or init writes use a second handle when the device allows one. The log prints that pad's report rate. Nintendo init reports are sent only to Nintendo HID devices, not to a third-party pad. HidHide stays off until the card's checkbox is on.

Config is `joycon2link.toml` next to the program. Slots, interval, gyro gain, and the axis maps are in there.

## Eden and Lichii

Both are yuzu-family. Motion does not travel on the virtual pad. It travels on the DSU server at `127.0.0.1:26760`. With **Dual = P1**, slot 0 is the combined pad and the right Joy-Con's motion (the left one if `players.dual_motion` is `left`), and slot 1 carries the other Joy-Con's motion. With a split preset, slot 0 is P1 and slot 1 is P2. Map Xbox 360 Controller 1 plus slot 0 to player 1, and controller 2 plus slot 1 to player 2, once. The in-app Emulator setup page says the same thing.

1. Start JoyCon2Link and confirm both hands are up. Leave the pair on **Dual = P1** for one player, or pick **L = P1, R = P2** / **R = P1, L = P2** for two.
2. Emulation → Configure → Controls → Advanced (or the UDP / cemuhook section, depending on the build). Enable the cemuhook client and set the server to `127.0.0.1:26760`.
3. For one player, set controller type **Dual Joycons**. Buttons and sticks come from Xbox 360 Controller 1. Motion for that player is UDP slots **0 and 1** (right hand on 0 and left hand on 1 by default, swapped with `players.dual_motion`), so map Motion 1 and Motion 2 to them. Do not point buttons at the UDP device.
4. For two players, map player 1 to Xbox 360 Controller 1 and UDP slot 0, and player 2 to Xbox 360 Controller 2 and UDP slot 1. A pad index is `client * 4 + slot`. With this program as the only server, the pad index is the slot.
5. Turn motion on. Tilt the Joy-Con that owns that slot. Lichii uses the same screens. There is nothing Lichii-specific to install, and this program does not write the emulator's config.

If an emulator subscribes to "all controllers", it may overwrite its pad with every packet and ignore the slot. This server only sends a slot to a client that asked for that slot (or that asked for every slot). Point each hand at its own pad index.

Dolphin on a Wii Remote is a different mapping. A pair should stay in the body frame (`sideways_single` stays `off`, and both Joy-Cons stay in dual mode). The shipped `gyro_map` is the one Switch Sports agreed with. If a different game's horizontal aim is backwards, flip only the middle entry (`-z` to `+z`).

## Build a Windows folder

The executable has to be built on Windows. PyInstaller does not cross-compile, and this tree was tested on Linux.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
```

That installs the package, runs the tests, and writes `dist\JoyCon2Link\`. Copy the whole folder. It includes `firmware\`, `joycon2link.toml`, and `JoyCon2Link.exe`. The PC that runs it does not need Python. It does need the ViGEmBus driver and the Zadig step above.

To refresh firmware later: `py -3 scripts\download_firmware.py`.

## Pairing the Joy-Con 2 to this PC

A console owns a controller through a single bond slot: it writes its own Bluetooth address and a long-term key into the controller, and the controller then wakes and reconnects to that address only. That is why a pad bonded to a Switch has to be put in SYNC to reach anything else.

`[pairing] claim_host = true` (the default, and the **Take over pairing** box in Settings) runs the same four-step `0x15` handshake this program opens a session, so a woken Joy-Con 2 connects here the way it would connect to a console. The keys are the console's fixed public key and the controller's reply; the long-term key is their XOR. The steps are logged with the controller's raw replies, so a firmware that answers differently shows up in `joycon2link.log` instead of failing silently.

The handshake only finishes when the controller answers step 2 with its key. If it does not — a pad that is not advertising in SYNC mode, or a reply this code does not recognise — nothing is written and the bond stays where it was.

There is one slot. Taking it over means the console needs SYNC to get the pad back. The console address we saw in the advertisement is saved under `[pairing.console]` first, next to our own address under `[pairing.host]`, so it can be handed back later. Joy-Con 2 also keeps a separate storage step (`0x03/0x07`, `0x03/0x09`) that is not implemented here yet; if a pad still wakes against its old host after a claim, that step is what is missing.

## A link that goes quiet

A Joy-Con that falls asleep can leave the connection open from the radio's side while no reports arrive, which looks like a controller that is connected but does nothing. The app now counts the seconds since the last report and tears the link down after `link.stale_after_s` (5 s by default), so the reconnect loop starts a fresh connection instead of sitting on a dead handle. Set it higher if a controller ever gets disconnected mid-play; the reports arrive every 7.5 ms, so anything above two seconds is generous.

## Logs and a bad stick

`joycon2link.log` sits next to the program.

Switch-protocol sticks report Y upward, and the DSU byte and the Xbox thumb use the same sign, so nothing is negated. A pad wired the other way gets per-stick **Invert X** / **Invert Y** on the Calibrate sticks page, saved under `[stick_cal]`.

If the sticks sit on a rail or ignore the centre, the report layout your controller sends may be the one joycon2cpp documented (`stick_offset = "0x08"`) instead of the default `0x0A`. IMU offsets agree across those write-ups; only the stick base is in doubt, and the default follows the hardware measurements in joycon2android.

If the rate is high in the window but a game still drops single-frame taps, `buttons.min_hold_ms` (default 34) is the hold that keeps a press visible for two 60 Hz frames.

## Credits

Protocol details come from public research:

- [ndeadly/switch2_controller_research](https://github.com/ndeadly/switch2_controller_research) (`bluetooth_interface.md`, `hid_reports.md`)
- [JoeGeC/joycon2android](https://github.com/JoeGeC/joycon2android) (`docs/protocol.md`, `docs/dsu-motion.md`)
- [TheFrano/joycon2cpp](https://github.com/TheFrano/joycon2cpp)
- [joy2-protocol](https://docs.rs/joy2-protocol) / libjoy2
- Cemuhook UDP: [v1993/cemuhook-protocol](https://v1993.github.io/cemuhook-protocol/)

A previous Windows app (Joy2Win) rode the normal Windows BLE stack, which is the path this program replaces. Its source zip was not in this tree, so the code here is new. The 34 ms press hold, the gyro gain setting, and the report-rate readout follow behaviour described from that app. The Bluetooth host is Bumble.

## License

JoyCon2Link's own code is licensed under MIT. See `LICENSE`. Bundled third-party components retain their own licenses.

Realtek firmware in `firmware/` is not MIT. Binary redistribution is allowed by `firmware/LICENCE.rtlwifi_firmware.txt` if the copyright notice and disclaimer travel with it. Those are copied in `NOTICE`. The files are `rtl8761bu_fw.bin`, `rtl8761bu_config.bin`, `rtl8821c_fw.bin`, and `rtl8821c_config.bin`. Do not reverse engineer them, and do not use Realtek's name to promote this program. If a copy is missing, `python scripts/download_firmware.py` fetches the same linux-firmware blobs.


### JoyCon2Link 0.2.4 and Lichii Direct

[One combined source patch](patches/Lichii-JoyCon2Link-Direct.patch) includes
[PR #3421](https://github.com/zortos293/Lichii/pull/3421), synchronized mapping capture,
and the optical mouse changes. The installer includes this same file in
`_internal/patches`. Start with a clean matching Lichii build 650 source tree.
Run `git apply --check <patch-path>`, then `git apply <patch-path>` and rebuild.
Do not stack older Direct or Motion Preview patches. To use a precompiled
companion, choose **Install or update Lichii Direct** in Emulator setup.

### Lichii Direct with Steam open (Grip Preview 9)

Many people keep Steam open and start Lichii from Steam as a non-Steam game, for the library
and the Steam overlay. Two changes make that work with Lichii Direct:

**Lichii side.** [Lichii-JoyCon2Link-Direct-JC2L-friendly-SDL.patch](patches/Lichii-JoyCon2Link-Direct-JC2L-friendly-SDL.patch)
applies on top of `Lichii-JoyCon2Link-Direct.patch`. Only while **JoyCon2Link Direct** is enabled
in Lichii (Settings → Controls → Advanced), Lichii tells SDL in code, before SDL starts, to leave
the Joy-Con 2 hands alone (`SDL_JOYSTICK_HIDAPI_SWITCH2=0`, and `0x057E/0x2066,0x057E/0x2067`
added to `SDL_HIDAPI_IGNORE_DEVICES` and `SDL_GAMECONTROLLER_IGNORE_DEVICES`; USB and Bluetooth
use the same IDs). This works however Lichii is launched, including from Steam. Without it,
Lichii's SDL holds the hands' USB vendor interface while they sit in the charging grip, and
JoyCon2Link cannot set the player LEDs or start USB motion. With Lichii Direct off, Lichii behaves
exactly as stock. Lichii sets SDL up once per start, so a change to the setting applies after
restarting Lichii. While Direct is on, SDL's driver for other Switch 2 pads (Pro Controller 2,
NSO GameCube) is off too. The older `Lichii-Direct-JC2L-friendly.cmd` launcher (environment
variables) still works for launches outside Steam but is no longer needed with this build.

**JoyCon2Link side: focus hand-off** (Settings → General, "Hand off by focused window", on by
default, only used with Lichii Direct; `[players] focus_handoff`):

- Lichii (any process named `Lichii*`) in front: Lichii Direct gets the Joy-Cons. The virtual
  Xbox pad stays idle except Guide.
- Tap **Home**: the Xbox pad sends a Guide tap, so the Steam overlay opens over Lichii, and the
  full pad now drives the overlay while Lichii Direct goes neutral. Tap **Home** again to close
  the overlay and give control back to Lichii. If you closed the overlay another way (B, mouse),
  **hold Home** for about a second to return to Lichii without a Guide tap.
- **Capture + Home** sends HOME to Lichii (Switch HOME menu). When Steam is not running, Home
  just goes to Lichii.
- Any other window in front (Steam Big Picture, another emulator, a PC game): the Xbox pad is
  fully live and Lichii Direct is neutral (connected, no buttons, centred sticks, no motion).

With the hand-off on, the Xbox pad stays plugged in even when Steam is closed (unless "Xbox pad
with Lichii Direct" is set to Never), because the hand-off already prevents double input. In
Lichii keep player 1 on Lichii Direct, not the Xbox pad. The Steam overlay draws inside Lichii's
window and Steam has no public "overlay open" signal, which is why overlay mode follows Home taps.

Settings opens inside the main window. Shortcuts has independent Manual and
Direct choices. If both actions use SL + SR, Manual prioritizes the grip profile
and Direct prioritizes mouse mode. Lichii owns its own Join/Split hotkey.
The game target supports Automatic, Manual and Off. Start with the card
unchecked for automatic return to normal. A manual selection made during a
request lasts until release. A game can keep its sensor active between events.
Older receivers require manual activation. A short vibration signals mouse
changes when enabled. IMU tracing does not implement a new calibration service.

Direct disables simultaneous virtual gamepad output by default. To share
with other apps, enable it under General and restart. Steam Input may still
open a physical USB Joy-Con independently. If desktop controls fire when
charging, disconnect the data cable and use a separate charger.

Idle sleep pauses output after five minutes. Disconnect releases the link at
ten minutes of total inactivity. Both timers support Never. Press SYNC after
a full idle disconnect. Closing the window exits by default on new installs.
