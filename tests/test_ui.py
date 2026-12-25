"""Qt UI tests (pytest-qt). Workers run synchronously; no real adb, QSettings or Documents."""
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QGroupBox, QInputDialog, QMessageBox

from fake_adb import FakeRunner
from h3vr2save import service
from h3vr2save.backups import copier
from h3vr2save.backups.store import Backup, BackupStore
from h3vr2save.catalog import Catalog
from h3vr2save.devices.headset import SAVE_ROOT, Headset
from h3vr2save.levels import MAX_LEVEL, XP_LIMIT, xp_for_level
from h3vr2save.model import fields
from h3vr2save.model.inventory import NoRoomError
from h3vr2save.model.profile import Profile
from h3vr2save.ui import main_window as mw
from h3vr2save.ui import workers
from h3vr2save.ui.restore_dialog import RestoreDialog, RestoreTarget
from h3vr2save.ui.settings import AppSettings

FIXTURES = Path(__file__).parent / "fixtures"
SMALL = FIXTURES / "catalog_small.json"
SKORPION = "extref://footlong.base/Vz61Skorpion"
COACH = "extref://footlong.base/CoachGun12g"
CAPSULE = "extref://footlong.base/PowerupCapsule_Health"
MEAT_CAP = "extref://footlong.base/FacilityFlag/BaseUpgrade/MeatCapacity"
STORE_A = "extref://footlong.base/FacilityFlag/BaseUpgrade/StoreA"
STARTER = "extref://footlong.base/FacilityFlag/FoundMerchant_0_StarterMeat"
POCKET = "extref://footlong.base/FacilityFlag/FoundMerchant_1_PocketMeat"
MAINTENANCE = "extref://footlong.base/FacilityFlag/LoadoutUnlock_1_Maintence"
SENTRY = "extref://footlong.base/FacilityFlag/LoadoutUnlock_2_Sentry"
NOISEMAKER = "extref://footlong.base/FacilityFlag/LoadoutUnlock_3_Noisemaker"


# --- harness -------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def sync_workers():
    workers.set_synchronous(True)
    yield
    workers.set_synchronous(False)


@pytest.fixture(autouse=True)
def no_unexpected_dialogs(monkeypatch):
    """Any modal prompt a test did not ask for fails at once instead of hanging the suite."""
    def unexpected(name):
        def f(*a, **k):
            raise AssertionError(f"unexpected dialog: QMessageBox.{name} {a[1:3]}")
        return f
    for name in ("critical", "warning", "information", "question", "about"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(unexpected(name)))
    for name in ("getExistingDirectory", "getOpenFileName"):
        monkeypatch.setattr(QFileDialog, name, staticmethod(unexpected(name)))
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(unexpected("getItem")))


class Dialogs:
    """Records calls to the QMessageBox statics a test expects, answering with `answer`."""

    def __init__(self, monkeypatch, *names, answer=QMessageBox.StandardButton.Ok):
        self.calls: list[tuple[str, str, str]] = []
        self.answers: list = []
        self.default = answer
        for name in names:
            monkeypatch.setattr(QMessageBox, name, staticmethod(self._make(name)))

    def _make(self, name):
        def f(parent, title, text, *rest, **kw):
            self.calls.append((name, title, text))
            return self.answers.pop(0) if self.answers else self.default
        return f

    def texts(self) -> str:
        return "\n".join(t for _, _, t in self.calls)


