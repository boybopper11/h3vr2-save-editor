# In-game verification

Results of the in-game check of the save editor (plan Task 10), done with the owner on
2026-11-24.

- Headset: the owner's Quest 3, over USB.
- Game version: 20261124C. The editor ran with the 20261119E item catalog; the 20261124C catalog
  built afterwards is identical apart from its version field.
- Save slot: Profile 2 only. Each edit was made with the editor's model code and written with
  its headset save (`service.save_to_headset`), which backs up the slot first and checks the
  pushed files; restores used `service.restore`. The owner checked each edit in the game; the final restore
  back was checked by md5 and by reading the restored files (see the table).

## Results

| Area | What was done | Result |
|------|---------------|--------|
| Money | 1,114 → 50,000 (backup `2026-11-24_153554`) | PASS: 50,000 in game |
| BrainCloud persistence | An online session and a full quit, then two later relaunches | PASS: the edited money survived an online session and later relaunches |
| Level | XP 1,436 → 11,250, level 3 → 10 (backup `2026-11-24_153758`) | PASS: level 10 in game |
| Spawner unlocks | USAS-12 added to the unlock list with `set_unlocks` (backup `2026-11-24_154808`) | PASS: USAS-12 and G17 in the spawner |
| Resources | Meat, metal and mustard 13 / 8 / 54 → 1,500 each | PASS: 1,500 each in game; the game does not clamp at 1,500 |
| Capacity and recycler upgrades | Meat, Metal and Mustard Capacity and Recycler Efficiency 0 → 10 (backup `2026-11-24_155502`; only Economy and Flags written) | PASS: all four maxed in game |
| Extract and Inventory Capacity | Extract Capacity 10, Inventory Capacity 5 (backup `2026-11-24_155819`; only Flags written) | PASS: confirmed in game; see "Storage pages" below |
| Storage add | Health Capsule added to the first storage page (index 0), cell (9, 0), identity rotation (backup `2026-11-24_154103`) | PASS: the capsule is in storage; the game accepts identity rotation |
| Game-running guard | Save attempted while H3VR2 was running | PASS: the save was refused on the real device |
| Never-run guard | Slot 2 at the start, before it had done a facility run | Refused on the real device (see below) |
| Run in progress refusal | Owner made a mid-run save in slot 2 (level transition, then save and quit) | PASS: the game wrote the run-state file holding the run; the editor read it as "run in progress"; `save_to_headset` was refused; restore was refused with and without the `replace_unreadable_run_state` override; headset checksums were unchanged and no backups were created |
| Max-out stress test | Owner request, done through the editor's model and service (the 462 containers via the same test-only bypass as the chip; the shipped editor still only adds capsules): money 500,000; level 250 (XP 7,781,250); meat, metal and mustard 30,000 (cap at capacity level 10); upgrades with a BaseUpgradeDef maxed; all 645 spawner items unlocked, including 18 hidden; storage filled | Written and checksum-verified; the owner then played a run on it |
| Restore to pre-edit | Slot 2 restored from `2026-11-24_153554` with `service.restore` (safety backup of the edited state `2026-11-24_160400`) | PASS: headset md5s matched the manifest for all 11 files; in game 1,114 money, level 3, no upgrades, one storage page |
| Restore back | Slot 2 restored from `2026-11-24_160400` (safety backup `2026-11-24_160557`) | PASS (files): 12 of 12 md5s matched, and the restored files read back as money 50,000, level 10, six upgrades, unlocks G17 and USAS-12, six storage pages. No separate in-game check was recorded |

The pre-edit backup has 11 files and the edited one has 12, because the game created
`VendOS.json.gz` between the two (see the next section).

## The unlock list (VendOS) appears only after the first VendO upload

Slot 2 had no `VendOS.json.gz` at the start, so the unlock test could not run at first. To find
out how the file comes into being, a chip (`Module_CHIP`, 3×2) carrying the G17 design was
placed in storage with a one-off test script that bypassed the editor's add limits (backup
`2026-11-24_154236`). This was not an editor feature at the time. Since 0.2.0 the editor adds any storable item, marking
non-capsules experimental.

The owner uploaded the chip at the VendO terminal. The game consumed the chip and created
`VendOS.json.gz` with `UploadedItems` = [G17Gen3]. This confirms the research (the upload writes
item definition ids) and that the file exists only after the first upload. The owner decided the
editor keeps it that way: it never creates VendOS, and for a save without it the Spawner tab says
to upload any design at the VendO terminal once. The owner also decided no chip feature is
needed, since unlocks do the same job.

## Storage pages

- Pages = Inventory Capacity + 1. Slot 2 had one page at capacity 0 (slot 0 has two pages at
  capacity 1). After Inventory Capacity 5, the game rewrote the storage with six pages.
- The game saved page index 4 (page 5) with `gridSize` [0, 0] and no items, probably a page not
  opened yet. The editor listed all 12 stored items without trouble, and "Add item" never places
  anything on such a page. The Storage tab now shows it as "Empty page (not opened in the game
  yet)".

## Run state and the owner's run-history rule

