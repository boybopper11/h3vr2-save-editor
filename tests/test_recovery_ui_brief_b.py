"""Independent Brief B UI tests for Quest recovery; synchronous workers and fake adb only."""
from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from h3vr2save import recovery
from h3vr2save.devices.headset import ProfileLockedError, RemoteHeadset
from h3vr2save.ui import main_window as mw
from test_ui import (Dialogs, FakeQuest, _restore_setup, no_unexpected_dialogs,  # noqa: F401
                      settings, store, sync_workers)  # noqa: F401


def _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest):
    window = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    refreshes = []
    monkeypatch.setattr(window, "refresh", lambda: refreshes.append(True))
    return window, refreshes


def _deny_normal_restore(monkeypatch, denial: ProfileLockedError) -> None:
    def fail(*args, **kwargs):
        raise denial
    monkeypatch.setattr(mw.service, "restore", fail)


def test_recovery_prompt_defaults_to_no_and_declining_does_nothing(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window, refreshes = _setup(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest
    )
    denial = ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")
    _deny_normal_restore(monkeypatch, denial)
    calls = []
    monkeypatch.setattr(mw.recovery, "recovery_restore", lambda *a, **k: calls.append((a, k)))
    prompts = []

    def warning(parent, title, text, *args):
        prompts.append((title, text, args))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "warning", staticmethod(warning))
    window.restore_action.trigger()

    assert calls == []
    assert len(prompts) == 1
    title, text, args = prompts[0]
    buttons, default = args
    assert title == "Recovery restore available"
    assert buttons & QMessageBox.StandardButton.Yes
    assert buttons & QMessageBox.StandardButton.No
    assert default == QMessageBox.StandardButton.No
    assert "explicitly" in text
    assert not window._writing and window._busy == 0
    assert refreshes == []


def test_rolled_back_result_reports_retained_artifacts_and_restores_idle_state(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window, refreshes = _setup(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest
    )
    denial = ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")
    _deny_normal_restore(monkeypatch, denial)

    def fake_recovery(*args, **kwargs):
        return recovery.RecoveryResult(
            False,
            "/remote/original-abc",
            ["footlong.base/Economy.json.gz"],
            rolled_back=True,
            warning="Recovery cleanup was incomplete",
        )

    monkeypatch.setattr(mw.recovery, "recovery_restore", fake_recovery)
    dialogs = Dialogs(monkeypatch, "warning", "critical", answer=QMessageBox.StandardButton.Yes)
    window.restore_action.trigger()

    messages = [text for name, title, text in dialogs.calls
                if name == "critical" and title == "Recovery check failed"]
    assert len(messages) == 1
    assert "footlong.base/Economy.json.gz" in messages[0]
    assert "Rollback was completed" in messages[0]
    assert "/remote/original-abc" in messages[0]
    assert "Recovery cleanup was incomplete" in messages[0]
    assert not window._writing and window._busy == 0
    assert refreshes == [True]


def test_interrupted_recovery_error_is_shown_and_restores_idle_state(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window, refreshes = _setup(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest
    )
    denial = ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")
    _deny_normal_restore(monkeypatch, denial)

    def fake_recovery(*args, **kwargs):
        raise recovery.RecoveryInterruptedError(
            "An earlier attempt is unresolved: /remote/original-old"
        )

    monkeypatch.setattr(mw.recovery, "recovery_restore", fake_recovery)
    dialogs = Dialogs(monkeypatch, "warning", "critical", answer=QMessageBox.StandardButton.Yes)
    window.restore_action.trigger()

    messages = [text for name, title, text in dialogs.calls
                if name == "critical" and title == "Recovery not completed"]
    assert len(messages) == 1
    assert "/remote/original-old" in messages[0]
    assert not window._writing and window._busy == 0
    assert refreshes == [True]


def test_recovery_backend_runs_with_ui_busy_and_explicit_confirmation(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window, _ = _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    denial = ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")
    _deny_normal_restore(monkeypatch, denial)
    expected_denial = denial
    seen = {}

    def fake_recovery(backup, target, n, *, denial, confirmed=False, transport=None):
        seen.update(
            writing=window._writing,
            busy=window._busy,
            restore_enabled=window.restore_action.isEnabled(),
            settings_enabled=window.settings_action.isEnabled(),
            confirmed=confirmed,
            same_denial=denial is expected_denial,
        )
        return recovery.RecoveryResult(True, "/remote/original-abc", [])

    monkeypatch.setattr(mw.recovery, "recovery_restore", fake_recovery)
    Dialogs(monkeypatch, "warning", "information", answer=QMessageBox.StandardButton.Yes)
    window.restore_action.trigger()

    assert seen["writing"] is True
    assert seen["busy"] == 1
    assert seen["restore_enabled"] is False
    assert seen["settings_enabled"] is False
    assert seen["confirmed"] is True
    assert seen["same_denial"] is True
    assert not window._writing and window._busy == 0
    assert window.restore_action.isEnabled()
    assert window.settings_action.isEnabled()


def test_non_quest_remote_denial_does_not_offer_recovery(
        qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    window, _ = _setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    denial = ProfileLockedError("remote permission denied")
    _deny_normal_restore(monkeypatch, denial)
    calls = []
    monkeypatch.setattr(mw.recovery, "recovery_restore", lambda *a, **k: calls.append((a, k)))
    dialogs = Dialogs(monkeypatch, "critical", "warning")

    window._restore(window.source.backup, RemoteHeadset(), 0, replace=False)

    assert calls == []
    assert any(title == "Not restored" for _, title, _ in dialogs.calls)
    assert "Recovery restore is available" not in dialogs.texts()
