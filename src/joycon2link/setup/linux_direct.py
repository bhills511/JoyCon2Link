"""Side-by-side installation of explicitly selected Linux Direct AppImages."""
from hashlib import file_digest
from pathlib import Path
from tempfile import NamedTemporaryFile
import os
import shutil
import uuid

NAME = "Lichii-Direct-4247156-Linux-x86_64.AppImage"


def managed_root():
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "joycon2link" / "direct"


def install(root, source, *, expected=""):
    if source.name != NAME or source.is_symlink() or not source.is_file():
        raise ValueError(f"Select {NAME} from the extracted GitHub package.")
    sums = source.with_name("SHA256SUMS").read_text(encoding="utf8")
    matches = [line.split()[0] for line in sums.splitlines()
               if len(line.split()) == 2 and line.split()[1] == NAME]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous SHA256SUMS entry.")
    if expected and expected != matches[0]:
        raise ValueError("This AppImage does not match the pinned preview build.")
    target = root / NAME
    root.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError("Remove the installed copy first. Its backup will be kept.")
    with source.open("rb") as src, NamedTemporaryFile(dir=root) as tmp:
        if os.fstat(src.fileno()).st_size > 1024**3:
            raise ValueError("AppImage exceeds the size limit.")
        header = src.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[8:11] != b"AI\x02" or header[18:20] != b"\x3e\0":
            raise ValueError("Expected a Linux x86-64 type 2 AppImage.")
        tmp.write(header)
        shutil.copyfileobj(src, tmp)
        tmp.flush()
        with open(tmp.name, "rb") as check:
            if file_digest(check, "sha256").hexdigest() != matches[0]:
                raise ValueError("Checksum mismatch. Download a fresh copy.")
        os.chmod(tmp.name, 0o700)
        os.link(tmp.name, target)
    return target


def remove(root):
    target = root / NAME
    if not target.is_file() or target.is_symlink():
        raise ValueError("No managed installation found.")
    backup = root / ("removed-" + uuid.uuid4().hex[:8] + "-" + NAME)
    target.rename(backup)
    return backup
