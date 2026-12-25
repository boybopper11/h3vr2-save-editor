"""The main window: sources on the left, editor tabs on the right, actions in the toolbar.

All adb, file and service work runs through workers.run, so the window never blocks. A save
writes from a deep copy taken on the UI thread, with the editors locked until it finishes; after
a successful save the profile is reloaded from its source. Messages from GuardError and AdbError
are shown to the user exactly as raised.
"""
from __future__ import annotations

import copy
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Callable

from .troubleshooting import explain
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QSplitter, QTabWidget, QToolBar,
                               QVBoxLayout, QWidget)

from .. import recovery, service, wiki
from ..backups.store import BackupStore
from ..catalog import Catalog, pick_catalog
from ..devices.adb import find_adb, subprocess_runner
from ..devices.frame import (SteamFrame, discover_frame_targets, find_ssh, reachable_targets,
                             subprocess_ssh_runner)
from ..devices.headset import Headset, ProfileLockedError
from ..model import fields
from ..model.guards import run_state
from ..model import scans, stores, wearables
from ..model.inventory import inventory_pages, list_inventory
from ..model.locate import NotASaveError, profile_folders
from ..model.profile import Profile
from . import workers
from .cosmetics_tab import CosmeticsTab
from .editor_tabs import EconomyTab, FlagsTab, ProgressTab
from .gear_tab import GearTab
from .inventory_tab import InventoryTab
from .manual_dialog import ManualModeDialog
from .restore_dialog import RestoreDialog, RestoreTarget
from .settings import (AppSettings, SettingsDialog, offer_adb_download, ssh_known_hosts,
                       wiki_cache_dir)
from . import fx, sound, theme
from .files_tab import FilesTab
from .wiki_tab import WikiTab, _fetch as fetch_picture
from .sources import (BackupSource, FolderSource, HeadsetInfo, HeadsetSource, SourcesPanel,
                      listing_frames, listing_headsets, listing_venture, orphan_text)
from .scans_tab import ScansTab
from .spawner_tab import NO_UNLOCK_LIST, SpawnerTab
from .stores_tab import StoresTab

APP_NAME = "H3VR2 Save Editor [Christmas preview - UNTESTED IN GAME]"
MANUAL_BUTTON = "Manual mode: edit a save on this computer…"
ABOUT_TEXT = (
    "H3VR2 Save Editor\n\n"
    "Single-player save tool. It never reads, changes or creates run, score or stats data. "
    "Restoring copies your own backup back unchanged.\n\n"
    "You can edit money and resources, XP and level, VendO spawner unlocks, base upgrades, "
    "level unlocks, hub merchants, loadouts and story NPCs, items added to storage, worn gear, "
    "cosmetics (gloves and outfit), store stock (prices and items) and scans. It writes only "
    "these save files: Economy, Experience, VendOS, Flags, Inventory, Cosmetics, ScanData, "
    "Stores and PlayerHubState.\n\n"
    "Every save and restore first backs up what it replaces and checks the written files "
    "afterwards. Writing to a headset is refused while the game is running or a run is in "
    "progress (a run state that cannot be read also refuses). Saving edits also needs a save "
    "that has done at least one facility run; one that never did can be viewed but not saved. "
    "Saving edits to a folder on disk skips only the game-running check: it still refuses a "
    "save with a run in progress or one that never did a run. Restoring to a folder skips the "
    "game and run checks. Venture saves on this PC are the exception: there, saving and "
    "restoring are refused while a Venture game is running, and restoring also checks for a run "
    "in progress.\n\n"
    "Not affiliated with RUST LTD."
)


def catalog_dir() -> Path:
    """catalog/ next to the package in a checkout, or inside a PyInstaller bundle."""
    bundle = getattr(sys, "_MEIPASS", None)
    return Path(bundle) / "catalog" if bundle else Path(__file__).resolve().parents[3] / "catalog"


def default_catalog_loader(game_version: str | None) -> Catalog:
    return Catalog.load(pick_catalog(catalog_dir(), game_version))


# The file each tab shows, and the tab's attribute on MainWindow.
_TAB_FILES = (("Economy", "economy"), ("Experience", "progress"), ("VendOS", "spawner"),
              ("Flags", "flags"), ("Inventory", "storage"), ("PlayerHubState", "gear"),
              ("Cosmetics", "cosmetics"), ("Stores", "stock"), ("ScanData", "scans"))
NOT_IN_SAVE = " (not in this save)"


class UnreadableSaveError(Exception):
    """A file of the save is there but cannot be read; the message is meant for the user."""


def _read_vendos(p: Profile) -> None:
    ids = p.data("VendOS")["UploadedItems"]
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ValueError("the unlock list is not a list of item ids")


def _read_flags(p: Profile) -> None:
    flags = p.data("Flags")["Flags"]
    if not isinstance(flags, dict) or not all(isinstance(k, str) for k in flags):
        raise ValueError("the flags are not a list of named values")


def _read_inventory(p: Profile, cat: Catalog) -> None:
    inventory_pages(p)
    list_inventory(p, cat)


def _object(p: Profile, name: str) -> dict:
    data = p.data(name)
    if not isinstance(data, dict):
        raise ValueError("the data is not an object")
    return data


