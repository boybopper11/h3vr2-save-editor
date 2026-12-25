"""App settings (adb path, backup folder, wiki pictures), the settings dialog and the adb
download offer."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .troubleshooting import explain
from PySide6.QtCore import QSettings, QStandardPaths, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressDialog, QPushButton,
                               QSlider, QWidget)

from ..backups.store import default_root
from ..devices.adb import adb_setting_ok, download_platform_tools
from ..devices.frame import frame_address_setting_ok, frame_key_setting_error
from . import theme as themes
from . import workers


class AppSettings:
    """Typed view over a QSettings store. Tests pass an ini-file QSettings."""

    def __init__(self, qsettings: QSettings | None = None):
        self._s = qsettings if qsettings is not None else QSettings("H3VR2SaveEditor", "h3vr2save")

    def _get(self, key: str) -> str:
        v = self._s.value(key, "")
        return str(v) if v is not None else ""

    def _set(self, key: str, value: str) -> None:
        self._s.setValue(key, value)
        self._s.sync()

    @property
    def adb_path(self) -> str:
        return self._get("adb_path")

    @adb_path.setter
    def adb_path(self, value: str) -> None:
        self._set("adb_path", value)

    @property
    def backup_root(self) -> str:
        """The configured backup folder, or "" for the default (Documents/My Games/...)."""
        return self._get("backup_root")

    @backup_root.setter
    def backup_root(self, value: str) -> None:
        self._set("backup_root", value)

    @property
    def frame_address(self) -> str:
        """Optional Steam Frame SSH address(es) ([user@]host[:port]), or "" for auto-discovery."""
        return self._get("frame_address")

    @frame_address.setter
    def frame_address(self, value: str) -> None:
        self._set("frame_address", value)

    @property
    def frame_key_path(self) -> str:
        """Optional SSH private key path for Steam Frame, or "" for auto-discovery."""
        return self._get("frame_key_path")

    @frame_key_path.setter
    def frame_key_path(self, value: str) -> None:
        self._set("frame_key_path", value)

    @property
    def wiki_pictures(self) -> bool:
        """The user turned on item pictures from the H3VR2 Wiki (off until they do)."""
        return self._get("wiki_pictures") == "1"

    @wiki_pictures.setter
    def wiki_pictures(self, on: bool) -> None:
        self._set("wiki_pictures", "1" if on else "")

    @property
    def theme(self) -> str:
        """One of theme.THEMES; "facility" unless the user picked another."""
        v = self._get("theme")
        return v if v in themes.THEMES else themes.DEFAULT

    @theme.setter
    def theme(self, value: str) -> None:
        self._set("theme", value if value in themes.THEMES else themes.DEFAULT)

    @property
    def animations(self) -> bool:
        """Facility theme animations (on unless switched off)."""
        return self._get("animations") != "0"

    @animations.setter
    def animations(self, on: bool) -> None:
        self._set("animations", "1" if on else "0")

    @property
    def sound_effects(self) -> bool:
        """Button and dialog sounds (on unless switched off)."""
        return self._get("sound_effects") != "0"

    @sound_effects.setter
    def sound_effects(self, on: bool) -> None:
        self._set("sound_effects", "1" if on else "0")

    @property
    def music(self) -> bool:
        """The menu music loop (off unless switched on)."""
        return self._get("music") == "1"

    @music.setter
    def music(self, on: bool) -> None:
        self._set("music", "1" if on else "0")

    @property
    def volume(self) -> int:
        """Sound volume, 0-100 (60 unless changed)."""
        try:
            return max(0, min(100, int(self._get("volume") or 60)))
        except ValueError:
            return 60

    @volume.setter
    def volume(self, value: int) -> None:
        self._set("volume", str(max(0, min(100, int(value)))))

    def effective_backup_root(self) -> Path:
        return Path(self.backup_root) if self.backup_root else default_root()


def ssh_known_hosts() -> Path:
    """Where Steam Frame SSH host keys are pinned for this app."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(base or Path.home() / ".h3vr2save") / "ssh" / "known_hosts"


def wiki_cache_dir() -> Path:
    """Where pictures from the H3VR2 Wiki are kept: the app's own cache folder."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    return Path(base or Path.home() / ".h3vr2save" / "cache") / "wiki"


def adb_download_dir() -> Path:
    """Where downloaded platform-tools go: the app's own data folder."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(base or Path.home() / ".h3vr2save") / "adb"


CONSENT_TEXT = (
    "adb (Android Debug Bridge) was not found. It is needed to read and write saves on a Quest "
    "headset.\n\nDownload Google's Android SDK platform-tools (about 7 MB, from dl.google.com) "
    "into:\n{dest}\n\nBy downloading you accept Google's terms for the Android SDK "
    "platform-tools. You can instead pick an existing adb in Settings.")


