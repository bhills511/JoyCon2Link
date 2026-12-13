#!/usr/bin/env bash
set -euo pipefail
export QT_QPA_PLATFORM=offscreen PYTHONPATH="$PWD/src"
export XDG_CONFIG_HOME="${RUNNER_TEMP:-$PWD/build}/jc2l-check"
python -m PyInstaller --noconfirm --onedir -n JoyCon2Link --paths src \
  --collect-all bleak --collect-all dbus_fast --collect-all evdev --collect-all libusb_package \
  --collect-submodules bumble.transport --collect-submodules bumble.drivers \
  --hidden-import hid --hidden-import PySide6.QtSvg \
  --add-data 'src/joycon2link/ui/*.svg:joycon2link/ui' --add-data 'firmware:firmware' \
  --add-data 'patches:patches' --add-data 'LICENSE:.' --add-data 'NOTICE:.' package/linux/entry.py
unset PYTHONPATH
mkdir -p out
cp package/linux/README.md LICENSE NOTICE dist/JoyCon2Link/
cp patches/*.patch out/
cp package/linux/remove-direct.sh out/
dist/JoyCon2Link/JoyCon2Link --linux-check
dist/JoyCon2Link/JoyCon2Link --help
if test -d companion/upstream; then
  mkdir dist/JoyCon2Link/Direct
  cp companion/upstream/*.AppImage companion/upstream/SHA256SUMS dist/JoyCon2Link/Direct/
  mkdir out/Direct-source
  cp companion/upstream/*source.tar.gz companion/upstream/LICENSE.txt patches/*4247156.patch out/Direct-source/
fi
tar -C dist -czf out/JoyCon2Link-0.2.5-preview1-linux-x86_64.tar.gz JoyCon2Link
if test -d dist/JoyCon2Link/Direct; then mv dist/JoyCon2Link/Direct dist/companion-files; fi
mkdir -p root/{opt,usr/bin,usr/share/applications}
cp -a dist/JoyCon2Link root/opt/
ln -s /opt/JoyCon2Link/JoyCon2Link root/usr/bin/joycon2link
cat > root/usr/share/applications/joycon2link.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=JoyCon2Link Linux Preview
Exec=/opt/JoyCon2Link/JoyCon2Link
Icon=/opt/JoyCon2Link/_internal/joycon2link/ui/joycon2link.svg
Terminal=false
Categories=Game;Utility;
EOF
mkdir -p deb/DEBIAN
cp -a root/. deb/
cat > deb/DEBIAN/control <<'EOF'
Package: joycon2link
Version: 0.2.5~preview1
Architecture: amd64
Maintainer: JoyCon2Link contributors
Depends: libc6 (>= 2.35), libgl1, libegl1, libxkbcommon-x11-0, libxcb-cursor0, libxcb-shape0, libxcb-icccm4, libxcb-keysyms1, libx11-xcb1, fontconfig, libusb-1.0-0, libdbus-1-3, bluez
Description: Joy-Con 2 input and motion bridge for Linux (preview)
EOF
dpkg-deb --root-owner-group --build deb out/joycon2link_0.2.5~preview1_amd64.deb
mkdir -p rpm/{RPMS,BUILD,BUILDROOT,SPECS,SOURCES,SRPMS}
cat > rpm/SPECS/joycon2link.spec <<'EOF'
Name: joycon2link
Version: 0.2.5
Release: 0.preview1
Summary: Joy-Con 2 input and motion bridge
License: MIT
AutoReqProv: no
Requires: glibc >= 2.35, fontconfig, bluez, libusb1, libxkbcommon-x11, xcb-util-cursor, libglvnd-glx, libglvnd-egl
%global __os_install_post %{nil}
%global _build_id_links none
%description
JoyCon2Link Linux preview with bundled Python and Qt.
%install
mkdir -p %{buildroot}
cp -a %{_topdir}/../root/. %{buildroot}/
%files
/opt/JoyCon2Link
/usr/bin/joycon2link
/usr/share/applications/joycon2link.desktop
EOF
rpmbuild --define "_topdir $PWD/rpm" -bb rpm/SPECS/joycon2link.spec
cp rpm/RPMS/x86_64/*.rpm out/
mkdir deb-check rpm-check
dpkg-deb -x out/*.deb deb-check
(cd rpm-check && rpm2cpio ../out/*.rpm | cpio -idm --quiet)
for tree in deb-check rpm-check; do
  "$tree/opt/JoyCon2Link/JoyCon2Link" --linux-check
done
cp package/linux/README.md out/
(cd out && sha256sum *.tar.gz *.deb *.rpm *.patch *.sh > SHA256SUMS)
