import hashlib
import pytest
from joycon2link.setup.linux_direct import install, remove, NAME


def test_direct_roundtrip(tmp_path):
    root = tmp_path / "managed"
    source = tmp_path / NAME
    blob = b"\x7fELF\x02\x01\0\0AI\x02" + bytes(7) + b"\x3e\0test"
    source.write_bytes(blob)
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"bad  {NAME}\n")
    with pytest.raises(ValueError):
        install(root, source)
    assert not list(root.iterdir())
    sums.write_text(f"{hashlib.sha256(blob).hexdigest()}  {NAME}\n")
    target = install(root, source)
    with pytest.raises(FileExistsError):
        install(root, source)
    assert target.read_bytes() == blob
    backup = remove(root)
    assert not target.exists() and source.read_bytes() == backup.read_bytes() == blob
