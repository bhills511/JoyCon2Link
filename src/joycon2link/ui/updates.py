"""Check official releases and offer the setup download without blocking startup."""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QCheckBox, QMessageBox, QWidget

from joycon2link import __version__
from joycon2link.config import AppConfig, bundle_root, save_config

_RELEASES = "https://api.github.com/repos/zcozns-maker/JoyCon2Link/releases"
_RELEASE_PAGE = "https://github.com/zcozns-maker/JoyCon2Link/releases/tag"
_TAG = re.compile(r"v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(-preview(?:\.([0-9]{1,6}))?)?")


def _release_version(tag: str) -> tuple[int, int, int, bool, int] | None:
    match = _TAG.fullmatch(tag)
    if match is None:
        return None
    major, minor, patch, preview, revision = match.groups()
    return int(major), int(minor), int(patch), preview is None, int(revision or 0)


def _newest_release(releases: object) -> str | None:
    installed = _release_version(__version__)
    if installed is None or not isinstance(releases, list):
        return None
    best = installed
    latest = None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        tag = release.get("tag_name")
        if not isinstance(tag, str):
            continue
        version = _release_version(tag)
        if version is not None and version > best:
            best, latest = version, tag
    return latest


def check_for_updates(
    parent: QWidget, cfg: AppConfig, *, on_finished: Callable[[], None] | None = None
) -> None:
    manual = on_finished is not None
    manager = QNetworkAccessManager(parent)
    request = QNetworkRequest(QUrl(_RELEASES))
    request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, f"JoyCon2Link/{__version__}")
    request.setTransferTimeout(6000)
    reply = manager.get(request)

    def finished() -> None:
        try:
            if not manual and not cfg.automatic_updates:
                return
            if reply.error() != QNetworkReply.NetworkError.NoError:
                if manual:
                    QMessageBox.warning(parent, "JoyCon2Link update", "Could not check for updates.")
                return
            releases = json.loads(bytes(reply.readAll()))
            if not isinstance(releases, list):
                raise ValueError("Invalid releases response")
            tag = _newest_release(releases)
            if tag is not None:
                _offer_update(parent, cfg, tag)
            elif manual:
                QMessageBox.information(parent, "JoyCon2Link update", "You're up to date.")
        except ValueError:
            if manual:
                QMessageBox.warning(parent, "JoyCon2Link update", "Could not read the release list.")
        finally:
            reply.deleteLater()
            manager.deleteLater()
            if on_finished is not None:
                on_finished()

    reply.finished.connect(finished)


def _offer_update(parent: QWidget, cfg: AppConfig, tag: str) -> None:
    dialog = QMessageBox(parent)
    dialog.setWindowTitle("JoyCon2Link update")
    dialog.setText(f"JoyCon2Link {tag.removeprefix('v')} is available.")
    dialog.setInformativeText(
        "Open the official release page to download the Windows setup. "
        "After installing the update, restart JoyCon2Link to use the new version."
    )
    download = dialog.addButton("Open download", QMessageBox.ButtonRole.AcceptRole)
    later = dialog.addButton("Later", QMessageBox.ButtonRole.RejectRole)
    dialog.setDefaultButton(later)
    dialog.setEscapeButton(later)
    mute = QCheckBox("Never ask me again")
    dialog.setCheckBox(mute)
    dialog.exec()
    if mute.isChecked():
        cfg.automatic_updates = False
        save_config(cfg.config_path or bundle_root() / "joycon2link.toml", cfg)
    if dialog.clickedButton() is download:
        QDesktopServices.openUrl(QUrl(f"{_RELEASE_PAGE}/{tag}"))
