"""Manual mode: pick a save on this computer when no headset with H3VR2 is available.

The user chooses a save file or folder, or types or pastes a path. The path is checked here, and
the dialog stays open with the reason when it is not a save. On Open, `folders` holds the Profile
folders to add, first one to show first. Saving to them works as for Open folder…: backed up
first, and every run rule applies.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout)

from ..model.locate import NotASaveError, clean_path, profile_folders
from ..model.profile import SUFFIX
from . import theme, workers
from ..devices.mtp import import_profile
from .troubleshooting import explain

INTRO = (
    "Edit a save stored on this computer instead of on a headset. Choose a save file "
    f"(any {SUFFIX} file in a footlong.base folder), a Profile folder, or the SaveData folder "
    "that holds them; or paste its path below.\n\n"
    "On the Quest the saves are in Android/data/com.rustltd.h3vr2/files/SaveData (newer installs "
    "may use a longer name ending in com.rustltd.h3vr2, such as mr.com.rustltd.h3vr2). Copy the "
    "whole Profile folder to this computer, edit it here, then copy it back with the game closed. "
    "The folder is backed up before every save, and saves with a run in progress (or that never "
    "did a run) are still refused.")


class ManualModeDialog(QDialog):
    def __init__(self, parent=None, start: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Manual mode: edit a save on this computer")
        self.setMinimumWidth(560)
        self.folders: list[Path] = []
        lay = QVBoxLayout(self)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        lay.addWidget(intro)

        row = QHBoxLayout()
        self.path = QLineEdit(start)
        self.path.setPlaceholderText(r"e.g. C:\Saves\Profile2  or  …\Profile2\footlong.base\Economy.json.gz")
        self.path.textChanged.connect(lambda _t: self._set_error(""))
        self.path.returnPressed.connect(self.accept)
        self.file_button = QPushButton("Choose file…")
        self.file_button.clicked.connect(self._choose_file)
        self.folder_button = QPushButton("Choose folder…")
        self.folder_button.clicked.connect(self._choose_folder)
        row.addWidget(self.path, 1)
        row.addWidget(self.file_button)
        row.addWidget(self.folder_button)
        lay.addLayout(row)

        self.usb_button = QPushButton("Import USB transfer (MTP)...")
        self.usb_button.clicked.connect(self._import_usb)
        lay.addWidget(self.usb_button)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(theme.ERROR_STYLE + " padding: 2px 4px;")
        self.error.setVisible(False)  # its badge background would show as an empty bar
        lay.addWidget(self.error)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Open
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

    def _set_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def _start_dir(self) -> str:
        try:
            p = clean_path(self.path.text())
        except NotASaveError:
            return ""
        return str(p if p.is_dir() else p.parent)

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose an H3VR2 save file", self._start_dir(),
                                              f"H3VR2 save files (*{SUFFIX});;All files (*)")
        if path:
            self.path.setText(path)
            self.accept()

    def _import_usb(self):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(self, "Copy a Quest profile",
            "Close H3VR2 and allow USB file access in the Quest. On Windows, copy the whole "
            "Profile folder to your computer in Explorer first. On Linux or macOS, select a "
            "mounted MTP folder or a copy made with a file transfer app. Select a separate "
            "local destination next. Only visible files can be checked. Keep your original.")
        source = QFileDialog.getExistingDirectory(self, "Choose the transferred Profile folder")
        if not source:
            return
        dest = QFileDialog.getExistingDirectory(self, "Choose a local destination on this computer")
        if not dest:
            return
        self._copying = True
        self.setEnabled(False)

        def finish(path=None, error=None):
            self._copying = False
            self.setEnabled(True)
            if error is not None:
                self._set_error(explain("USB import failed", error))
                return
            self.path.setText(str(path))
            self.accept()

        workers.run(lambda: import_profile(Path(source), Path(dest)), finish,
                    lambda error: finish(error=error))

    def reject(self):
        if not getattr(self, "_copying", False):
            super().reject()

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Choose a Profile folder (or the SaveData folder that holds them)", self._start_dir())
        if path:
            self.path.setText(path)
            self.accept()

    def accept(self) -> None:
        """Open only a path recognised as a save; otherwise say why and stay open."""
        try:
            self.folders = profile_folders(clean_path(self.path.text()))
        except NotASaveError as e:
            self._set_error(explain("Cannot read folder", e))
            return
        except OSError as e:
            self._set_error(f"Cannot read {self.path.text().strip()}: {e}")
            return
        super().accept()