@pytest.fixture
def settings(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def store(tmp_path):
    return BackupStore(tmp_path / "My Backups")


def small_catalog(_version=None):
    return Catalog.load(SMALL)


def make_window(qtbot, store, settings, tmp_path, runner=None):
    runner = runner if runner is not None else FakeRunner().on("devices -l", 0, "List of devices attached\n")
    w = mw.MainWindow(store=store, settings=settings, catalog_loader=small_catalog, runner=runner,
                      workdir=tmp_path / "work")
    qtbot.addWidget(w, before_close_func=_forget_edits)
    return w


def _forget_edits(w):
    w.profile = None  # closing at teardown must not ask about unsaved edits


class FakeQuest:
    """A FakeRunner wired like one headset with Profile<N> folders copied from local dirs."""

    def __init__(self, slots: dict[int, Path], running=False, orphans=()):
        self.slots = dict(slots)
        self.running = running
        self.runner = FakeRunner()
        self.runner.on("devices -l", 0, "List of devices attached\nFAKE123  device product:x model:Quest_3 device:y\n")
        self.runner.on("pm path", 0, "package:/data/app/base.apk\n")
        self.runner.on("versionName", 0, "    versionName=20261119E\n")
        self.runner.on("ls -a ", 0, "".join(f"Profile{n}\n" for n in self.slots)
                       + "".join(f".Profile{n}.h3vr2save_old\n" for n in orphans))
        self.runner.on("ls /sdcard", 0, "".join(f"Profile{n}\n" for n in self.slots))
        self.runner.hook(self._hook)

    def _hook(self, args):
        if len(args) < 4:
            return None
        verb = args[2]
        if verb == "shell" and "pidof" in args[3]:
            return (0, "4242\n", "") if self.running else (1, "", "")
        if verb == "pull":
            n = int(args[3].rsplit("Profile", 1)[1])
            shutil.copytree(self.slots[n], Path(args[4]) / f"Profile{n}")
            return 0, "pulled\n", ""
        return None

    def pushes(self):
        return [c for c in self.runner.calls if len(c) > 2 and c[2] == "push"]


def top_items(tree):
    return [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]


def walk(item):
    yield item
    for i in range(item.childCount()):
        yield from walk(item.child(i))


def all_items(tree):
    for top in top_items(tree):
        yield from walk(top)


def find_exact(tree, text):
    for it in all_items(tree):
        if it.text(0) == text:
            return it
    raise AssertionError(f"no item {text!r}: {[i.text(0) for i in all_items(tree)]}")


def find_item(tree, text):
    for it in all_items(tree):
        if text in it.text(0):
            return it
    raise AssertionError(f"no item containing {text!r}: {[i.text(0) for i in all_items(tree)]}")


# --- brief's tests -------------------------------------------------------------------------

def test_open_fixture_shows_economy(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.economy.money.value() == 7341
    assert w.economy.meat.value() == 1132


def test_spinbox_clamped(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    for box in (w.economy.money, w.economy.meat, w.economy.metal, w.economy.mustard):
        assert box.maximum() == 2147483647
        assert box.minimum() == 0


def test_spawner_search_filters(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.spawner.search.setText("coach")
    assert w.spawner.visible_item_ids() == [COACH]
    w.spawner.search.setText("")
    assert SKORPION in w.spawner.visible_item_ids()


def test_save_to_folder_creates_backup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.economy.money.setValue(9999)
    assert w.windowTitle().endswith("*")
    dialogs = Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    assert len(store.list()) == 1
    assert fields.get_economy(Profile.load(profile_copy)).money == 9999
    assert not w.windowTitle().endswith("*")
    assert not w.profile.dirty()  # reloaded from the folder
    assert "saved" in dialogs.texts().lower()


def test_guard_error_shown(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy}, running=True)
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    assert w.economy.money.value() == 7341
    w.economy.money.setValue(1)
    dialogs = Dialogs(monkeypatch, "critical")
    w.save_action.trigger()
    assert "Quit the game" in dialogs.texts()
    assert quest.pushes() == []
    assert store.list() == []
    assert w.windowTitle().endswith("*")  # edits kept


def test_about_has_promise(qtbot, store, settings, tmp_path, monkeypatch):
    assert "never reads, changes or creates run, score or stats data" in mw.ABOUT_TEXT
    assert ("Single-player save tool. It never reads, changes or creates run, score or stats data. "
            "Restoring copies your own backup back unchanged.") in mw.ABOUT_TEXT
    assert "Not affiliated with RUST LTD." in mw.ABOUT_TEXT
    w = make_window(qtbot, store, settings, tmp_path)
    dialogs = Dialogs(monkeypatch, "about")
    w.about_action.trigger()
    assert "never reads, changes or creates run, score or stats data" in dialogs.texts()


def test_restore_dialog_slots(qtbot, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy, 2: profile_copy})
    h = Headset(quest.runner, "FAKE123")
    backup = Backup(tmp_path, None, "headset", "FAKE123", None, 2, {})
    d = RestoreDialog(backup, [RestoreTarget("Quest_3 FAKE123", h, h.profiles())])
    qtbot.addWidget(d)
    assert d.slot_numbers() == [0, 2]
    assert d.chosen()[1] == 2  # the backup's own slot by default
    d.experimental.setChecked(True)
    assert d.slot_numbers() == list(range(10))
    d.experimental.setChecked(False)
    assert d.slot_numbers() == [0, 2]


# --- rulings and safety --------------------------------------------------------------------

def test_loading_never_dirties(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.spawner.show_hidden.setChecked(True)
    w.spawner.show_hidden.setChecked(False)
    for i in range(w.tabs.count()):
        w.tabs.setCurrentIndex(i)
    assert w.profile.dirty() == set()
    assert "*" not in w.windowTitle()


def test_edit_and_revert_clears_star(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.economy.metal.setValue(5)
    assert w.windowTitle().endswith("*")
    w.economy.metal.setValue(1934)
    assert not w.windowTitle().endswith("*")


def test_progress_tab(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    pt = w.progress
    assert pt.xp.minimum() == 0 and pt.xp.maximum() == XP_LIMIT - 1
    assert pt.xp.value() == 21382
    assert pt.level_label.text() == "13"
    assert pt.set_level.minimum() == 1 and pt.set_level.maximum() == MAX_LEVEL
    pt.set_level.setValue(MAX_LEVEL)
    pt.set_level_button.click()
    assert fields.get_xp(w.profile) == xp_for_level(MAX_LEVEL)
    assert pt.xp.value() == xp_for_level(MAX_LEVEL)
    assert pt.level_label.text() == str(MAX_LEVEL)
    pt.xp.setValue(XP_LIMIT - 1)  # far past level 250: shown as the formula gives it
    assert int(pt.level_label.text()) > MAX_LEVEL


def test_progress_out_of_range_xp_not_written(qtbot, store, settings, tmp_path, profile_copy):
    p = Profile.load(profile_copy)
    d = p.data("Experience")
    d["Experience"] = XP_LIMIT + 5
    p.set_data("Experience", d)
    p.write(profile_copy)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.progress.level_label.text() == "—"
    assert w.profile.dirty() == set()


def test_spawner_item_in_two_folders(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    rows = w.spawner.rows_for(SKORPION)
    assert len(rows) == 2
    assert {r.parent().text(0) for r in rows} == {"Machine Pistol", "Submachine Gun"}
    rows[0].setCheckState(0, Qt.CheckState.Checked)
    assert all(r.checkState(0) == Qt.CheckState.Checked for r in rows)
    assert SKORPION in fields.get_unlocks(w.profile)
    rows[1].setCheckState(0, Qt.CheckState.Unchecked)
    assert all(r.checkState(0) == Qt.CheckState.Unchecked for r in rows)
    assert SKORPION not in fields.get_unlocks(w.profile)
    assert w.profile.dirty() == set()  # back to the original list


def test_spawner_unknown_items_kept(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    before = fields.get_unlocks(w.profile)
    unknown = find_item(w.spawner.tree, "Unknown items")
    assert unknown.childCount() == len(before)  # none of them is in the small catalog
    assert all(unknown.child(i).checkState(0) == Qt.CheckState.Checked
               for i in range(unknown.childCount()))
    w.spawner.rows_for(COACH)[0].setCheckState(0, Qt.CheckState.Checked)
    assert fields.get_unlocks(w.profile) == before + [COACH]
    unknown.child(0).setCheckState(0, Qt.CheckState.Unchecked)
    assert fields.get_unlocks(w.profile) == before[1:] + [COACH]


def test_spawner_folder_toggle(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    firearms = find_exact(w.spawner.tree, "Firearms")
    firearms.setCheckState(0, Qt.CheckState.Checked)
    unlocks = fields.get_unlocks(w.profile)
    for i in (COACH, SKORPION, "extref://footlong.base/SimpleGun"):
        assert i in unlocks
    assert "extref://footlong.base/M9Bayonet" not in unlocks
    firearms.setCheckState(0, Qt.CheckState.Unchecked)
    assert w.profile.dirty() == set()


def test_spawner_folder_labels(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    find_item(w.spawner.tree, "Break Action Shotgun")
    find_item(w.spawner.tree, "Bayonets")


def test_flags_tab(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    meat = w.flags.spin_for(MEAT_CAP)
    assert meat.value() == 3 and meat.maximum() == 10
    assert MEAT_CAP in fields.get_flags(w.profile)
    assert STORE_A not in fields.get_flags(w.profile)  # shown, but not written until edited
    meat.setValue(10)
    assert fields.get_flags(w.profile)[MEAT_CAP] == 10
    w.flags.spin_for(STORE_A).setValue(2)
    assert fields.get_flags(w.profile)[STORE_A] == 2


def test_merchant_checkboxes(qtbot, store, settings, tmp_path, profile_copy):
    """Hub merchants show as Unlocked checkboxes: checked writes 2, unchecked writes 1."""
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    titles = [b.title() for b in w.flags.widget().findChildren(QGroupBox)]
    assert "Hub merchants" in titles
    starter, pocket = w.flags.check_for(STARTER), w.flags.check_for(POCKET)
    assert starter.isChecked()  # the fixture save has FoundMerchant_0_StarterMeat = 2
    assert not pocket.isChecked() and POCKET not in fields.get_flags(w.profile)  # absent = 1
    pocket.setChecked(True)
    assert fields.get_flags(w.profile)[POCKET] == 2
    starter.setChecked(False)
    assert fields.get_flags(w.profile)[STARTER] == 1
    w.flags.set_read_only(True)
    assert not starter.isEnabled() and not pocket.isEnabled()


def test_loadout_checkboxes(qtbot, store, settings, tmp_path, profile_copy):
    """Facility loadouts show as Unlocked checkboxes: checked writes 1, unchecked writes 0."""
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    titles = [b.title() for b in w.flags.widget().findChildren(QGroupBox)]
    assert "Facility loadouts" in titles
    maint, sentry = w.flags.check_for(MAINTENANCE), w.flags.check_for(SENTRY)
    assert maint.isChecked()  # the fixture save has LoadoutUnlock_1_Maintence = 1
    assert not sentry.isChecked() and SENTRY not in fields.get_flags(w.profile)  # absent = 0
    sentry.setChecked(True)
    assert fields.get_flags(w.profile)[SENTRY] == 1
    maint.setChecked(False)
    assert fields.get_flags(w.profile)[MAINTENANCE] == 0
    noise = w.flags.check_for(NOISEMAKER)  # every campaign loadout is unlockable
    assert not noise.isChecked()
    noise.setChecked(True)
    assert fields.get_flags(w.profile)[NOISEMAKER] == 1


def test_orphan_warning_row(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy}, orphans=[0])
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    path = f"{SAVE_ROOT}/.Profile0.h3vr2save_old"
    row = find_item(w.sources, "leftover safety copy")
    assert row.text(0) == (f"Profile 0 has a leftover safety copy at {path} — saving to this "
                           f"headset is blocked until it is resolved.")
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    w.economy.money.setValue(5)
    assert not w.save_action.isEnabled()


def test_headset_listing(qtbot, store, settings, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy, 3: profile_copy})
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    head = find_item(w.sources, "Headset (")
    assert head.text(0) == "Headset (Quest_3 FAKE123)"
    assert [head.child(i).text(0) for i in range(head.childCount())] == ["Profile 0", "Profile 3"]


def test_headset_save_reloads(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    w.economy.money.setValue(1)
    calls = []

    def fake_save(h, n, edited, st, workdir):
        calls.append((n, edited.dirty()))
        return service.PushResult(True, None, [])
    monkeypatch.setattr(mw.service, "save_to_headset", fake_save)
    Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    assert calls == [(0, {"Economy"})]
    assert not w.windowTitle().endswith("*")
    assert w.economy.money.value() == 7341  # reloaded from a fresh pull of the (unchanged) fake


def test_switch_source_with_unsaved_edits_asks(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    other = tmp_path / "other" / "Profile1"
    shutil.copytree(profile_copy, other)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.economy.money.setValue(5)
    dialogs = Dialogs(monkeypatch, "question", answer=QMessageBox.StandardButton.No)
    w.open_folder(other)
    assert len(dialogs.calls) == 1
    assert w.economy.money.value() == 5  # stayed
    dialogs.default = QMessageBox.StandardButton.Yes
    w.open_folder(other)
    assert w.economy.money.value() == 7341
    assert not w.windowTitle().endswith("*")


def test_backups_listed_and_legacy_label(qtbot, store, settings, tmp_path, profile_copy):
    store.create(profile_copy, source="folder", serial=None, game_version=None, profile=0)
    legacy = store.root / "2026-01-02_030405" / "SaveData" / "Profile1"
    shutil.copytree(profile_copy, legacy)
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    pcb = find_item(w.sources, "PC backups")
    labels = [pcb.child(i).text(0) for i in range(pcb.childCount())]
    assert len(labels) == 2
    assert any("(legacy, unverified)" in l and "Profile 1" in l for l in labels)
    assert sum("(legacy, unverified)" in l for l in labels) == 1


def test_backup_is_read_only_and_restorable(qtbot, store, settings, tmp_path, profile_copy):
    store.create(profile_copy, source="folder", serial=None, game_version=None, profile=0)
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    pcb = find_item(w.sources, "PC backups")
    w.sources.setCurrentItem(pcb.child(0))
    assert w.economy.money.value() == 7341
    assert not w.save_action.isEnabled()
    assert w.restore_action.isEnabled()
    assert not w.economy.money.isEnabled()


def _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest):
    store.create(profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0)
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    w.sources.setCurrentItem(find_item(w.sources, "PC backups").child(0))
    # accept the dialog with its defaults (first target, the backup's own slot)
    monkeypatch.setattr(mw.RestoreDialog, "exec", lambda self: 1)
    return w


def test_restore_unreadable_run_state_asks_then_overrides(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    w = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    calls = []

    def fake_restore(backup, target, n, st, *, replace_unreadable_run_state=False):
        calls.append((n, replace_unreadable_run_state))
        if not replace_unreadable_run_state:
            raise service.RunStateUnreadableError("cannot read run state")
        return service.PushResult(True, None, [])
    monkeypatch.setattr(mw.service, "restore", fake_restore)
    dialogs = Dialogs(monkeypatch, "warning", "information", answer=QMessageBox.StandardButton.Yes)
    w.restore_action.trigger()
    assert calls == [(0, False), (0, True)]
    assert ("warning", "Run state unreadable",
            "The run state of Profile 0 could not be read. Replace it anyway?") in dialogs.calls


def test_restore_unreadable_run_state_no_stops(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    w = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    calls = []

    def fake_restore(backup, target, n, st, *, replace_unreadable_run_state=False):
        calls.append(replace_unreadable_run_state)
        raise service.RunStateUnreadableError("cannot read run state")
    monkeypatch.setattr(mw.service, "restore", fake_restore)
    Dialogs(monkeypatch, "warning", answer=QMessageBox.StandardButton.No)
    w.restore_action.trigger()
    assert calls == [False]


def test_restore_guard_error_not_overridable(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy}, running=True)
    w = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    dialogs = Dialogs(monkeypatch, "critical")
    w.restore_action.trigger()
    assert dialogs.calls and "Quit the game" in dialogs.texts()
    assert quest.pushes() == []


def test_storage_tab_lists_pages(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    assert st.page_count() == 2
    names = st.listed_names()
    assert "Health Capsule" in names and "Škorpion vz. 61" in names  # nested child included
    grid = st.grid
    assert grid.rows == 8 and grid.cols == 12


def test_storage_unopened_page_is_labelled(qtbot, store, settings, tmp_path, profile_unopened_page):
    """A page the game saved as 0x0 with no items is shown as a note, not an empty grid."""
    from conftest import UNOPENED_PAGE
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_unopened_page)
    st = w.storage
    assert st.page_count() == 6
    assert "Health Capsule" in st.listed_names()
    assert "not opened" in st.page.itemText(UNOPENED_PAGE)
    assert st.empty_note.isHidden() and not st.grid_box.isHidden()
    st.page.setCurrentIndex(UNOPENED_PAGE)
    assert st.empty_note.text() == "Empty page (not opened in the game yet)"
    assert not st.empty_note.isHidden() and st.grid_box.isHidden()
    assert st.list.topLevelItemCount() == 0
    st.page.setCurrentIndex(0)
    assert st.empty_note.isHidden() and not st.grid_box.isHidden()
    assert st.grid.rows == 8 and st.grid.cols == 12


def test_storage_picker_filters_by_can_add(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    ids = [i.id for i in w.storage.addable_items()]
    assert CAPSULE in ids and "extref://footlong.base/CoachGun12g" in ids  # any storable item
    assert len(ids) == len([i for i in w.catalog.items if i.storable and i.footprint])


def _free_cell(st):
    """A table (row, col) whose cell is free for the placing item on the shown page."""
    gw, gh = st._grid_wh
    return next((r, c) for r in range(gh) for c in range(gw) if st.spot_fits(st.spot_at(r, c)))


def test_storage_grid_draws_row_zero_at_the_bottom(qtbot, store, settings, tmp_path, profile_copy):
    """rectMin y counts up from the bottom of the page (the game's local y points up)."""
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    g = w.storage.grid
    t = g.tile_at(7, 0)  # the bottom row of the drawing
    assert t.name.startswith("PowerupCapsule_MuscleMeat") and (t.top, t.col) == (7, 0)  # rectMin [0, 0]
    assert g.tile_at(0, 8) is None  # the top of the free column


def test_storage_add_item_places_where_clicked(qtbot, store, settings, tmp_path, profile_copy,
                                              monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    n = len(st.listed_names())
    monkeypatch.setattr(st, "pick_item", lambda: w.catalog.by_id(CAPSULE))
    st.add_button.click()
    assert st.placing is not None and not st.placing_bar.isHidden()
    assert w.profile.dirty() == set()  # nothing is added until a cell is clicked
    r, c = _free_cell(st)
    st.grid.clicked.emit(r, c)
    new = w.profile.data("Inventory")["InventoryPages"][0]["items"][-1]
    assert new["rectMin"] == [c, 7 - r]
    assert len(st.listed_names()) == n + 1
    assert st.placing is None and st.placing_bar.isHidden()
    assert w.windowTitle().endswith("*")


def test_storage_keep_placing(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    st.start_placing(w.catalog.by_id(CAPSULE))
    st.keep_placing.setChecked(True)
    for _ in range(2):
        st.grid.clicked.emit(*_free_cell(st))
    assert st.placing is not None
    assert len(w.profile.data("Inventory")["InventoryPages"][0]["items"]) == 14 + 2


def test_storage_place_with_the_real_mouse(qtbot, store, settings, tmp_path, profile_copy):
    """Mouse tracking, the outline and a real click, not emitted signals."""
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.resize(1200, 800)
    w.show()
    qtbot.waitExposed(w)
    w.tabs.setCurrentWidget(w.storage)
    st, g = w.storage, w.storage.grid
    st.start_placing(w.catalog.by_id(CAPSULE))
    r, c = _free_cell(st)
    at = g.cell_rect(r, c).center()
    # a real move event (QTest.mouseMove only moves the cursor on the offscreen platform)
    QApplication.sendEvent(g, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(at), QPointF(g.mapToGlobal(at)),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert g.ghost == (r, c, 1, 1, True)
    QTest.mouseClick(g, Qt.MouseButton.LeftButton, pos=at)
    new = w.profile.data("Inventory")["InventoryPages"][0]["items"][-1]
    assert new["rectMin"] == [c, 7 - r]
    assert st.placing is None


def test_storage_damaged_item_still_shows_its_cell(qtbot, store, settings, tmp_path, profile_copy):
    """An item that runs off the page is drawn on its rectMin cell, not left as a blank cell."""
    def mangle(env):
        env["Data"]["InventoryPages"][1]["items"].append(
            {"contents": {"Objects": [{"ItemDef": CAPSULE}]}, "rectMin": [11, 0], "rectSize": [2, 1],
             "position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0]})
    _rewrite(profile_copy, "Inventory", mangle)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    st.page.setCurrentIndex(1)
    t = st.grid.tile_at(7, 11)
    assert t.name == "Health Capsule" and (t.w, t.h) == (1, 1) and not t.movable


def test_storage_click_on_taken_cell_is_refused(qtbot, store, settings, tmp_path, profile_copy,
                                               monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    st.start_placing(w.catalog.by_id(CAPSULE))
    dialogs = Dialogs(monkeypatch, "warning")
    st.grid.clicked.emit(7, 0)  # rectMin [0, 0] holds an item
    assert "does not fit there" in dialogs.texts()
    assert w.profile.dirty() == set() and st.placing is not None


def test_storage_hover_outline(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st, g = w.storage, w.storage.grid
    st.start_placing(w.catalog.by_id(CAPSULE))
    r, c = _free_cell(st)
    g.hovered.emit(r, c)
    assert g.ghost == (r, c, 1, 1, True)  # green
    g.hovered.emit(7, 0)
    assert g.ghost == (7, 0, 1, 1, False)  # red: an item is there
    g.left.emit()
    assert g.ghost is None
    g.hovered.emit(7, 0)
    st.stop_placing()
    assert g.ghost is None


def test_storage_hover_without_placing_changes_nothing(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    st.grid.hovered.emit(0, 11)
    assert st.grid.ghost is None


def test_storage_clicking_an_item_selects_its_row(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    st.grid.clicked.emit(7, 0)
    assert st.list.currentItem().text(0).startswith("PowerupCapsule_MuscleMeat")
    assert st.grid.selected == st.grid.tile_at(7, 0).number
    assert w.profile.dirty() == set()


def test_storage_placing_stops(qtbot, store, settings, tmp_path, profile_copy):
    """Esc, Stop placing, read-only and opening another save all leave placing mode."""
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    capsule = w.catalog.by_id(CAPSULE)
    st.start_placing(capsule)
    st.stop_button.click()
    assert st.placing is None
    st.start_placing(capsule)
    st.set_read_only(True)
    assert st.placing is None
    st.start_placing(capsule)  # refused while read-only
    assert st.placing is None and st.placing_bar.isHidden()
    st.set_read_only(False)
    st.start_placing(capsule)
    st.load(w.profile, w.catalog)
    assert st.placing is None
    st.start_placing(capsule)
    st.grid.setFocus()
    QTest.keyClick(st.grid, Qt.Key.Key_Escape)
    assert st.placing is None


def test_storage_first_free_spot(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    st.start_placing(w.catalog.by_id(CAPSULE))
    st.first_free_button.click()
    assert w.profile.data("Inventory")["InventoryPages"][0]["items"][-1]["rectMin"] == [8, 1]
    assert st.placing is None


def test_storage_no_room_shown(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    monkeypatch.setattr(w.storage, "pick_item", lambda: w.catalog.by_id(CAPSULE))

    def full(*a, **k):
        raise NoRoomError("no room for Health Capsule (1x1)")
    monkeypatch.setattr("h3vr2save.model.purchase.add_item", full)
    dialogs = Dialogs(monkeypatch, "warning")
    w.storage.add_button.click()
    w.storage.first_free_button.click()
    assert "no room for Health Capsule" in dialogs.texts()
    assert w.profile.dirty() == set()


def test_quick_groups_follow_spawner_folders(qtbot, store, settings, tmp_path, profile_copy):
    from h3vr2save.ui.inventory_tab import quick_groups
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    groups = dict(quick_groups(w.catalog))
    assert [i.id for i in groups["Consumables"]] == [CAPSULE]
    assert "extref://footlong.base/CoachGun12g" in [i.id for g in groups.values() for i in g]


def test_quick_add_dialog_counts_and_skips(qtbot):
    from h3vr2save.catalog import Catalog
    from h3vr2save.ui.inventory_tab import QuickAddDialog
    cat = Catalog.load(Path(__file__).parent / "fixtures" / "catalog_small.json")
    capsule = cat.by_id(CAPSULE)
    d = QuickAddDialog([("Consumables", [capsule])], {CAPSULE}, items=list(cat.items))
    qtbot.addWidget(d)
    ok = d.buttons.button(d.buttons.StandardButton.Ok)
    assert d.chosen() == [] and not ok.isEnabled()
    d.group.setCurrentIndex(1)  # picking a group ticks its items
    assert d.chosen() == [] and "already in storage" in d.summary.text()  # skipped
    d.skip.setChecked(False)
    assert d.chosen() == [capsule] and ok.isEnabled() and ok.text() == "Add 1"
    assert d.experimental_note.isHidden()  # capsules are confirmed


def test_quick_add_searches_every_item_by_name(qtbot):
    from h3vr2save.catalog import Catalog
    from h3vr2save.ui.inventory_tab import QuickAddDialog
    cat = Catalog.load(Path(__file__).parent / "fixtures" / "catalog_small.json")
    d = QuickAddDialog([], set(), items=list(cat.items))
    qtbot.addWidget(d)
    d.search.setText("coach")
    shown = [d.list.item(n) for n in range(d.list.count()) if not d.list.item(n).isHidden()]
    assert [r.text() for r in shown] == ["Coach Gun 12ga  (4×2)"]
    d.check_shown.click()
    assert [i.id for i in d.chosen()] == ["extref://footlong.base/CoachGun12g"]
    assert not d.experimental_note.isHidden()  # a gun goes in with no extra parts


def test_quick_add_adds_and_reports(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    st = w.storage
    asked = []

    def ask(groups, stored):
        asked.append(stored)
        return [w.catalog.by_id(CAPSULE)]
    monkeypatch.setattr(st, "ask_quick_add", ask)
    dialogs = Dialogs(monkeypatch, "information", "warning")
    n = len(st.listed_names())
    st.quick_button.click()
    assert CAPSULE in asked[0]  # the dialog is told what is already stored
    assert len(st.listed_names()) == n + 1
    assert dialogs.calls[0][0] == "information" and "Added 1 of 1" in dialogs.texts()
    assert w.windowTitle().endswith("*")


def test_quick_add_cancel_changes_nothing(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    monkeypatch.setattr(w.storage, "ask_quick_add", lambda groups, stored: None)
    w.storage.quick_button.click()
    assert w.profile.dirty() == set()


def test_quick_add_reports_what_did_not_fit(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    from h3vr2save.model.inventory import AddManyResult
    from h3vr2save.ui import inventory_tab
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    capsule = w.catalog.by_id(CAPSULE)
    monkeypatch.setattr(w.storage, "ask_quick_add", lambda groups, stored: [capsule])
    monkeypatch.setattr(inventory_tab, "add_many", lambda p, items, **k: AddManyResult(
        no_room=[capsule], reason="no room for Health Capsule (1x1)"))
    dialogs = Dialogs(monkeypatch, "information", "warning")
    w.storage.quick_button.click()
    assert dialogs.calls[0][0] == "warning"
    assert "1 did not fit: Health Capsule" in dialogs.texts() and "Base & Levels" in dialogs.texts()
    assert w.profile.dirty() == set()


def test_quick_add_disabled_when_read_only(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.storage.quick_button.isEnabled()
    w.storage.set_read_only(True)
    assert not w.storage.quick_button.isEnabled()


def test_adb_missing_offers_download_but_never_auto(qtbot, store, settings, tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "find_adb", lambda setting: None)

    def no_download(*a, **k):
        raise AssertionError("downloaded without consent")
    monkeypatch.setattr("h3vr2save.ui.settings.download_platform_tools", no_download)
    dialogs = Dialogs(monkeypatch, "question", answer=QMessageBox.StandardButton.No)
    w = mw.MainWindow(store=store, settings=settings, catalog_loader=small_catalog, runner=None,
                      workdir=tmp_path / "work")
    qtbot.addWidget(w, before_close_func=_forget_edits)
    w.refresh()
    assert len(dialogs.calls) == 1
    assert "platform-tools" in dialogs.texts()
    find_item(w.sources, "adb not found")


def test_adb_download_with_consent(qtbot, store, settings, tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "find_adb", lambda setting: None)
    got = []

    def fake_download(dest, progress):
        progress(50, 100)
        progress(100, 100)
        exe = Path(dest) / "platform-tools" / "adb.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        got.append(dest)
        return exe
    monkeypatch.setattr("h3vr2save.ui.settings.download_platform_tools", fake_download)
    monkeypatch.setattr("h3vr2save.ui.settings.adb_download_dir", lambda: tmp_path / "tools")
    Dialogs(monkeypatch, "question", "information", answer=QMessageBox.StandardButton.Yes)
    w = mw.MainWindow(store=store, settings=settings, catalog_loader=small_catalog, runner=None,
                      workdir=tmp_path / "work")
    qtbot.addWidget(w, before_close_func=_forget_edits)
    monkeypatch.setattr(mw, "find_adb", lambda setting: Path(setting) if setting else None)
    monkeypatch.setattr(mw, "subprocess_runner",
                        lambda adb: FakeRunner().on("devices -l", 0, "List of devices attached\n"))
    w.refresh()
    assert got == [tmp_path / "tools"]
    assert settings.adb_path == str(tmp_path / "tools" / "platform-tools" / "adb.exe")


def test_settings_roundtrip(tmp_path):
    s = AppSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert s.adb_path == ""
    s.adb_path = "C:/tools/adb.exe"
    s.backup_root = str(tmp_path / "b")
    s2 = AppSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert s2.adb_path == "C:/tools/adb.exe"
    assert s2.backup_root == str(tmp_path / "b")


def test_workers_async_delivers_on_main_thread(qtbot):
    import threading
    workers.set_synchronous(False)
    main = threading.get_ident()
    seen = []
    workers.run(lambda: threading.get_ident() != main,
                lambda r: seen.append(("done", r, threading.get_ident() == main)),
                lambda e: seen.append(("err", e)))
    qtbot.waitUntil(lambda: bool(seen), timeout=5000)
    assert seen == [("done", True, True)]
    errs = []
    workers.run(lambda: 1 / 0, lambda r: None, errs.append)
    qtbot.waitUntil(lambda: bool(errs), timeout=5000)
    assert isinstance(errs[0], ZeroDivisionError)
    prog = []
    workers.run(lambda report: (report(1, 2), "ok")[1], prog.append, errs.append,
                on_progress=lambda a, b: prog.append((a, b, threading.get_ident() == main)))
    qtbot.waitUntil(lambda: "ok" in prog, timeout=5000)
    assert prog == [(1, 2, True), "ok"]


def test_entry_point_declared():
    text = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert 'h3vr2save = "h3vr2save.app:main"' in text
    from h3vr2save import app
    assert callable(app.main)


def test_capacity_warning(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.economy.warning.text() == ""  # Meat 1132 under MeatCapacity 3 -> 2000
    w.economy.meat.setValue(2500)
    assert "2,000" in w.economy.warning.text()
    assert fields.get_economy(w.profile).meat == 2500  # warned, not blocked
    w.flags.spin_for(MEAT_CAP).setValue(4)  # capacity 3000
    assert w.economy.warning.text() == ""


def test_flag_saved_above_max_not_clamped(qtbot, store, settings, tmp_path, profile_copy):
    p = Profile.load(profile_copy)
    fields.set_flag(p, MEAT_CAP, 42)
    p.write(profile_copy)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.flags.spin_for(MEAT_CAP).value() == 42
    assert w.profile.dirty() == set()


def test_close_and_switch_refused_during_restore(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy})
    w = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    seen = {}

    def fake_restore(backup, target, n, st, *, replace_unreadable_run_state=False):
        seen["closed"] = w.close()
        before = w.sources.currentItem()
        w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
        seen["stayed"] = w.sources.currentItem() is before
        return service.PushResult(True, None, [])
    monkeypatch.setattr(mw.service, "restore", fake_restore)
    dialogs = Dialogs(monkeypatch, "warning", "information")
    w.restore_action.trigger()
    assert seen == {"closed": False, "stayed": True}
    assert any(name == "warning" and "still running" in text for name, _, text in dialogs.calls)


def test_stale_load_does_not_replace_reselected_source(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    other = tmp_path / "other" / "Profile1"
    shutil.copytree(profile_copy, other)
    p = Profile.load(other)
    fields.set_economy(p, fields.Economy(1, 2, 3, 4))
    p.write(other)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.open_folder(other)  # adds the row (loads it synchronously)
    w.open_folder(profile_copy)
    assert w.economy.money.value() == 7341
    queued = []
    monkeypatch.setattr(mw.workers, "run", lambda fn, done, err, on_progress=None: queued.append((fn, done, err)))
    w.sources.setCurrentItem(w.sources.find_key(mw.FolderSource(other).key))  # load of B pending
    w.sources.setCurrentItem(w.sources.find_key(mw.FolderSource(profile_copy).key))  # back to A
    for fn, done, err in queued:
        done(fn())
    assert w.economy.money.value() == 7341
    assert str(profile_copy) in w.windowTitle()


# --- fix round 1 ---------------------------------------------------------------------------

def _set_orphans(quest, orphans):
    quest.runner.rules = [r for r in quest.runner.rules if r[0] != "ls -a "]
    quest.runner.on("ls -a ", 0, "".join(f"Profile{n}\n" for n in quest.slots)
                    + "".join(f".Profile{n}.h3vr2save_old\n" for n in orphans))


def test_orphan_block_follows_refresh(qtbot, store, settings, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy})
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    w.economy.money.setValue(5)
    assert w.save_action.isEnabled()
    _set_orphans(quest, [2])  # a new leftover copy shows up on the next refresh
    w.refresh()
    assert not w.save_action.isEnabled()
    assert "leftover safety copy" in w.banner.text()
    _set_orphans(quest, [])  # resolved
    w.refresh()
    assert w.save_action.isEnabled()
    assert w.banner.text() == ""
    assert w.economy.money.value() == 5  # edits kept across refreshes


def test_restore_dialog_missing_own_slot_selects_nothing(qtbot, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy, 2: profile_copy})
    h = Headset(quest.runner, "FAKE123")
    backup = Backup(tmp_path, None, "headset", "FAKE123", None, 1, {})
    d = RestoreDialog(backup, [RestoreTarget("Quest_3 FAKE123", h, h.profiles())])
    qtbot.addWidget(d)
    ok = d.buttons.button(d.buttons.StandardButton.Ok)
    assert d.slot_numbers() == [0, 2]
    assert d.slot_combo.currentIndex() == -1
    assert d.chosen() == (None, None)
    assert not ok.isEnabled()
    d.slot_combo.setCurrentIndex(1)
    assert d.chosen() == (h, 2)
    assert ok.isEnabled()


def test_restore_dialog_blocked_target(qtbot, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy})
    h = Headset(quest.runner, "FAKE123")
    backup = Backup(tmp_path, None, "headset", "FAKE123", None, 0, {})
    d = RestoreDialog(backup, [RestoreTarget("Quest_3 FAKE123", h, [0], blocked="blocked text")])
    qtbot.addWidget(d)
    assert not d.buttons.button(d.buttons.StandardButton.Ok).isEnabled()
    assert d.chosen() == (None, None)
    assert "blocked text" in d.blocked_label.text()


def test_orphan_blocks_restore_to_headset(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    quest = FakeQuest({0: profile_copy}, orphans=[2])
    w = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    [t] = w.restore_targets()
    assert t.blocked is not None and "leftover safety copy" in t.blocked

    def no_restore(*a, **k):
        raise AssertionError("restored onto a headset with a leftover safety copy")
    monkeypatch.setattr(mw.service, "restore", no_restore)
    w.restore_action.trigger()  # dialog accepted with defaults, but nothing can be chosen
    assert quest.pushes() == []


def test_settings_disabled_while_busy(qtbot, store, settings, tmp_path):
    w = make_window(qtbot, store, settings, tmp_path)
    assert w.settings_action.isEnabled()
    w._begin()
    assert not w.settings_action.isEnabled()
    w._end()
    assert w.settings_action.isEnabled()


# --- final review fixes --------------------------------------------------------------------

def _rewrite(profile: Path, name: str, change) -> None:
    """Apply change(envelope) to <profile>/footlong.base/<name>.json.gz and write it back."""
    import gzip
    import json
    f = profile / "footlong.base" / f"{name}.json.gz"
    env = json.loads(gzip.decompress(f.read_bytes()))
    change(env)
    f.write_bytes(gzip.compress(json.dumps(env).encode()))


def _tabs_of(w):
    return {"Economy": w.economy, "Experience": w.progress, "VendOS": w.spawner,
            "Flags": w.flags, "Inventory": w.storage, "PlayerHubState": w.gear,
            "Cosmetics": w.cosmetics, "Stores": w.stock, "ScanData": w.scans}


@pytest.mark.parametrize("name", ["Economy", "Experience", "Flags", "Inventory", "PlayerHubState",
                                  "Cosmetics", "Stores", "ScanData"])
def test_missing_file_tab_says_not_in_this_save(qtbot, store, settings, tmp_path, profile_copy, name):
    """I1: a save without one of the edited files opens; that tab is cleared and disabled,
    every other tab shows the new save (never a mix of two saves)."""
    other = tmp_path / "other" / "Profile0"
    shutil.copytree(profile_copy, other)
    (other / "footlong.base" / f"{name}.json.gz").unlink()
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.open_folder(other)
    assert w.source.path == other and str(other) in w.windowTitle()
    for n, tab in _tabs_of(w).items():
        i = w.tabs.indexOf(tab)
        if n == name:
            assert tab.profile is None
            assert not w.tabs.isTabEnabled(i)
            assert "not in this save" in w.tabs.tabText(i)
        else:
            assert tab.profile is w.profile, n
            assert w.tabs.isTabEnabled(i)
            assert "not in this save" not in w.tabs.tabText(i)
    if name == "Flags":
        assert w.flags._spins == {}
    assert w.profile.dirty() == set()
    w.open_folder(profile_copy)  # a full save again: every tab back
    assert all(t.profile is w.profile for t in _tabs_of(w).values())
    assert all(w.tabs.isTabEnabled(i) for i in range(w.tabs.count()))
    assert not any("not in this save" in w.tabs.tabText(i) for i in range(w.tabs.count()))


NO_VENDOS = ("No unlock list yet. Upload any design at the VendO terminal once, then the editor "
             "can unlock items here.")


def test_no_vendos_spawner_explains_upload_once(qtbot, store, settings, tmp_path, profile_copy,
                                                monkeypatch):
    """Owner decision: the editor never creates VendOS. A save without it gets a Spawner tab that
    says how to get an unlock list, not the generic "not in this save"."""
    other = tmp_path / "other" / "Profile0"
    shutil.copytree(profile_copy, other)
    (other / "footlong.base" / "VendOS.json.gz").unlink()
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(other)
    i = w.tabs.indexOf(w.spawner)
    assert w.tabs.isTabEnabled(i)  # the message must be readable
    assert "not in this save" not in w.tabs.tabText(i)
    assert w.tabs.tabToolTip(i) == NO_VENDOS
    assert w.spawner.profile is None and w.spawner.tree.topLevelItemCount() == 0
    assert w.spawner.note.text() == NO_VENDOS
    assert not w.spawner.note.isHidden() and w.spawner.tree.isHidden()
    assert w.spawner.search.isHidden() and w.spawner.all_button.isHidden()
    w.spawner.all_button.click()  # nothing to edit, nothing written
    assert w.profile.dirty() == set()
    # other edits save without creating VendOS
    w.economy.money.setValue(4242)
    Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    assert not (other / "footlong.base" / "VendOS.json.gz").exists()
    assert fields.get_economy(Profile.load(other)).money == 4242
    # a save with VendOS shows the tree again
    w.open_folder(profile_copy)
    assert w.spawner.note.isHidden() and not w.spawner.tree.isHidden()
    assert not w.spawner.search.isHidden()
    assert w.spawner.tree.topLevelItemCount() > 0
    assert w.tabs.tabToolTip(i) == ""


def _junk_economy(p):
    (p / "footlong.base" / "Economy.json.gz").write_bytes(b"not gzip at all")


def _junk_inventory(p):
    (p / "footlong.base" / "Inventory.json.gz").write_bytes(b"\x1f\x8b broken")


_BROKEN = {
    "economy not gzip": _junk_economy,
    "inventory not gzip": _junk_inventory,
    "economy without Money": lambda p: _rewrite(p, "Economy", lambda e: e["Data"].pop("Money")),
    "experience without key": lambda p: _rewrite(p, "Experience", lambda e: e["Data"].clear()),
    "flags not a mapping": lambda p: _rewrite(p, "Flags", lambda e: e["Data"].update(Flags=[1, 2])),
    "unlocks not a list": lambda p: _rewrite(p, "VendOS", lambda e: e["Data"].update(UploadedItems="x")),
    "unlock id not text": lambda p: _rewrite(p, "VendOS", lambda e: e["Data"].update(UploadedItems=[{}])),
    "envelope without Data": lambda p: _rewrite(p, "Flags", lambda e: e.pop("Data")),
}


@pytest.mark.parametrize("breakage", list(_BROKEN), ids=list(_BROKEN))
def test_unreadable_save_switches_nothing(qtbot, store, settings, tmp_path, profile_copy,
                                          monkeypatch, breakage):
    """I1: a file that cannot be read stops the whole switch: "Cannot open save" is shown and
    the window, every tab and the selected row stay on the save that was open."""
    other = tmp_path / "other" / "Profile0"
    shutil.copytree(profile_copy, other)
    _BROKEN[breakage](other)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    old_src, old_profile, title = w.source, w.profile, w.windowTitle()
    dialogs = Dialogs(monkeypatch, "critical")
    w.open_folder(other)
    assert [c[1] for c in dialogs.calls] == ["Cannot open save"]
    assert w.source is old_src and w.profile is old_profile and w.windowTitle() == title
    for n, tab in _tabs_of(w).items():
        assert tab.profile is old_profile, n
    assert w.sources.current_source().key == old_src.key
    assert w._busy == 0
    w.economy.meat.setValue(5)  # edits still reach the shown save
    assert old_profile.dirty() == {"Economy"}


def test_tab_load_failure_rolls_back(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    """I1 backstop: if a tab still fails while showing a save, the previous save comes back."""
    other = tmp_path / "other" / "Profile0"
    shutil.copytree(profile_copy, other)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    old_profile = w.profile
    real = w.storage.load

    def boom(p, cat):
        if p is not old_profile:
            raise RuntimeError("tab exploded")
        real(p, cat)
    monkeypatch.setattr(w.storage, "load", boom)
    dialogs = Dialogs(monkeypatch, "critical")
    w.open_folder(other)
    assert dialogs.calls and dialogs.calls[0][1] == "Cannot open save"
    assert w.profile is old_profile
    assert all(t.profile is old_profile for t in _tabs_of(w).values())
    assert w.sources.current_source().key == ("folder", str(profile_copy))


@pytest.mark.parametrize("raw", [-5, "lots", 1.5, 2**40])
def test_economy_value_widget_cannot_show_is_left_alone(qtbot, store, settings, tmp_path,
                                                         profile_copy, raw):
    """I1: like Progress and Flags, a saved Economy value the box cannot show is never written
    back when a sibling box is edited."""
    _rewrite(profile_copy, "Economy", lambda e: e["Data"].update(Money=raw))
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.profile.dirty() == set()
    assert "Money" in w.economy.note.text()
    w.economy.meat.setValue(5)
    d = w.profile.data("Economy")
    assert d["Money"] == raw and d["Meat"] == 5
    w.economy.money.setValue(10)  # the user sets it: now it is written
    assert w.profile.data("Economy")["Money"] == 10


def test_add_item_on_malformed_inventory_is_refused_cleanly(qtbot, store, settings, tmp_path,
                                                            profile_copy, monkeypatch):
    """I1: an item whose position cannot be read makes adding refuse with a message (no
    exception escapes the button)."""
    def mangle(env):
        for pg in env["Data"]["InventoryPages"]:
            pg["items"].append({"contents": {"Objects": []}, "rectMin": "bad"})
    _rewrite(profile_copy, "Inventory", mangle)
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    monkeypatch.setattr(w.storage, "pick_item", lambda: w.storage.addable_items()[0])
    dialogs = Dialogs(monkeypatch, "warning")
    w.storage.add_button.click()
    assert not w.storage.spot_fits(w.storage.spot_at(0, 11))  # every cell shows red
    w.storage.grid.clicked.emit(0, 11)
    w.storage.first_free_button.click()
    assert len(dialogs.calls) == 2 and dialogs.calls[0][1] == "Cannot add item"
    assert "cannot be read" in dialogs.texts()
    assert w.profile.dirty() == set()


def test_about_does_not_promise_game_checks_for_folders():
    """I2: folder saves and restores do not check for the game; About must not say they do."""
    t = mw.ABOUT_TEXT
    assert ("Single-player save tool. It never reads, changes or creates run, score or stats "
            "data. Restoring copies your own backup back unchanged.") in t
    assert "Every save and restore first backs up what it replaces and checks the written files afterwards." in t
    flat = " ".join(t.split())
    assert ("Writing to a headset is refused while the game is running or a run is in progress "
            "(a run state that cannot be read also refuses). Saving edits also needs a save that "
            "has done at least one facility run; one that never did can be viewed but not saved. "
            "Saving edits to a folder on disk skips only the game-running check: it still refuses "
            "a save with a run in progress or one that never did a run. Restoring to a folder "
            "skips the game and run checks.") in flat
    assert "does not check for the game" not in flat
    assert "refuses while the game is running" not in t


def test_readme_matches_about_on_checks():
    readme = " ".join((Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8").split())
    assert ("Single-player save tool. It never reads, changes or creates run, score or stats data. "
            "Restoring copies your own backup back unchanged.") in readme
    about = " ".join(mw.ABOUT_TEXT.split())
    start = about.index("Every save and restore")
    venture = "Venture saves on this PC are the exception: there, saving and restoring are refused while a Venture game is running, and restoring also checks for a run in progress."
    end = about.index(venture) + len(venture)
    assert about[start:end] in readme
    assert "does not check for the game" not in readme


def _backup_rows(w):
    return find_exact(w.sources, "PC backups").childCount()


def test_save_refreshes_backup_list(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    """M1: the backup a save makes shows up in the list straight away."""
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    w.open_folder(profile_copy)
    assert _backup_rows(w) == 0
    w.economy.money.setValue(1)
    Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    assert len(store.list()) == 1
    assert _backup_rows(w) == 1


def test_failed_save_after_backup_says_where_it_is(qtbot, store, settings, tmp_path, profile_copy,
                                                   monkeypatch):
    """M1: a save that fails after backing up says a backup was made, and where."""
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    w.open_folder(profile_copy)
    w.economy.money.setValue(1)

    def fake_save(folder, edited, st):
        b = st.create(folder, source="folder", serial=None, game_version=None, profile=0)
        e = OSError("disk full")
        e.h3vr2save_backup = b
        raise e
    monkeypatch.setattr(mw.service, "save_to_folder", fake_save)
    dialogs = Dialogs(monkeypatch, "critical")
    w.save_action.trigger()
    (b,) = store.list()
    assert dialogs.calls[0][1] == "Not saved"
    assert "disk full" in dialogs.texts() and str(b.path) in dialogs.texts()
    assert "backed up" in dialogs.texts()
    assert _backup_rows(w) == 1
    assert w.windowTitle().endswith("*")  # edits kept for a retry


def test_failed_save_before_backup_mentions_none(qtbot, store, settings, tmp_path, profile_copy,
                                                 monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.economy.money.setValue(1)

    def fake_save(folder, edited, st):
        raise service.GuardError("refused")
    monkeypatch.setattr(mw.service, "save_to_folder", fake_save)
    dialogs = Dialogs(monkeypatch, "critical")
    w.save_action.trigger()
    assert dialogs.texts().startswith("[APP-01] refused")
    assert "What to do next" in dialogs.texts()
    assert "What was there before" not in dialogs.texts()


EMPTY_HINT = ("No save slots on this headset yet — start the game once, or tick Experimental to "
              "restore into a new slot.")


def test_restore_dialog_hint_for_headset_without_slots(qtbot, tmp_path, profile_copy):
    """M2: an empty slot list on a headset says why and what to do."""
    quest = FakeQuest({})
    h = Headset(quest.runner, "FAKE123")
    backup = Backup(tmp_path, None, "headset", "FAKE123", None, 0, {})
    d = RestoreDialog(backup, [RestoreTarget("Quest_3 FAKE123", h, [])])
    qtbot.addWidget(d)
    assert d.slot_numbers() == []
    assert d.hint_label.text() == EMPTY_HINT and not d.hint_label.isHidden()
    d.experimental.setChecked(True)
    assert d.hint_label.isHidden()
    d.experimental.setChecked(False)
    assert not d.hint_label.isHidden()


def test_restore_dialog_no_hint_with_slots(qtbot, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy})
    h = Headset(quest.runner, "FAKE123")
    backup = Backup(tmp_path, None, "headset", "FAKE123", None, 0, {})
    d = RestoreDialog(backup, [RestoreTarget("Quest_3 FAKE123", h, [0])])
    qtbot.addWidget(d)
    assert d.hint_label.isHidden()


@pytest.mark.parametrize("pick_profile", [True, False])
def test_restore_dialog_picked_profile_folder_uses_parent(qtbot, tmp_path, profile_copy,
                                                          monkeypatch, pick_profile):
    """M3: picking a Profile<N> folder itself targets the folder that holds it, so a new slot
    is never created inside a profile (Profile0/Profile0)."""
    save = tmp_path / "SaveData"
    shutil.copytree(profile_copy, save / "Profile0")
    picked = save / "Profile0" if pick_profile else save
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(picked)))
    backup = Backup(tmp_path, None, "headset", "FAKE123", None, 0, {})
    d = RestoreDialog(backup, [])
    qtbot.addWidget(d)
    d._pick_folder()
    t = d.current_target()
    assert Path(t.target) == save
    assert t.slots == [0]
    assert d.chosen() == (save, 0)


def test_failed_restore_after_backup_says_where_it_is(qtbot, store, settings, tmp_path, profile_copy,
                                                      monkeypatch):
    """M1 (restore): a restore that fails after backing up the slot says where that backup is."""
    quest = FakeQuest({0: profile_copy})
    w = _restore_setup(qtbot, store, settings, tmp_path, profile_copy, monkeypatch, quest)
    made = []

    def fake_restore(backup, target, n, st, replace_unreadable_run_state=False):
        b = st.create(profile_copy, source="headset", serial="FAKE123", game_version=None, profile=n)
        made.append(b)
        e = RuntimeError("push failed")
        e.h3vr2save_backup = b
        raise e
    monkeypatch.setattr(mw.service, "restore", fake_restore)
    dialogs = Dialogs(monkeypatch, "critical")
    w._restore(w.source.backup, quest, 0, replace=False)
    assert dialogs.calls[0][1] == "Not restored"
    assert "push failed" in dialogs.texts() and str(made[0].path) in dialogs.texts()


def _open_profile0(qtbot, store, settings, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy})
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    return w


def test_never_run_save_is_viewable_but_not_saveable(qtbot, store, settings, tmp_path, profile_copy):
    base = profile_copy / "footlong.base"
    (base / "FacilityRunInProgress.json.gz").unlink()
    (base / "FacilityRunHistory.json.gz").unlink()
    w = _open_profile0(qtbot, store, settings, tmp_path, profile_copy)
    assert w.profile is not None  # viewing works
    assert w.banner.isVisibleTo(w)
    assert w.banner.text() == "This save hasn't done a facility run yet, so it can be viewed but not saved."
    w.economy.money.setValue(5)
    assert not w.save_action.isEnabled()


def test_no_never_run_banner_when_history_present_and_run_file_absent(qtbot, store, settings, tmp_path, profile_copy):
    (profile_copy / "footlong.base" / "FacilityRunInProgress.json.gz").unlink()
    w = _open_profile0(qtbot, store, settings, tmp_path, profile_copy)
    assert w.banner.text() == ""
    w.economy.money.setValue(5)
    assert w.save_action.isEnabled()


def test_no_never_run_banner_on_normal_save(qtbot, store, settings, tmp_path, profile_copy):
    w = _open_profile0(qtbot, store, settings, tmp_path, profile_copy)
    assert w.banner.text() == ""


# --- Steam Frame UI integration -------------------------------------------------------------

class FakeSteamFrame:
    """In-memory FrameRunner simulating one Steam Frame ported with FramePort."""

    def __init__(self, slots: dict[int, Path], *, running: bool = False, orphans=(),
                 installed: bool = True, version: str = "20261203O", mid: str = "cafe1234"):
        self.slots = dict(slots)
        self.running = running
        self.orphans = list(orphans)
        self.installed = installed
        self.version = version
        self.mid = mid
        self.save_root = "/home/steamos/Applications/quest-frame/com.rustltd.h3vr2/lepton-data/external/Android/data/com.rustltd.h3vr2/files/SaveData"
        self.pushes: list[tuple[int, dict[str, str]]] = []

    def runner(self):
        import io
        import json
        import tarfile

        def run(target, op: str, args: dict | None = None, stdin: bytes = b"", timeout: float = 120):
            args = args or {}
            if op == "probe":
                if not self.installed:
                    return 0, json.dumps({"installed": False, "machine_id": self.mid}).encode(), b""
                return 0, json.dumps({
                    "installed": True, "machine_id": self.mid, "version": self.version,
                    "save_root": self.save_root, "profiles": sorted(self.slots),
                    "orphans": sorted(self.orphans),
                }).encode(), b""
            if op == "running":
                return 0, json.dumps({"running": self.running}).encode(), b""
            if op == "profiles":
                return 0, json.dumps({
                    "profiles": sorted(self.slots), "orphans": sorted(self.orphans),
                    "save_root": self.save_root,
                }).encode(), b""
            n = int(args.get("n", 0))
            if op == "md5s":
                return 0, json.dumps({"md5s": copier.md5s(self.slots[n])}).encode(), b""
            if op == "pull":
                from h3vr2save.devices.frame import _pack_profile_tar
                return 0, _pack_profile_tar(self.slots[n], n), b""
            if op == "push":
                if self.running:
                    return 1, b"", b"H3VR2 is running on the headset. Quit the game completely, then try again."
                from h3vr2save.devices.frame import _extract_pulled_tar
                stage = Path(self.slots[n]).parent / f".pushed_{n}"
                shutil.rmtree(stage, ignore_errors=True)
                stage.mkdir(parents=True)
                extracted = _extract_pulled_tar(stdin, n, stage)
                copier.replace_tree(extracted, self.slots[n])
                shutil.rmtree(stage, ignore_errors=True)
                self.pushes.append((n, copier.md5s(self.slots[n])))
                return 0, b"", b""
            raise AssertionError(op)

        return run


def test_steam_frame_works_without_adb_and_saves_edits(qtbot, store, settings, tmp_path,
                                                       profile_copy, monkeypatch):
    """A Steam Frame user without Android adb gets no adb download prompt, sees their Steam
    Frame in the sidebar, and can edit and save Profile 0 with a pre-write backup."""
    monkeypatch.setattr(mw, "find_adb", lambda setting: None)
    settings.frame_address = "10.86.200.233"
    sf = FakeSteamFrame({0: profile_copy})
    w = mw.MainWindow(store=store, settings=settings, catalog_loader=small_catalog,
                      runner=None, frame_runner=sf.runner(), workdir=tmp_path / "work")
    qtbot.addWidget(w, before_close_func=_forget_edits)
    w.refresh()  # no unexpected QMessageBox.question about platform-tools!

    head = find_item(w.sources, "Steam Frame")
    assert head.text(0) == "Headset (Steam Frame frame-cafe1234)"
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    assert w.economy.money.value() == 7341

    w.economy.money.setValue(55555)
    Dialogs(monkeypatch, "information")
    w.save_action.trigger()

    assert len(sf.pushes) == 1
    assert len(store.list()) == 1
    assert store.list()[0].serial == "frame-cafe1234"
    assert fields.get_economy(Profile.load(profile_copy)).money == 55555
    assert not w.windowTitle().endswith("*")


def test_steam_frame_orphan_shows_lepton_path_and_blocks_save(qtbot, store, settings, tmp_path,
                                                              profile_copy):
    settings.frame_address = "192.168.1.42"
    sf = FakeSteamFrame({0: profile_copy}, orphans=[0])
    w = mw.MainWindow(store=store, settings=settings, catalog_loader=small_catalog,
                      runner=None, frame_runner=sf.runner(), workdir=tmp_path / "work")
    qtbot.addWidget(w, before_close_func=_forget_edits)
    w.refresh()
    row = find_item(w.sources, "leftover safety copy")
    assert f"{sf.save_root}/.Profile0.h3vr2save_old" in row.text(0)
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    w.economy.money.setValue(999)
    assert not w.save_action.isEnabled()


def test_settings_dialog_validates_steam_frame_fields(qtbot, tmp_path, monkeypatch):
    from h3vr2save.ui.settings import SettingsDialog

    s = AppSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    d = SettingsDialog(s)
    qtbot.addWidget(d)
    dialogs = Dialogs(monkeypatch, "warning")

    d.frame_address.setText("-badhost")
    d._accept()
    assert dialogs.calls[-1][1] == "Invalid Steam Frame address"
    assert s.frame_address == ""

    pub = tmp_path / "id_ed25519.pub"
    priv = tmp_path / "id_ed25519"
    pub.write_text("pub", encoding="utf-8")
    priv.write_text("priv", encoding="utf-8")
    d.frame_address.setText("steamos@10.86.200.233:22")
    d.frame_key.setText(str(pub))
    d._accept()
    assert dialogs.calls[-1][1] == "SSH key not usable"
    assert "without .pub" in dialogs.calls[-1][2]

    d.frame_key.setText(str(priv))
    d._accept()
    assert s.frame_address == "steamos@10.86.200.233:22"
    assert s.frame_key_path == str(priv)


def test_frame_discovery_failure_keeps_quest_listing(qtbot, store, settings, tmp_path, profile_copy,
                                                     monkeypatch):
    """Looking for a Steam Frame runs on every refresh: if it fails, the Quest is still listed and
    the failure is shown as a note, not in place of the headsets."""
    quest = FakeQuest({0: profile_copy})

    def broken(_setting):
        raise ValueError("bad saved Frame address")
    monkeypatch.setattr(mw, "discover_frame_targets", broken)
    sf = FakeSteamFrame({})
    w = mw.MainWindow(store=store, settings=settings, catalog_loader=small_catalog,
                      runner=quest.runner, frame_runner=sf.runner(), workdir=tmp_path / "work")
    qtbot.addWidget(w, before_close_func=_forget_edits)
    w.refresh()
    find_item(w.sources, "Cannot look for a Steam Frame: bad saved Frame address")
    w.sources.setCurrentItem(find_exact(w.sources, "Profile 0"))
    assert w.economy.money.value() == 7341