def _read_cosmetics(p: Profile) -> None:
    entries = _object(p, "Cosmetics").get("EquippedCosmetics")
    if entries is not None and not isinstance(entries, list):
        raise ValueError("the equipped cosmetics are not a list")
    for slot in wearables.COSMETIC_SLOTS:
        wearables.get_cosmetic(p, slot)


def _read_hub(p: Profile) -> None:
    state = _object(p, "PlayerHubState").get("PlayerState")
    if state is not None and not isinstance(state, dict):
        raise ValueError("the player state is not an object")
    if isinstance(state, dict) and "Wearables" in state and not isinstance(state["Wearables"], list):
        raise ValueError("the worn gear is not a list")
    for slot in wearables.GEAR_SLOTS:
        wearables.get_gear(p, slot)
        wearables.gear_has_contents(p, slot)


def _read_stores(p: Profile) -> None:
    states = _object(p, "Stores").get("storeStates")
    if states is not None and not isinstance(states, dict):
        raise ValueError("the stores are not a list of named stores")
    for state in (states or {}).values():
        if not isinstance(state, dict) or not isinstance(state.get("boxes", []), list):
            raise ValueError("a store's boxes are not a list")
    stores.list_boxes(p)


def _read_scans(p: Profile) -> None:
    ids = _object(p, "ScanData").get("ScannedScannables")
    if ids is not None and not isinstance(ids, list):
        raise ValueError("the scanned entries are not a list")


def check_profile(p: Profile, cat: Catalog) -> frozenset[str]:
    """Read everything the tabs will show, off the UI thread, so a save is only switched to once
    all of it can be shown. Returns the names of the tab files the save does not have (those
    tabs show "not in this save"; the Spawner tab says how to get one). Raises
    UnreadableSaveError for a file that is there but cannot be read."""
    readers = {
        "Economy": fields.get_economy,
        "Experience": fields.get_level,  # reads the XP too
        "VendOS": _read_vendos,
        "Flags": _read_flags,
        "Inventory": lambda q: _read_inventory(q, cat),
        "PlayerHubState": _read_hub,
        "Cosmetics": _read_cosmetics,
        "Stores": _read_stores,
        "ScanData": _read_scans,
    }
    names = set(p.names())
    for name, _ in _TAB_FILES:
        if name not in names:
            continue
        try:
            readers[name](p)
        except Exception as e:  # noqa: BLE001 - any failure means the save cannot be shown
            detail = f"missing {e}" if isinstance(e, KeyError) else str(e) or type(e).__name__
            raise UnreadableSaveError(f"{name}.json.gz in this save cannot be read ({detail}). "
                                      f"Nothing was changed.") from e
    return frozenset(n for n, _ in _TAB_FILES if n not in names)


def _backup_note(backup, what: str) -> str:
    """The line telling the user a failed write had already made its backup, and where."""
    if backup is None:
        return ""
    return f"\n\nA backup was made before this failed. {what} is backed up in:\n{backup.path}"


