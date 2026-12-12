"""Inspect and install an explicitly selected Lichii portable build."""

from pathlib import Path
import shutil
import tempfile
import zipfile


MARKER = b"LICHII_JOYCON2LINK\0"
FILES = {"lichii.exe", "flyhigh.dll", "nx2_switches.txt", "license.txt"}


def supports_direct(executable: Path) -> bool:
    with executable.open("rb") as stream:
        if stream.read(2) != b"MZ":
            return False
        tail = b""
        while chunk := stream.read(1024 * 1024):
            block = tail + chunk
            if MARKER in block:
                return True
            tail = block[-len(MARKER):]
    return False


def install_direct(archive: Path, parent: Path) -> Path:
    destination = parent / "Lichii-Direct"
    if destination.exists():
        raise FileExistsError(f"{destination} already exists. Choose another folder.")
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        names = [entry.filename.lower() for entry in entries]
        if (len(names) != len(set(names)) or "lichii.exe" not in names
                or any(name not in FILES for name in names)
                or sum(entry.file_size for entry in entries) > 200 * 1024 * 1024):
            raise ValueError("Choose the Lichii Direct portable ZIP with its files at the top level.")
        with tempfile.TemporaryDirectory(dir=parent) as temporary:
            staged = Path(temporary) / "Lichii-Direct"
            staged.mkdir()
            for entry, name in zip(entries, names):
                with source.open(entry) as incoming, (staged / name).open("wb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
            if not supports_direct(staged / "lichii.exe"):
                raise ValueError("This executable does not advertise JoyCon2Link Direct.")
            staged.rename(destination)
    return destination / "lichii.exe"
