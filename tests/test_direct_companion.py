from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest
from joycon2link.setup import companion as c
from joycon2link.setup.direct_install import FILES, MARKER


def package(names=FILES, marker=MARKER):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name in names:
            archive.writestr(name, b"MZ" + marker if name == "lichii.exe" else b"data")
    return data.getvalue()


def fixture(monkeypatch, payload):
    monkeypatch.setattr(c, "open_https", lambda url: BytesIO(payload))
    return c.Release("0.2.5", sha256(payload).hexdigest())


def test_newer_compatible_release():
    expected = c.Release("0.2.10", "a" * 64)
    asset = dict(name=expected.asset, digest="sha256:" + expected.digest, state="uploaded")
    info = dict(tag_name="v0.2.10", assets=[asset], body="Direct protocol 1")
    assert c.compatible(info) == expected
    assert c.compatible(dict(info, prerelease=True)) == c.BUNDLED
    assert c.compatible(dict(info, draft=True)) == c.BUNDLED
    assert c.compatible(dict(info, body="Direct protocol 12")) == c.BUNDLED
    assert c.compatible(dict(info, tag_name="v../bad")) == c.BUNDLED
    assert c.compatible(dict(info, assets=[dict(asset, digest=None)])) == c.BUNDLED
    assert c.compatible(dict(info, tag_name="v0.2.4")) == c.BUNDLED
    assert expected.url.endswith("/v0.2.10/Lichii-Direct-0.2.10-Windows-x64.zip")


def test_isolated_install_and_shared_upgrade(tmp_path, monkeypatch):
    release = fixture(monkeypatch, package())
    root = tmp_path / "Direct builds"
    original = tmp_path / "original" / "user"
    original.mkdir(parents=True)
    save = original / "save"
    save.write_bytes(b"save")
    first = c.install(root, release)
    assert (first.parent / "user").samefile(root / "data")
    assert not (first.parent / "user" / "save").exists()
    second = c.install(root, c.Release("0.2.10", release.digest), original)
    assert (second.parent / "user" / "save").samefile(save)
    assert c.installed(root) == [second.parent, first.parent]
    with pytest.raises(FileExistsError):
        c.install(root, release, original)
    assert save.read_bytes() == b"save"


@pytest.mark.parametrize("payload", [package({"lichii.exe"}), package(marker=b"other"),
                                     package(FILES | {"../escape"})])
def test_invalid_package_leaves_no_install(tmp_path, monkeypatch, payload):
    release = fixture(monkeypatch, payload)
    with pytest.raises(ValueError):
        c.install(tmp_path, release)
    assert not list(tmp_path.iterdir())


def test_bad_hash_and_oversize(tmp_path, monkeypatch):
    release = fixture(monkeypatch, package())
    with pytest.raises(ValueError, match="SHA-256"):
        c.install(tmp_path, c.Release(release.version, "0" * 64))
    monkeypatch.setattr(c, "LIMIT", 10)
    with pytest.raises(ValueError, match="size limit"):
        c.install(tmp_path, release)
    assert not list(tmp_path.iterdir())


def test_failed_publish_preserves_shared_saves(tmp_path, monkeypatch):
    release = fixture(monkeypatch, package())
    original = tmp_path / "original"
    original.mkdir()
    save = original / "save"
    save.write_bytes(b"existing")
    real_link = c.link_user
    def fail_after_link(source, target):
        real_link(source, target)
        raise OSError("injected failure")
    monkeypatch.setattr(c, "link_user", fail_after_link)
    with pytest.raises(OSError, match="injected failure"):
        c.install(tmp_path / "versions", release, original)
    assert save.read_bytes() == b"existing"
    assert not c.installed(tmp_path / "versions")


def test_find_saved_config_and_portable(tmp_path):
    user = tmp_path / "user"
    user.mkdir()
    config = user / "config" / "qt-config.ini"
    exe = tmp_path / "lichii.exe"
    assert c.detect_users(str(config), str(exe)).count(user.resolve()) == 1


@pytest.mark.parametrize("shared", [False, True])
def test_remove_managed_without_touching_saves(tmp_path, monkeypatch, shared):
    release = fixture(monkeypatch, package())
    root = tmp_path / "managed"
    original = tmp_path / "original"
    original.mkdir()
    exe = c.install(root, release, original if shared else None)
    data = original if shared else root / "data"
    (data / "save").write_bytes(b"keep")
    backup = c.remove_managed(root, release.version)
    assert not exe.exists() and not c.installed(root)
    assert (data / "save").read_bytes() == b"keep"
    assert (backup / "user").samefile(data)
    backup.rename(exe.parent)
    assert c.installed(root) == [exe.parent]
    assert (exe.parent / "user" / "save").read_bytes() == b"keep"


def test_reject_unmanaged_and_path_escape(tmp_path):
    path = tmp_path / "0.2.4"
    (path / "user").mkdir(parents=True)
    exe = path / "lichii.exe"
    exe.write_bytes(b"MZ" + MARKER)
    for value in ("../original", "0.2.4", "."):
        with pytest.raises(ValueError):
            c.remove_managed(tmp_path, value)
    assert exe.exists()
