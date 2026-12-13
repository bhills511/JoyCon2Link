"""Versioned, opt-in Direct installs. Never overwrite an emulator or user directory."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from .direct_install import FILES, install_direct, supports_direct

REPO = "zcozns-maker/JoyCon2Link"
LIMIT = 100 * 1024 * 1024


@dataclass(frozen=True)
class Release:
    version: str
    digest: str

    @property
    def asset(self):
        return f"Lichii-Direct-{self.version}-Windows-x64.zip"

    @property
    def url(self):
        return f"https://github.com/{REPO}/releases/download/v{self.version}/{self.asset}"


BUNDLED = Release("0.2.4", "b9ffcf64ee86490e7bba303036d0cb2f3ff44f253d8aeb04b62821eb131fcdce")


def version_key(version):
    return tuple(map(int, version.split(".")))


def compatible(info):
    # Only releases explicitly advertising this protocol qualify for an update.
    if not isinstance(info, dict) or info.get("draft") or info.get("prerelease"):
        return BUNDLED
    tag = str(info.get("tag_name", ""))
    if not re.fullmatch(r"v\d{1,5}\.\d{1,5}\.\d{1,5}", tag):
        return BUNDLED
    if version_key(tag[1:]) <= version_key(BUNDLED.version):
        return BUNDLED
    if "Direct protocol 1" not in str(info.get("body", "")).splitlines():
        return BUNDLED
    for asset in info.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        digest = str(asset.get("digest", ""))
        candidate = Release(tag[1:], digest[7:])
        if (asset.get("name") == candidate.asset and asset.get("state") == "uploaded"
                and re.fullmatch(r"sha256:[a-f0-9]{64}", digest)):
            return candidate
    return BUNDLED


def open_https(url):
    response = urlopen(Request(url, headers={"User-Agent": "JoyCon2Link-Direct-Setup"}), timeout=20)
    if not response.geturl().startswith("https://"):
        response.close()
        raise ValueError("Download requires HTTPS.")
    return response


def latest():
    with open_https(f"https://api.github.com/repos/{REPO}/releases/latest") as response:
        return compatible(json.loads(response.read(1024 * 1024)))


def managed_root():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JoyCon2Link-Direct"


def installed(root):
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir()
                   if re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", p.name)
                   and (p / "lichii.exe").is_file() and (p / "user").is_dir()),
                  key=lambda p: version_key(p.name), reverse=True)


def remove_managed(root, version):
    """Retire a managed install by renaming it. Never follow or delete user data."""
    import stat
    import uuid
    if not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", version):
        raise ValueError("Choose an installed Direct version.")
    root = root.resolve()
    path = root / version
    exe = path / "lichii.exe"
    if (path.resolve() != path or exe.resolve() != exe or path not in installed(root)
            or not supports_direct(exe)):
        raise ValueError("Only managed Direct builds can be removed.")
    user = path / "user"
    if not (user.is_symlink() or getattr(user.lstat(), "st_reparse_tag", None)
            == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)):
        raise ValueError("This version has a real user folder. Left all files in place.")
    saved = root / f"removed-{version}-{uuid.uuid4().hex[:8]}"
    path.rename(saved)
    return saved


def detect_users(saved_config="", selected_exe=""):
    candidates = []
    if selected_exe:
        candidates.append(Path(selected_exe).parent / "user")
    if saved_config:
        config = Path(saved_config)
        if config.name.lower() == "qt-config.ini" and config.parent.name.lower() == "config":
            candidates.append(config.parent.parent)
    for env in ("APPDATA", "LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        if base := os.environ.get(env):
            folder = Path(base) / "lichii"
            if env == "APPDATA":
                candidates.append(folder)
            elif (folder / "lichii.exe").is_file():
                candidates.append(folder / "user")
    for folder in (Path.home() / "Downloads", Path.home() / "Desktop", Path.home() / "Documents"):
        for exe in folder.glob("*lichii*/lichii.exe"):
            candidates.append(exe.parent / "user")
    return list(dict.fromkeys(p.resolve() for p in candidates if p.is_dir()))


def link_user(source, link):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(source), str(link))
    else:
        link.symlink_to(source, target_is_directory=True)


def install(root, release, shared=None, progress=lambda message: None):
    if (not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", release.version)
            or not re.fullmatch(r"[0-9a-f]{64}", release.digest)):
        raise ValueError("Invalid release details.")
    root = root.resolve()
    target = root / release.version
    if target.exists():
        raise FileExistsError(f"{target} already exists. Open it or select a different version.")
    data = Path(shared).resolve() if shared else root / "data"
    if shared and not data.is_dir():
        raise ValueError("The selected user folder is unavailable.")
    if target == data or target in data.parents or data in target.parents:
        raise ValueError("Choose a user folder outside the program directory.")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        archive = Path(tmp) / "download.zip"
        digest = sha256()
        with open_https(release.url) as response, archive.open("xb") as out:
            while block := response.read(512 * 1024):
                if out.tell() + len(block) > LIMIT:
                    raise ValueError("Direct download exceeds the size limit.")
                digest.update(block)
                out.write(block)
                progress(f"Downloaded {out.tell() // 1048576} MB")
        if digest.hexdigest() != release.digest:
            raise ValueError("Download failed SHA-256 verification. No files were installed.")
        progress("Verifying Direct support…")
        stage = install_direct(archive, Path(tmp)).parent
        if {p.name for p in stage.iterdir()} != FILES:
            raise ValueError("Direct package is incomplete.")
        if not shared:
            data.mkdir(exist_ok=True)
        link_user(data, stage / "user")
        if not (stage / "user").samefile(data):
            raise OSError("Could not connect the user folder.")
        stage.rename(target)
    return target / "lichii.exe"
