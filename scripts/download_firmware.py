"""Download Realtek Bluetooth firmware under the linux-firmware licence.

The known-good dongle is an RTL8761BU (rtl8761bu_fw.bin). The RTL8821CU
blobs are kept for an explicit select only; that chip did not work.
Run this to refresh a missing file. Bumble loads whatever is in firmware/.
"""

from __future__ import annotations

import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "firmware"
BASES = [
    "https://anduin.linuxfromscratch.org/BLFS/linux-firmware/rtl_bt",
    "https://anduin.linuxfromscratch.org/sources/linux-firmware/rtl_bt",
]
FILES = (
    "rtl8761bu_fw.bin",
    "rtl8761bu_config.bin",
    "rtl8821c_fw.bin",
    "rtl8821c_config.bin",
)


def fetch(name: str) -> bytes:
    last = None
    for base in BASES:
        url = f"{base}/{name}"
        request = urllib.request.Request(url, headers={"User-Agent": "JoyCon2Link"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except Exception as exc:  # network or HTTP
            last = exc
            print(f"  {url} failed: {exc}")
    raise SystemExit(f"could not download {name}: {last}")


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        data = fetch(name)
        (ROOT / name).write_bytes(data)
        print(f"wrote {ROOT / name} ({len(data)} bytes)")
    for name in ("rtl8761bu_fw.bin", "rtl8821c_fw.bin"):
        blob = (ROOT / name).read_bytes()
        if not blob.startswith(b"Realtech"):
            raise SystemExit(f"{name} does not start with the Realtek epatch signature")
    print("firmware looks like a Realtek epatch image")


if __name__ == "__main__":
    main()
