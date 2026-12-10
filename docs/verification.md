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

- Adding storage items of any kind other than capsules. Only a Health Capsule was added with the
  editor and checked in-game. Since 0.2.0 any storable item can be added, marked experimental in
  the app; they go in with no extra parts. The chip above went in through a test script.
- Moving stored items (0.2.0). Only rectMin and position change, position by 0.1 per cell; not
  yet checked in-game, and it relies on the grid orientation below.
- Which way up the Storage grid is. The editor draws rectMin row 0 at the bottom, because the
  game's cell centre puts y = 0 below the page centre (research.md, Step 3). Nobody has compared
  a page side by side with the game yet, so it could be mirrored (up/down or left/right). Where
  an item lands in the save is right either way; only the picture would be flipped.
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