def _pull_profile(src: HeadsetSource, workdir: Path) -> Profile:
    workdir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="load-", dir=workdir))
    try:
        return Profile.load(src.info.headset.pull_profile(src.n, tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)  # Profile keeps the bytes in memory


class MainWindow(QMainWindow):
    def __init__(self, *, store: BackupStore | None = None, settings: AppSettings | None = None,
                 catalog_loader: Callable[[str | None], Catalog] | None = None,
                 runner=None, frame_runner=None, workdir: Path | None = None):
        super().__init__()
        self.settings = settings if settings is not None else AppSettings()
        self._store_fixed = store is not None
        self.store = store if store is not None else BackupStore(self.settings.effective_backup_root())
        self.catalog_loader = catalog_loader or default_catalog_loader
        self._fixed_runner = runner  # tests inject a fake; then adb is never searched for
        self._fixed_frame_runner = frame_runner
        self._own_workdir = workdir is None
        self.workdir = Path(workdir) if workdir is not None else Path(tempfile.mkdtemp(prefix="h3vr2save-"))
        self._catalogs: dict[str | None, Catalog] = {}
        self.profile: Profile | None = None
        self.source = None
        self.catalog: Catalog | None = None
        self._version: str | None = None
        self._missing: frozenset[str] = frozenset()
        self._busy = 0
        self._token = 0
        self._writing = False  # a save or restore is running: no switching, no closing
        self._adb_offered = False

        self.resize(1200, 720)
        self._price_cache = None
        self._picture_cache = None  # wiki pictures for the Storage grid (made when first needed)
        self.setAcceptDrops(True)  # drop a save file or folder anywhere on the window
        fx.set_enabled(self.settings.animations)
        sound.install(QApplication.instance())
        self.apply_sound_settings()
        self._build_ui()
        self._update_state()

    # --- layout --------------------------------------------------------------------------

    def _build_ui(self) -> None:
        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.toolbar = tb
        # the Facility header: logo, title and the little gun (hidden in other themes)
        self.logo, self.toolbar_gun = fx.Logo(), fx.ToolbarGun()
        brand = QLabel("H3VR2 SAVE EDITOR<br><span style='font-family: \"JetBrains Mono\"; "
                       "font-size: 7pt; font-weight: 400; color: #f2b705;'>"
                       "FOOTLONG.BASE // PROFILE TOOL</span>")
        brand.setObjectName("brand")
        self._facility_actions = [tb.addWidget(self.logo), tb.addWidget(brand),
                                  tb.addWidget(self.toolbar_gun), tb.addSeparator()]

        def action(text: str, slot, tip: str) -> QAction:
            a = QAction(text, self)
            a.setToolTip(tip)
            a.triggered.connect(slot)
            tb.addAction(a)
            return a
        self.refresh_action = action("Refresh", lambda: self.refresh(offer_adb=True),
                                     "Look for headsets and backups again")
        self.open_action = action("Open folder…", self._open_folder_dialog,
                                  "Open a Profile<N> folder on disk (or a folder that holds them)")
        self.save_action = action("Save to source", self.save,
                                  "Back up the source, then write your edits to it")
        self.restore_action = action("Restore…", self.restore_selected_backup,
                                     "Put the selected backup back onto a headset or folder")
        tb.addSeparator()
        self.settings_action = action("Settings", self._settings_dialog,
                                      "adb path, Steam Frame address and backup folder")
        self.about_action = action("About", self._about, "About this tool")
        tb.widgetForAction(self.save_action).setObjectName("primary")  # mustard in Facility

        self.sources = SourcesPanel()
        self.sources.currentItemChanged.connect(self._on_source_changed)

        self.economy, self.progress = EconomyTab(), ProgressTab()
        self.spawner, self.flags, self.storage = SpawnerTab(), FlagsTab(), InventoryTab()
        self.gear, self.cosmetics = GearTab(), CosmeticsTab()
        self.stock, self.scans = StoresTab(), ScansTab()  # not self.store: that is the BackupStore
        self.tabs = QTabWidget()
        self._titles: dict[QWidget, str] = {}
        for widget, title in ((self.economy, "Economy"), (self.progress, "Progress"),
                              (self.spawner, "Spawner"), (self.flags, "Base && Levels"),
                              (self.storage, "Storage"), (self.gear, "Worn gear"),
                              (self.cosmetics, "Cosmetics"), (self.stock, "Store stock"),
                              (self.scans, "Scans")):
            self.tabs.addTab(widget, title)  # "&&" shows a literal "&"
            self._titles[widget] = title
            widget.edited.connect(self._on_edited)
        self.storage.placed.connect(self._placed)
        self.storage.paid.connect(self._paid)
        self.storage.wiki_on = lambda: self.settings.wiki_pictures
        self.storage.price_lookup = self._wiki_prices
        self.storage.picture_source = self._wiki_picture
        # Not a save tab: it only reads the catalog, and hands "Add to storage…" to Storage.
        self.wiki = WikiTab(self.settings)
        self.wiki.can_store = self.storage.can_start_placing
        self.wiki.add_to_storage.connect(self._add_from_wiki)
        self.wiki.wiki_turned_on.connect(self.storage.pictures_changed)
        self.tabs.addTab(self.wiki, "Wiki")
        # every value of every file, for what the other tabs do not cover (as Venture)
        self.files = FilesTab()
        self.tabs.addTab(self.files, "All files")
        self._titles[self.files] = "All files"
        self.files.edited.connect(self._on_edited)
        self.files.raw_edited.connect(self._raw_edited)
        self.tabs.currentChanged.connect(self._tab_changed)

        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("padding: 4px;")
        right = QWidget()
        lay = QVBoxLayout(right)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.banner)
        # Facility start screen: the gun scene while nothing is open
        self.welcome = QWidget()
        welcome_lay = QVBoxLayout(self.welcome)
        welcome_lay.setContentsMargins(0, 10, 0, 6)
        self.scene = fx.GunScene()
        welcome_lay.addWidget(self.scene, 0, Qt.AlignmentFlag.AlignHCenter)
        hint = QLabel("Pick a headset, backup or folder on the left to start, or drop a save "
                      "folder here.")
        hint.setObjectName("welcome")
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        welcome_lay.addWidget(hint)
        self.welcome.setVisible(False)
        lay.addWidget(self.welcome)
        lay.addWidget(self.tabs)
        # Offered while no headset with H3VR2 is available (no adb, no headset, or the game is
        # not installed): edit a save copied to this computer instead.
        self.manual_box = QFrame()
        self.manual_box.setStyleSheet(f"QFrame {{ {theme.INFO_STYLE} border-radius: 4px; }}")
        box = QVBoxLayout(self.manual_box)
        self.manual_note = QLabel("")
        self.manual_note.setWordWrap(True)
        self.manual_button = QPushButton(MANUAL_BUTTON)
        self.manual_button.setToolTip("Open a save file or Profile folder on this computer")
        self.manual_button.clicked.connect(self.manual_mode)
        box.addWidget(self.manual_note)
        box.addWidget(self.manual_button)
        self.manual_box.setVisible(False)
        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.addWidget(self.manual_box)
        left_lay.addWidget(self.sources, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([330, 770])
        central = QWidget()
        central_lay = QVBoxLayout(central)
        central_lay.setContentsMargins(0, 0, 0, 0)
        central_lay.setSpacing(0)
        self.hazard = theme.HazardStripe()
        central_lay.addWidget(self.hazard)
        central_lay.addWidget(split, 1)
        self.setCentralWidget(central)
        self.statusBar()  # create it now: made lazily later, it can miss the window's layout
        self.theme_changed()

    def theme_changed(self) -> None:
        """Show the Facility-only decorations when that theme is on."""
        self.hazard.setVisible(theme.current() == "facility")
        self.storage.restyle()
        facility = theme.current() == "facility"
        for a in self._facility_actions:
            a.setVisible(facility)
        self._update_welcome()
        fx.sync_all()

    def _update_welcome(self) -> None:
        self.welcome.setVisible(theme.current() == "facility" and self.profile is None)

    def _wiki_prices(self, item):
        """An item's prices from the wiki (cached), on a worker thread."""
        if self._price_cache is None:
            self._price_cache = wiki.PriceCache(wiki_cache_dir())
        return wiki.prices_for(item, self._price_cache)

    def _wiki_picture(self, item):
        """An item's wiki picture bytes or None (cached on disk), on a worker thread."""
        if self._picture_cache is None:
            self._picture_cache = wiki.PictureCache(wiki_cache_dir())
        return fetch_picture(self._picture_cache, item)

    def _paid(self) -> None:
        """Storage took resources: show the new amounts on the Economy tab."""
        if self.profile is not None and "Economy" in self.profile.names():
            self.economy.load(self.profile)

    def apply_sound_settings(self) -> None:
        sound.configure(self.settings.sound_effects, self.settings.music, self.settings.volume)

    def _placed(self) -> None:
        """Items went into storage: a thud, then the jingle (as Venture), and the hot dogs."""
        sound.play("place")
        sound.play_later("success", 140)
        self.burst()

    def burst(self) -> None:
        """Hot dogs out of the Save button (Facility theme, animations on)."""
        button = self.toolbar.widgetForAction(self.save_action)
        fx.burst(self, QPointF(button.mapTo(self, button.rect().center())))

    def _tab_widgets(self):
        return (self.economy, self.progress, self.spawner, self.flags, self.storage, self.gear,
                self.cosmetics, self.stock, self.scans, self.files)

    # --- state ---------------------------------------------------------------------------

    def _dirty(self) -> bool:
        return self.profile is not None and bool(self.profile.dirty())

    def _update_state(self) -> None:
        self._update_welcome()
        label = self.source.label if self.source is not None else "no save open"
        self.setWindowTitle(f"{APP_NAME} — {label}" + (" *" if self._dirty() else ""))
        busy = self._busy > 0
        blocked = self.source.save_blocked if self.source is not None else None
        never_run = self.profile is not None and run_state(self.profile) == "never_run"
        self.save_action.setEnabled(not busy and self._dirty() and blocked is None and not never_run)
        self.save_action.setToolTip(blocked or "Back up the source, then write your edits to it")
        self.restore_action.setEnabled(not busy and isinstance(self.source, BackupSource))
        self.refresh_action.setEnabled(not busy)
        self.open_action.setEnabled(not busy)
        self.manual_button.setEnabled(not busy)
        self.settings_action.setEnabled(not busy)
        if blocked and self.profile is not None:
            self.banner.setText(blocked)
            self.banner.setStyleSheet("padding: 4px; background: #fff1d6; color: #6b3d00;")
        elif self.profile is not None and run_state(self.profile) == "never_run":
            self.banner.setText("This save hasn't done a facility run yet, so it can be viewed "
                                "but not saved.")
            self.banner.setStyleSheet("padding: 4px; background: #fff1d6; color: #6b3d00;")
        else:
            self.banner.setText("")
            self.banner.setStyleSheet("padding: 4px;")
        self.banner.setVisible(bool(self.banner.text()))
        read_only = busy or self.profile is None or isinstance(self.source, BackupSource)
        for w in self._tab_widgets():
            w.set_read_only(read_only)
        self.wiki.update_actions()

    def _add_from_wiki(self, item_id: str) -> None:
        item = self.catalog.by_id(item_id) if self.catalog is not None else None
        if item is not None and self.storage.can_start_placing(item):
            self.tabs.setCurrentWidget(self.storage)
            self.storage.start_placing(item)

    def _begin(self) -> None:
        self._busy += 1
        self._update_state()

    def _end(self) -> None:
        self._busy = max(0, self._busy - 1)
        self._update_state()

    def _on_edited(self) -> None:
        self.economy.update_warning()  # flag edits change storage capacity
        self._update_state()

    def _error(self, title: str, e: BaseException | str) -> None:
        QMessageBox.critical(self, title, explain(title, e))

    def _confirm_discard(self) -> bool:
        if not self._dirty():
            return True
        answer = QMessageBox.question(
            self, "Unsaved changes",
            f"You have unsaved changes to {self.source.label}. Discard them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    # --- sources -------------------------------------------------------------------------

    def _discover_transports(self):
        if self._fixed_runner is not None and self._fixed_frame_runner is None:
            return self._fixed_runner, None, [], False, False
        adb_runner = self._fixed_runner
        if adb_runner is None:
            adb = find_adb(self.settings.adb_path or None)
            adb_runner = subprocess_runner(adb) if adb is not None else None
        explicit = bool((self.settings.frame_address or "").strip())
        # Looking for a Steam Frame must never cost the Quest listing: any failure here leaves
        # no Frame targets and a note that refresh shows above the headsets.
        self._frame_problem = None
        try:
            targets = discover_frame_targets(self.settings.frame_address or None)
            if self._fixed_frame_runner is not None:
                return adb_runner, self._fixed_frame_runner, targets, explicit, False
            if not targets:
                return adb_runner, None, [], explicit, False
            ssh = find_ssh()
            if ssh is None:
                return adb_runner, None, targets, explicit, True
            fr = subprocess_ssh_runner(ssh, key_setting=self.settings.frame_key_path or None,
                                       known_hosts=ssh_known_hosts())
            return adb_runner, fr, targets, explicit, False
        except Exception as e:  # noqa: BLE001 - reported, and the Quest listing goes on
            self._frame_problem = f"Cannot look for a Steam Frame: {e}"
            return adb_runner, None, [], explicit, False

    def refresh(self, offer_adb: bool = False) -> None:
        """List backups and headsets (Quest over adb, Steam Frame over ssh) again. When no Steam
        Frame is configured or reachable and adb is missing, the adb download is offered the first
        time and whenever the user asks (offer_adb, the Refresh button)."""
        self._begin()
        workers.run(self.store.list, lambda bs: (self.sources.set_backups(bs), self._end()),
                    lambda e: (self.sources.set_backups([], f"Cannot list backups: {e}"), self._end()))
        self._begin()
        workers.run(listing_venture, lambda r: (self._venture_listed(*r), self._end()),
                    lambda e: (self._venture_listed([], f"Cannot look for Venture saves: {e}"),
                               self._end()))

        def found(transports):
            self._end()
            adb_runner, frame_runner, targets, explicit, ssh_missing = transports
            if adb_runner is not None or targets:
                self._list_headsets(adb_runner, frame_runner, targets, explicit, ssh_missing,
                                    offer_adb=offer_adb)
                return
            self.sources.set_headsets([], "adb not found — choose it in Settings, or download it.")
            self._offer_manual(explain("", "adb was not found, so no headset can be reached."))
            if offer_adb or not self._adb_offered:
                self._adb_offered = True
                offer_adb_download(self, self.settings, lambda exe: self.refresh() if exe else None)

        def failed(e):
            self._end()
            self.sources.set_headsets([], f"Cannot look for headsets: {e}")
            self._offer_manual("No headset can be reached.")
        self._begin()
        workers.run(self._discover_transports, found, failed)

    def _list_headsets(self, adb_runner, frame_runner, targets, explicit: bool,
                       ssh_missing: bool, *, offer_adb: bool = False) -> None:
        self._begin()
        check_reach = (lambda ts: list(ts)) if self._fixed_frame_runner is not None else reachable_targets

        issues: list[str] = []

        def gather() -> list[HeadsetInfo]:
            infos: list[HeadsetInfo] = []
            if adb_runner is not None:
                infos.extend(listing_headsets(adb_runner, issues))
            if ssh_missing and explicit:
                for t in targets:
                    infos.append(HeadsetInfo(
                        SteamFrame(lambda *_a, **_k: (127, b"", b"ssh not found"), t),
                        "Steam Frame",
                        error="OpenSSH (ssh) was not found on this computer."))
            elif frame_runner is not None and targets:
                infos.extend(listing_frames(frame_runner, targets, explicit=explicit,
                                            check_reachable=check_reach))
            return infos

        def done(infos: list[HeadsetInfo]):
            if not infos and adb_runner is None:
                self.sources.set_headsets(
                    [], "adb not found — choose it in Settings, or download it.")
                self._offer_manual(explain("", "adb was not found, so no headset can be reached."))
                self._end()
                if offer_adb or not self._adb_offered:
                    self._adb_offered = True
                    offer_adb_download(self, self.settings,
                                       lambda exe: self.refresh() if exe else None)
                return
            problem = getattr(self, "_frame_problem", None)
            self.sources.set_headsets(
                infos, problem if problem or infos else
                "No headset found. Connect a Quest (with USB debugging on) or a Steam Frame "
                "paired with FramePort (or set its address in Settings).")
            self._rebind_source(infos)
            self._offer_manual_for(infos)
            if issues:
                details = "\n".join(explain("", msg) for msg in dict.fromkeys(issues))
                self.sources.set_headsets(infos, "\n".join(filter(None, (problem, details))))
                if not infos:
                    self._offer_manual(details)
            elif not infos and not problem:
                self._offer_manual(explain("", "No headset was detected."))
            self._end()

        def failed(e):
            self.sources.set_headsets([], f"Cannot list headsets: {e}")
            self._offer_manual("No headset can be reached.")
            self._end()
        workers.run(gather, done, failed)

    def _rebind_source(self, infos) -> None:
        """Point the open headset profile at the fresh listing, so a leftover safety copy found
        (or resolved) by a refresh blocks (or unblocks) saving right away. The loaded profile
        and its edits are kept."""
        if not isinstance(self.source, HeadsetSource):
            return
        for info in infos:
            if info.headset.serial == self.source.info.headset.serial:
                self.source = HeadsetSource(info, self.source.n)
                return

    def _offer_manual(self, reason: str | None) -> None:
        """Show the manual mode offer with `reason`, or hide it (None). While Venture saves are
        listed it stays hidden: there is already a save on this computer to edit (manual mode
        is still reachable through Open folder)."""
        self._manual_reason = reason
        if reason is not None and any(i.profiles for i in self.sources.venture()):
            reason = None
        self.manual_note.setText(f"{reason} You can still edit a save copied to this computer."
                                 if reason else "")
        self.manual_box.setVisible(reason is not None)

    def _venture_listed(self, infos, note) -> None:
        self.sources.set_venture(infos, note)
        self._offer_manual(getattr(self, "_manual_reason", None))  # Venture may hide or show it

    def _offer_manual_for(self, infos) -> None:
        """Offer manual mode unless some headset has H3VR2 installed and readable, and always
        when a headset has save folders adb may not open."""
        if any(i.installed and not i.error and i.locked for i in infos):
            self._offer_manual("The save folders on the connected headset can't be read over adb "
                               "(permission denied).")
        elif any(i.installed and not i.error for i in infos):
            self._offer_manual(None)
        elif not infos:
            self._offer_manual("No headset was detected.")
        elif any(not i.installed and not i.error for i in infos):
            self._offer_manual(explain("", "H3VR2 is not installed on the connected headset."))
        else:
            self._offer_manual("The connected headset could not be read.")

    def manual_mode(self) -> None:
        """Ask for a save file, folder or path on this computer and open it."""
        dialog = ManualModeDialog(self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.folders:
                self.open_folders(dialog.folders)
        finally:
            dialog.deleteLater()  # one dialog per use; never left for interpreter exit

    def open_folders(self, folders: list[Path]) -> None:
        """Add these Profile folders to the list and select the first."""
        if not folders:
            return
        for f in folders:
            self.sources.add_folder(Path(f))
        # look the row up only now: each new folder rebuilds the list, deleting earlier rows
        row = self.sources.find_key(FolderSource(Path(folders[0])).key)
        if row is not None:
            self.sources.setCurrentItem(row)

    def _open_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Open a Profile folder (or the folder that holds them)")
        if path:
            self.open_folder(Path(path))

    def open_folder(self, path: Path) -> None:
        """Add the Profile folders `path` points at (see locate.profile_folders: a Profile
        folder, a folder holding them, or a save file) and select the first."""
        path = Path(path)

        def done(folders: list[Path]):
            self._end()
            self.open_folders(folders)

        def failed(e):
            self._end()
            self._error("Not a save folder" if isinstance(e, NotASaveError) else "Cannot open folder", e)
        self._begin()
        workers.run(lambda: profile_folders(path), done, failed)

    def open_paths(self, paths: list[Path]) -> None:
        """Open everything that was dropped: each may be a save file or any folder open_folder
        takes. Profiles found are all listed (the first is selected); the rest are reported
        together."""
        paths = [Path(p) for p in paths]

        def find() -> tuple[list[Path], list[str]]:
            folders: list[Path] = []
            problems: list[str] = []
            for p in paths:
                try:
                    folders += [f for f in profile_folders(p) if f not in folders]
                except NotASaveError as e:
                    problems.append(str(e))
            return folders, problems

        def done(result):
            self._end()
            folders, problems = result
            if folders:
                self.open_folders(folders)
            if problems:
                self._error("Not a save folder", "\n\n".join(problems))

        def failed(e):
            self._end()
            self._error("Cannot open folder", e)
        self._begin()
        workers.run(find, done, failed)

    @staticmethod
    def _dropped_paths(event) -> list[Path]:
        """Local files and folders being dragged (none if anything else is in the drag)."""
        mime = event.mimeData()
        if not mime.hasUrls():
            return []
        urls = mime.urls()
        if not urls or not all(u.isLocalFile() for u in urls):
            return []
        return [Path(u.toLocalFile()) for u in urls]

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt name)
        # same rule as the Open folder button: not while something is loading or saving
        if self.open_action.isEnabled() and self._dropped_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (Qt name)
        self.dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt name)
        paths = self._dropped_paths(event)
        if not paths or not self.open_action.isEnabled():
            event.ignore()
            return
        event.acceptProposedAction()
        self.open_paths(paths)

    def _on_source_changed(self, current, previous) -> None:
        src = current.data(0, Qt.ItemDataRole.UserRole) if current is not None else None
        if src is None:
            return
        if self.source is not None and src.key == self.source.key:
            self._token += 1  # back on the shown save: drop any load still pending for another
            return
        if self._writing:  # the editors are locked until the write finishes
            self._revert(previous)
            return
        if not self._confirm_discard():
            self._revert(previous)
            return
        self.load_source(src)

    def _revert(self, previous) -> None:
        self.sources.blockSignals(True)
        self.sources.setCurrentItem(previous)
        self.sources.blockSignals(False)

    def load_source(self, src) -> None:
        self._token += 1
        token = self._token
        if isinstance(src, HeadsetSource):
            version, fn = src.info.game_version, lambda: _pull_profile(src, self.workdir)
        elif isinstance(src, BackupSource):
            version, fn = src.backup.game_version, lambda: Profile.load(src.backup.profile_dir)
        else:
            version, fn = None, lambda: Profile.load(src.path)
        cached = self._catalogs.get(version)

        def work():
            p = fn()
            cat = cached if cached is not None else self.catalog_loader(version)
            return p, cat, check_profile(p, cat)  # every read the tabs make, done here

        def done(result):
            self._end()
            if token != self._token:
                return  # a newer selection won
            p, cat, missing = result
            self._catalogs[version] = cat
            self._show(src, p, cat, version, missing)

        def failed(e):
            self._end()
            if token == self._token:
                self._select_shown()  # nothing switched: the open save stays selected
                self._error("Cannot open save", e)
        self._begin()
        workers.run(work, done, failed)

    def _show(self, src, p: Profile, cat: Catalog, version: str | None,
              missing: frozenset[str] = frozenset()) -> None:
        """Show a save in every tab. If any tab still fails, the save that was open before is
        shown again (or nothing, if there was none), so the tabs never mix two saves."""
        before = (self.source, self.profile, self.catalog, self._version, self._missing)
        try:
            self._apply(src, p, cat, version, missing)
        except Exception as e:  # noqa: BLE001
            try:
                if before[1] is None:
                    raise RuntimeError("no previous save")
                self._apply(*before)
            except Exception:  # noqa: BLE001
                self._clear()
            self._select_shown()
            self._error("Cannot open save", e)

    def _apply(self, src, p: Profile, cat: Catalog, version: str | None,
               missing: frozenset[str]) -> None:
        self.source, self.profile, self.catalog = src, p, cat
        self._version, self._missing = version, frozenset(missing)
        self.wiki.set_catalog(cat)
        for name, attr in _TAB_FILES:
            tab = getattr(self, attr)
            i = self.tabs.indexOf(tab)
            absent = name in missing
            if absent and attr == "spawner":
                # the game makes VendOS at the first VendO upload; the editor never creates it
                tab.show_no_unlock_list()
                self.tabs.setTabText(i, self._titles[tab])
                self.tabs.setTabToolTip(i, NO_UNLOCK_LIST)
                self.tabs.setTabEnabled(i, True)
                continue
            if absent:
                tab.unload()
            else:
                self._load_tab(attr)
            self.tabs.setTabText(i, self._titles[tab] + (NOT_IN_SAVE if absent else ""))
            self.tabs.setTabToolTip(i, f"This save has no {name}.json.gz." if absent else "")
            self.tabs.setTabEnabled(i, not absent)
        self.files.load(p)
        game = version or "unknown"
        note = "" if version is None or version == cat.game_version else " (closest available)"
        self.statusBar().showMessage(f"Game version {game}; item catalog {cat.game_version}{note}")
        self._update_state()

    def _load_tab(self, attr: str) -> None:
        """Show the open save in one of the file tabs (attr as in _TAB_FILES)."""
        p, cat, tab = self.profile, self.catalog, getattr(self, attr)
        if attr in ("economy", "progress"):
            tab.load(p)
        else:
            tab.load(p, cat)

    def _raw_edited(self, name: str) -> None:
        """All files changed a file: the tab that shows it reloads. If it cannot show the new
        value, the change is undone (the other tabs must keep working)."""
        attr = dict(_TAB_FILES).get(name)
        if attr is None or self.profile is None:
            return
        try:
            self._load_tab(attr)
        except Exception as e:  # noqa: BLE001
            fname, before = self.files.undo
            self.profile.set_data(fname, before)
            try:
                self._load_tab(attr)
            except Exception:  # noqa: BLE001
                pass
            self.files.refresh()
            self._update_state()
            self._error("Change undone", f"The {self._titles[getattr(self, attr)].replace('&&', '&')} "
                        f"tab can't show that value, so the change was undone. ({e})")

    def _tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.files and self.profile is not None:
            self.files.refresh()  # other tabs may have changed the files meanwhile

    def _clear(self) -> None:
        """Show no save at all."""
        self.source, self.profile, self.catalog = None, None, None
        self._version, self._missing = None, frozenset()
        self.wiki.set_catalog(None)
        for tab in self._tab_widgets():
            tab.unload()
            i = self.tabs.indexOf(tab)
            self.tabs.setTabText(i, self._titles[tab])
            self.tabs.setTabToolTip(i, "")
            self.tabs.setTabEnabled(i, True)
        self.statusBar().clearMessage()
        self._update_state()

    def _select_shown(self) -> None:
        """Select the row of the save that is shown (after a switch to another one failed)."""
        if self.source is None:
            return
        row = self.sources.find_key(self.source.key)
        if row is not None:
            self.sources.blockSignals(True)
            self.sources.setCurrentItem(row)
            self.sources.blockSignals(False)

    # --- save ----------------------------------------------------------------------------

    def save(self) -> None:
        src = self.source
        if self.profile is None or src is None or not self._dirty() or src.save_blocked:
            return
        edited = copy.deepcopy(self.profile)  # the worker never touches the live profile
        if isinstance(src, HeadsetSource):
            h, n = src.info.headset, src.n
            fn = lambda: service.save_to_headset(h, n, edited, self.store, self.workdir)  # noqa: E731
        else:
            fn = lambda: service.save_to_folder(src.path, edited, self.store)  # noqa: E731

        def done(result: service.PushResult):
            self._writing = False
            self._end()
            where = f"\n\nWhat was there before is backed up in:\n{result.backup.path}" if result.backup else ""
            if result.ok:
                sound.play("success")
                self.burst()
                QMessageBox.information(self, "Saved", f"Saved to {src.label}.{where}")
            else:
                self._error("Check failed", "The files were written, but these do not match what "
                            "was sent: " + ", ".join(result.mismatched) + where)
            self.load_source(src)  # reload what is really there now
            if result.backup is not None:
                self.refresh()  # list the new backup

        def failed(e):
            self._writing = False
            self._end()
            made = service.backup_made(e)
            self._error("Not saved", str(e) + _backup_note(made, "What was there before"))
            if made is not None:
                self.refresh()  # list the backup that was made
        self._writing = True
        self._begin()
        workers.run(fn, done, failed)

    # --- restore -------------------------------------------------------------------------

    def restore_targets(self) -> list[RestoreTarget]:
        """Headsets with H3VR2, then Venture saves on this PC (live saves: service refuses while a
        Venture game is running and checks the slot's run state)."""
        heads = [RestoreTarget(info.label, info.headset, info.profiles,
                               blocked=orphan_text(info.orphans[0], info.headset.save_root)
                               if info.orphans else None)
                 for info in self.sources.headsets() if info.installed and not info.error]
        return heads + [RestoreTarget(info.save.label, info.save.save_root,
                                      [int(p.name[len("Profile"):]) for p in info.profiles])
                        for info in self.sources.venture() if not info.error]

    def restore_selected_backup(self) -> None:
        if not isinstance(self.source, BackupSource):
            return
        backup = self.source.backup
        dialog = RestoreDialog(backup, self.restore_targets(), self)
        if not dialog.exec():
            return
        target, n = dialog.chosen()
        if target is None:
            return
        self._restore(backup, target, n, replace=False)

    def _offer_recovery(self, backup, target, n: int, error: BaseException) -> bool:
        """Offer recovery only for a pre-write Quest remote denial; return whether it was handled."""
        if not isinstance(target, Headset) or not isinstance(error, ProfileLockedError):
            return False
        if getattr(error, "h3vr2save_recovery_allowed", True) is False:
            return False
        answer = QMessageBox.warning(
            self, "Recovery restore available",
            f"[SAVE-02] {error}\n\nRecovery restore is available. The editor cannot check for an active run or make a PC backup "
            "of this slot. Only proceed if you accept this risk.\n\n"
            f"The selected backup will be staged and checked before Profile {n} is replaced. "
            "The locked original will be kept on the headset and will not be deleted. If the "
            "check or swap fails, the editor will try to put the original back. Recovery will "
            "refuse while the game is running or when an earlier attempt was interrupted.\n\n"
            "Do you explicitly want to allow this recovery restore?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._recovery_restore(backup, target, n, error)
        return True

    def _recovery_restore(self, backup, target: Headset, n: int,
                          denial: ProfileLockedError) -> None:
        def done(result: recovery.RecoveryResult):
            self._writing = False
            self._end()
            warning = f"\n\n{result.warning}" if result.warning else ""
            if result.ok:
                QMessageBox.information(
                    self, "Recovery restored",
                    f"Restored into Profile {n} using recovery.\n\nThe locked original was kept "
                    f"at:\n{result.original}\n\nThe editor will not delete it. Keep it for "
                    f"recovery or archive it yourself later.{warning}")
            else:
                self._error(
                    "Recovery check failed",
                    "The replacement did not match the backup: "
                    + ", ".join(result.mismatched)
                    + f"\n\nRollback was completed and the original was put back. Recovery "
                      f"artifacts were retained; the original safety-copy path was:\n{result.original}"
                    + warning)
            self.refresh()

        def failed(e):
            self._writing = False
            self._end()
            self._error("Recovery not completed", e)
            self.refresh()

        self._writing = True
        self._begin()
        workers.run(lambda: recovery.recovery_restore(backup, target, n, denial=denial,
                                                       confirmed=True), done, failed)

    def _restore(self, backup, target, n: int, replace: bool) -> None:
        def done(result: service.PushResult):
            self._writing = False
            self._end()
            where = f"\n\nWhat was in the slot before is backed up in:\n{result.backup.path}" \
                if result.backup else ""
            if result.ok:
                QMessageBox.information(self, "Restored", f"Restored into Profile {n}.{where}")
            else:
                self._error("Check failed", "The backup was copied, but these files do not match "
                            "it: " + ", ".join(result.mismatched) + where)
            self.refresh()

        def failed(e):
            self._writing = False
            self._end()
            if isinstance(e, service.RunStateUnreadableError):  # before GuardError: a subclass
                answer = QMessageBox.warning(
                    self, "Run state unreadable",
                    f"The run state of Profile {n} could not be read. Replace it anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if answer == QMessageBox.StandardButton.Yes:
                    self._restore(backup, target, n, replace=True)
                return
            if self._offer_recovery(backup, target, n, e):
                return
            made = service.backup_made(e)  # not `backup`: that names the one being restored
            self._error("Not restored", str(e) + _backup_note(made, "What was in the slot before"))
            if made is not None:
                self.refresh()
        self._writing = True
        self._begin()
        workers.run(lambda: service.restore(backup, target, n, self.store,
                                            replace_unreadable_run_state=replace), done, failed)

    # --- settings, about, close ----------------------------------------------------------

    def _settings_dialog(self) -> None:
        if self._busy:
            return
        if SettingsDialog(self.settings, self).exec():
            theme.apply(QApplication.instance(), self.settings.theme)
            fx.set_enabled(self.settings.animations)
            self.apply_sound_settings()
            self.theme_changed()
            self.wiki.pictures_changed()
            self.storage.pictures_changed()
            if not self._store_fixed:
                self.store = BackupStore(self.settings.effective_backup_root())
            self.refresh()

    def _about(self) -> None:
        QMessageBox.about(self, f"About {APP_NAME}", ABOUT_TEXT)

    def closeEvent(self, event) -> None:
        if self._writing:
            QMessageBox.warning(self, "Please wait", "A save or restore is still running. Close "
                                "the window when it has finished.")
            event.ignore()
            return
        if not self._confirm_discard():
            event.ignore()
            return
        if self._own_workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)
        event.accept()