- At the start, slot 2 had never done a facility run. It had neither `FacilityRunInProgress` nor
  `FacilityRunHistory`, and the editor refused to save to it. The owner chose to keep refusing
  such saves until they have done at least one run.
- The owner then finished a run in slot 2. The game wrote `FacilityRunHistory` but not
  `FacilityRunInProgress`: it writes the run-state file only for a run saved part-way. So a
  missing run-state file does not mean "never ran".
- The owner's rule, now in the editor: a save is writable when its run-state file is there and
  holds no run, or when that file is absent and `FacilityRunHistory` exists (the editor checks
  the file name only and never opens it). A save that never did a run can be viewed but not saved. A run in
  progress, or a run state that cannot be read, refuses. This applies to headset and folder saves.
- After the run, slot 2 was writable under this rule, and every edit above was made to it.

## Cosmetics, worn gear, store stock and Story NPCs (2026-12-08, game 20261203O)

Slot 2 (Profile2), done by the owner on a Quest 3. On this install the save folders were written by
the game itself, so `adb` cannot read or write them. The save went out and back through two small
in-game helper mods, and the edits were made on the PC copy with the same code as manual mode:

1. A helper copied Profile2 to the shared Download folder at game start (14 files, 0 errors), and
   it was pulled to the PC.
2. The editor backed the copy up, then made the edits below. Exactly four files changed
   (Cosmetics, Flags, PlayerHubState, Stores); the other ten stayed byte-identical.
3. A second helper replaced Profile2 with the edited copy at the next game start (14 restored,
   0 errors), and its read-back of the restored files matched the edited copy byte for byte.

The owner then loaded slot 2 and saw every change:

| Edit | Result in-game |
|---|---|
| Gloves set to Gloves Camo 7 (not obtainable in normal play) | Worn |
| `CannedMeat` set to 2 ("Rescued") | Canned Meat is in the hub |
| Hoarding Meat box 0: item set to USAS-12, price 1 | Sold on the shelf for 1 |
| Worn Head changed from Medium Helmet to Hard Hat | Worn |
| Chest rig, belt and backpack (their pockets hold items) | The editor refused to change them; unchanged in-game |

Slot 2 has no `ScanData.json` yet (the game writes it on the first scan, and the editor never
creates it), so the Scans tab was not tested.

## Observations

- Overflow pages: at Inventory Capacity 5 the game wrote 6 pages, one of them 0x0 and empty.
  After a run with full storage the game used that page (now 12x8, holding a Rack Backpack and 8
  small containers) and appended a 7th page (holding a Pipe Wrench), consistent with overflow
  pages. The editor listed all pages without error. A dedicated overflow-items test is planned.
- Store B, Store C and Home Apartment flags: pinned by the owner for investigation. The editor
  does not set them.

## Not tested in-game

- Adding storage items of kinds other than a wearable. 2026-12-13: a non-capsule **wearable**
  passes (see below). Firearms and containers are still untested: the app says a gun goes in with
  no magazine and a bag is empty. Before that, only a Health Capsule had been checked.
- Moving stored items: done, 2026-12-13, see below.
- Which way up the Storage grid is: the vertical axis is confirmed, the horizontal one is
  mirrored. See below.
- Wiki tab pictures: loaded from wiki.h3vr2.com only when run from source on Windows. The
  packaged macOS and Linux builds have not fetched a picture yet (they fall back to the Retry
  note if they cannot).
- The Store, Home and LevelUnlock flags (see Observations).
- Scans (Mark all scanned): needs a save that already has scan data.
- Changing a gear slot to "(none)", and swapping a chest rig, belt or backpack whose pockets are
  empty.
- Manual mode was checked by hand once, on a PC copy of slot 2.
- Steam Frame (FramePort): contributed by ahward21 and tested by them; not tested here (no
  Steam Frame). Its unit tests run against a fake SSH runner.
- Venture saves: tested only against a copy of Venture's folder layout (taken from Venture's
  source and a second editor that targets it), not a real Venture install. The running check
  looks for a process named `venture-runtime`, also from Venture's source.
- The Facility theme (the default look) was checked from source on Windows 10 only. The release
  smoke test fails a packaged build whose fonts or icons are missing, but nobody has looked at
  the packaged Windows, macOS or Linux builds yet. On macOS the system font is larger, so tabs
  and buttons may need a size check.
- The macOS and Linux builds. Everything above ran on Windows.

## Writer integrity (offline, 2026-12-13)

Run because of reports of the game crashing or freezing when loading a save after a newer game
version was installed. `tests/test_save_integrity.py` holds these checks; they need no headset.

- **No edit, no write.** A save opened and saved with nothing changed writes no files and leaves
  all 17 files byte for byte identical. Only a file that was really edited is ever re-encoded; the
  others keep their original gzip bytes.
- **One field, one field.** A single-value edit changes exactly that path: the whole JSON envelope
  is compared with a type-strict diff (int, float and bool kept apart), and no other file is
  touched. Done for every writable file that has an integer field (7 of the 9; `ScanData` and
  `VendOS` have none, so they are edited through other calls).
