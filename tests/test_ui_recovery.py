"""UI tests for the explicitly opt-in Quest recovery restore."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from h3vr2save import recovery, service
from h3vr2save.devices.headset import ProfileLockedError
from h3vr2save.ui import main_window as mw
from test_ui import (Dialogs, FakeQuest, _restore_setup, no_unexpected_dialogs,  # noqa: F401
                      settings, store, sync_workers)  # noqa: F401


def _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest):
    window = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    monkeypatch.setattr(window, "refresh", lambda: None)
    return window


def test_declining_recovery_does_not_call_the_backend(qtbot, store, settings, tmp_path,
                                                       profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window = _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    denial = ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")

    def fail_normal_restore(*args, **kwargs):
        raise denial

    calls = []
    monkeypatch.setattr(mw.service, "restore", fail_normal_restore)
    monkeypatch.setattr(mw.recovery, "recovery_restore", lambda *a, **k: calls.append((a, k)))
    dialogs = Dialogs(monkeypatch, "warning", answer=QMessageBox.StandardButton.No)
    window.restore_action.trigger()
    assert calls == []
    assert "Recovery restore" in dialogs.texts()
    assert "locked" in dialogs.texts().lower()
    assert "not be deleted" in dialogs.texts()


def test_accepting_recovery_passes_the_denial_and_explicit_confirmation(qtbot, store, settings,
                                                                         tmp_path, profile_copy,
                                                                         monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window = _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    denial = ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")

    def fail_normal_restore(*args, **kwargs):
        raise denial

    calls = []

    def fake_recovery(backup, target, n, *, denial, confirmed=False, transport=None):
        calls.append((backup, target, n, denial, confirmed))
        return recovery.RecoveryResult(True, "/remote/original-abc", [])

    monkeypatch.setattr(mw.service, "restore", fail_normal_restore)
    monkeypatch.setattr(mw.recovery, "recovery_restore", fake_recovery)
    dialogs = Dialogs(monkeypatch, "warning", "information",
                      answer=QMessageBox.StandardButton.Yes)
    window.restore_action.trigger()
    assert len(calls) == 1
    backup, target, n, seen_denial, confirmed = calls[0]
    assert backup == window.source.backup
    assert target.serial == "FAKE123"
    assert n == 0 and seen_denial is denial and confirmed is True
    assert "/remote/original-abc" in dialogs.texts()
    assert "kept" in dialogs.texts().lower()


def test_post_write_denial_does_not_offer_recovery(qtbot, store, settings, tmp_path,
                                                    profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window = _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    denial = ProfileLockedError("ADB was denied during read-back")
    denial.h3vr2save_recovery_allowed = False

    def fail_normal_restore(*args, **kwargs):
        raise denial

    calls = []
    monkeypatch.setattr(mw.service, "restore", fail_normal_restore)
    monkeypatch.setattr(mw.recovery, "recovery_restore", lambda *a, **k: calls.append((a, k)))
    dialogs = Dialogs(monkeypatch, "critical", "warning")
    window.restore_action.trigger()
    assert calls == []
    assert any(title == "Not restored" for _, title, _ in dialogs.calls)
    assert "Recovery restore is available" not in dialogs.texts()


def test_folder_denial_does_not_offer_quest_recovery(qtbot, store, settings, tmp_path,
                                                      profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window = _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    denial = ProfileLockedError("permission denied")

    def fail_normal_restore(*args, **kwargs):
        raise denial

    calls = []
    monkeypatch.setattr(mw.service, "restore", fail_normal_restore)
    monkeypatch.setattr(mw.recovery, "recovery_restore", lambda *a, **k: calls.append((a, k)))
    dialogs = Dialogs(monkeypatch, "critical", "warning")
    window._restore(window.source.backup, Path(tmp_path), 0, replace=False)
    assert calls == []
    assert any(title == "Not restored" for _, title, _ in dialogs.calls)
    assert "Recovery restore is available" not in dialogs.texts()
