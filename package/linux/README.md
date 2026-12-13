# JoyCon2Link 0.2.5 Linux preview • x86-64

This build is experimental. Hardware timing, Bluetooth wake, grip feedback and Steam Input need testing. The portable archive includes the optional Lichii Direct AppImage.

## Steam Deck and Arch

In Desktop Mode, extract the tar.gz archive to your home folder using Dolphin. Keep the entire JoyCon2Link folder together. Run the JoyCon2Link executable inside it. If needed, enable Is executable in Properties → Permissions. You can add this executable to Steam as a non-Steam game. Leave Proton disabled. This build uses native Linux libraries.

## Debian/Ubuntu and Fedora

On a recent x86-64 distribution use the .deb on Debian/Ubuntu or the .rpm on Fedora. Open it in your package manager. Launch JoyCon2Link from the application menu. The portable tar.gz is also available. Requires glibc 2.35 or newer, a graphical desktop with Qt-compatible system libraries, and BlueZ. No automatic driver changes.

## Lichii Direct installation

The separate Linux companion build targets glibc 2.39 or newer. In the portable package, choose Emulator setup and Install included Lichii Direct. For DEB and RPM, get the Lichii Direct artifact using the GitHub button in Emulator setup, extract the ZIP and choose its upstream AppImage from Install from AppImage. Keep SHA256SUMS beside it. You can also use the portable archive if AppImage support is unavailable. The Remove Direct button backs up the managed AppImage only. No game files are included.

## USB charging grip

Use a USB data cable and attach either or both hands. The app reads USB input per hand when your Linux user has access to the HID devices. Choose HID gamepads only to leave Bluetooth scanning off. Disable USB preference in settings to use wireless while charging. Linux hardware support is experimental. USB feedback and multiple grips are not supported. The USB reports do not set Bluetooth timing.

## First test

1. Turn Bluetooth on. Start JoyCon2Link with System Bluetooth (BlueZ). Hold SYNC on one controller and check its card before connecting the other.
2. Test sticks, Up + Left, buttons, motion, split and join. Disconnect and try a regular wake. If needed use SYNC. BlueZ does not take over console bonds or force a 7.5 ms interval.
3. Use the Linux gamepad and DSU motion on 127.0.0.1 port 26760 for ordinary emulators. Virtual controllers require write access to /dev/uinput. Check with `test -w /dev/uinput && echo ready`. Avoid running the app as root. Manual desktop mouse injection and virtual gamepad force feedback are unavailable.
4. For Lichii Direct enable Direct output only with a patched build. The Windows ZIP will not work. The companion source patch ending in 4247156 is for zortos293/Lichii commit 4247156db593be55d982d2fe989cdbe1eaefa2b6. The unsuffixed patch targets build 650. Use a clean tree and run `git apply --check <patch>`, then `git apply <patch>` and build per Lichii's Linux instructions. Apply only one patch. Direct uses localhost ports 26771 and 26772.
5. A dedicated adapter is optional and experimental. Use only a spare supported USB radio with an available Bluetooth interface and libusb access. Do not detach the built-in Steam Deck radio.

## Remove Direct

For an unmodified emulator, switch off Direct in JC2L and restart both programs. For a separate Direct build, return to your original executable. Keep your user data. If you applied a source patch, run `bash remove-direct.sh /path/to/lichii` from this package directory to check, then repeat with `--apply` as the second argument. Rebuild Lichii afterward. Only exact, reversible patches are accepted.

Configuration and logs live in $XDG_CONFIG_HOME/joycon2link or ~/.config/joycon2link. Use Reporting for test results. Include the distribution, controller models, adapter, timing and whether reconnect worked. Run `./JoyCon2Link --linux-check` from the extracted folder for a basic GUI and module check.