def offer_adb_download(parent: QWidget, settings: AppSettings,
                       on_finished: Callable[[Path | None], None]) -> None:
    """Ask before downloading platform-tools; never downloads without a Yes. On success the
    adb path is stored in settings and on_finished(path) is called; otherwise on_finished(None)."""
    dest = adb_download_dir()
    answer = QMessageBox.question(parent, "adb not found", CONSENT_TEXT.format(dest=dest),
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                  QMessageBox.StandardButton.No)
    if answer != QMessageBox.StandardButton.Yes:
        on_finished(None)
        return
    dialog = QProgressDialog("Downloading platform-tools…", None, 0, 100, parent)
    dialog.setWindowTitle("Downloading adb")
    dialog.setMinimumDuration(0)

    def progress(done: int, total: int) -> None:
        if total:
            dialog.setValue(min(100, done * 100 // total))
        else:
            dialog.setRange(0, 0)

    def done(exe: Path) -> None:
        dialog.close()
        settings.adb_path = str(exe)
        QMessageBox.information(parent, "adb ready", f"adb was downloaded to:\n{exe}")
        on_finished(exe)

    def failed(e: BaseException) -> None:
        dialog.close()
        QMessageBox.critical(parent, "Download failed", explain("Download failed", e))
        on_finished(None)

    workers.run(lambda report: download_platform_tools(dest, report), done, failed,
                on_progress=progress)


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self._settings = settings
        form = QFormLayout(self)

        self.adb = QLineEdit(settings.adb_path)
        self.adb.setPlaceholderText("Found automatically (PATH, Android SDK, SideQuest)")
        browse_adb = QPushButton("Browse…")
        browse_adb.clicked.connect(self._browse_adb)
        download = QPushButton("Download platform-tools…")
        download.clicked.connect(self._download)
        row = QHBoxLayout()
        row.addWidget(self.adb)
        row.addWidget(browse_adb)
        row.addWidget(download)
        form.addRow("adb (Quest):", row)

        self.frame_address = QLineEdit(settings.frame_address)
        self.frame_address.setPlaceholderText(
            "Found automatically from FramePort or USB (or user@host[:port])")
        form.addRow("Steam Frame:", self.frame_address)

        self.frame_key = QLineEdit(settings.frame_key_path)
        self.frame_key.setPlaceholderText("Found automatically (FramePort, ~/.ssh, SSH agent)")
        browse_key = QPushButton("Browse…")
        browse_key.clicked.connect(self._browse_frame_key)
        row_key = QHBoxLayout()
        row_key.addWidget(self.frame_key)
        row_key.addWidget(browse_key)
        form.addRow("Steam Frame SSH key:", row_key)

        self.backups = QLineEdit(settings.backup_root)
        self.backups.setPlaceholderText(str(default_root()))
        browse_b = QPushButton("Browse…")
        browse_b.clicked.connect(self._browse_backups)
        row2 = QHBoxLayout()
        row2.addWidget(self.backups)
        row2.addWidget(browse_b)
        form.addRow("Backup folder:", row2)
        form.addRow(QLabel("Every save and restore first copies what it replaces into the "
                           "backup folder."))

        self.wiki_pictures = QCheckBox("Use the H3VR2 Wiki (wiki.h3vr2.com) for item pictures "
                                       "and prices")
        self.wiki_pictures.setChecked(settings.wiki_pictures)
        self.wiki_pictures.setToolTip("Pictures in the Wiki tab, and prices when paying for "
                                      "items in the Storage tab. Only the item's game id or name "
                                      "is sent; answers are kept in this computer's cache folder.")
        form.addRow("Wiki:", self.wiki_pictures)

        self.theme = QComboBox()
        for key in themes.THEMES:
            self.theme.addItem(themes.LABELS[key], key)
        self.theme.setCurrentIndex(themes.THEMES.index(settings.theme))
        form.addRow("Theme:", self.theme)
        self.animations = QCheckBox("Moving logo, guns and hot dogs (Facility theme)")
        self.animations.setChecked(settings.animations)
        form.addRow("Animations:", self.animations)
        self.sound_effects = QCheckBox("Button and dialog sounds")
        self.sound_effects.setChecked(settings.sound_effects)
        self.music = QCheckBox("Menu music (a short funk loop)")
        self.music.setChecked(settings.music)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(settings.volume)
        self.volume.setToolTip("Volume of the sounds and music")
        sound_row = QWidget()
        sound_lay = QHBoxLayout(sound_row)
        sound_lay.setContentsMargins(0, 0, 0, 0)
        sound_lay.addWidget(self.sound_effects)
        sound_lay.addWidget(self.music)
        sound_lay.addWidget(QLabel("Volume:"))
        sound_lay.addWidget(self.volume, 1)
        form.addRow("Sound:", sound_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browse_adb(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose adb", self.adb.text())
        if path:
            self.adb.setText(path)

    def _browse_frame_key(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose SSH private key", self.frame_key.text())
        if path:
            self.frame_key.setText(path)

    def _browse_backups(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose backup folder", self.backups.text())
        if path:
            self.backups.setText(path)

    def _download(self) -> None:
        offer_adb_download(self, self._settings,
                           lambda exe: self.adb.setText(str(exe)) if exe else None)

    def _accept(self) -> None:
        adb = self.adb.text().strip()
        if adb and not adb_setting_ok(adb):
            QMessageBox.warning(self, "adb not found", explain("adb not found", f"There is no adb at:\n{adb}"))
            return
        frame_addr = self.frame_address.text().strip()
        if frame_addr and not frame_address_setting_ok(frame_addr):
            QMessageBox.warning(
                self, "Invalid Steam Frame address",
                f"Cannot parse Steam Frame address:\n{frame_addr}\n\n"
                f"Use host, user@host, or user@host:port (for example 192.168.1.42 or "
                f"steamos@10.86.200.233).")
            return
        frame_key = self.frame_key.text().strip()
        key_err = frame_key_setting_error(frame_key)
        if key_err:
            QMessageBox.warning(self, "SSH key not usable", explain("SSH key", key_err))
            return
        self._settings.adb_path = adb
        self._settings.frame_address = frame_addr
        self._settings.frame_key_path = frame_key
        self._settings.backup_root = self.backups.text().strip()
        self._settings.wiki_pictures = self.wiki_pictures.isChecked()
        self._settings.theme = self.theme.currentData()
        self._settings.animations = self.animations.isChecked()
        self._settings.sound_effects = self.sound_effects.isChecked()
        self._settings.music = self.music.isChecked()
        self._settings.volume = self.volume.value()
        self.accept()