- **No new files.** With `VendOS.json.gz` deleted, `set_unlocks` raises and writes nothing, so the
  editor cannot create VendOS or ScanData.
- **Stable on a second pass.** Reopening a save the editor itself wrote and saving it again writes
  nothing, and the same edit run twice produces identical bytes (gzip is written with mtime 0).

What this rules out is the editor mangling data it did not mean to change. What is left for those
reports is the game changing its save format, the files reaching the device in a way the game
refuses, or ids the running build has no data for.

**Not checkable yet:** the shipped catalogs stop at 20261203O, while the store build is a later
version, so the ids inside a save cannot be checked against the build the reporters are running.

## Transport: does the game load files adb wrote? (2026-12-13, game 20261204F)

Asked because of reports of the game crashing or freezing when loading a save after a profile
folder was copied onto the headset from a computer. The owner's Quest 3 over USB, Android 14
(SDK 34), game 20261204F, with the full `SaveData` folder pulled to the PC first (48 files, md5s
recorded) and nothing written during the test.

The three slots already held what the test needed, so it took one launch and no writes:

| Slot | Files' group | Who wrote it | Content |
|---|---|---|---|
| Profile0 | `1078` ext_data_rw | the game | money 800,332, level 250, 81 storage items |
| Profile2 | `1078` ext_data_rw | the game | money 495,125, 672 unlocks, 484 storage items |
| Profile1 | `2000` shell | **adb** | a copy of Profile0 |

`Profile1.appowned`, beside them, is owned by the game's own uid and unreadable to adb: the
leftover of an earlier experiment that renamed the game's folder aside and pushed a copy in.

In game, both slots holding the 800,332 save appeared as normal saves and **both loaded**.

**Result:** a profile folder written entirely by adb is readable by the game on this build. The
transport explanation does not hold on its own, so the post-update reports need another cause.

Not covered by this test: the newer build the reporters run, and other ways a folder reaches the
device (the Mod Manager's install path, extracting a ZIP on the device, an MTP copy).

## 0.2.0 behaviour in game (2026-12-13, game 20261204F)

Spare slot: `Profile1`, the spare (save slot 2; Profile0 is slot 1 and Profile2 slot 3). The
owner's real save is Profile2 and was not written by any step here. The edits were made with the
editor's own model and service code and written with `service.save_to_headset`, one feature at a
time so each change had its own look. Before the writes, the 17 files were byte-verified and a
full backup was pulled to the PC.

| Behaviour | Test | Result |
|---|---|---|
| Adding a non-capsule item | A `SosigHeadwear_MediumHelmet` (wearable, 2x2, `experimental`) added to storage page 3, 300,332 money charged | **PASS**: the helmet appeared as a loose item on that page |
| Moving a stored item | The same helmet moved from cell (0,6) to (10,6) | **PASS**: it appeared on the opposite side of the page |
| Paying for an item | Money 800,332 -> 500,000, Meat/Metal/Mustard left alone | **PASS**: the hub read 500,000 and the three resources unchanged |
| Storage grid, vertical | Items in save rows 0-3, page 8 rows tall | **PASS**: the packed block draws at the bottom, so row 0 is the bottom |
| Storage grid, horizontal | The helmet at column 0 was seen on the right; moved to column 10 and seen on the left | **The page is drawn mirrored left-to-right.** The saved cell is right either way; only the picture is flipped. The editor still draws column 0 on the left. |

**What the game itself did with an editor-written wrapper.** After the session the game rewrote
`Inventory.json.gz` and kept the item: same page and index, same `rectMin`/`rectSize`, same
`contents.GridSize [2,2]`, `Version 0`, `Components []` and the same negative `InstanceSeed`. It
recomputed `position` from the cell (`y` 0.136738 -> 0.284786), so `position` is derived data and
`rectMin` is what counts. `Transform` rotation drifted 1.0 -> 1.00000012, float noise.

**Still untested here:** firearms and containers added to storage, the VendO route for paying
(Meat/Metal/Mustard), and `Quick add`.

## A profile written over adb was unreadable by the game (found and fixed 2026-12-13)

The first write of that test made the slot read "no save". The cause was the push, not the save:
`push_profile` copied the profile into a sibling folder with `cp -r` and renamed it into place, so
the tree landed `770` folders / `660` files owned `shell:shell`. The game runs as its own uid and
could not open it. Setting the modes to the game's own (`777`/`666`, group `ext_data_rw`) made the
slot reappear with the edit intact and the file contents unchanged, which is what identified it.

The fix (`1f4da7c`) gives the copy the modes the game's own files carry, best-effort `chgrp`s it to
the parent folder's group, reads the result back with `stat`, and refuses to swap in a copy the
game could not open. A push through the fixed path left the slot visible and the moved item where
it belonged.

Not explained: a 2026-11-24 run of the same push path did load in game. The swap landed 2026-11-23,
so code history does not account for it; a shared-storage change in a Quest OS update between the
two dates is the likelier explanation. The read-back check is what guards against that changing
again.



