# H3VR2 Save Editor

A desktop tool for backing up, inspecting and editing H3VR2 single-player save data, on the
headset, in Venture on your PC, or in a folder on your PC.

Single-player save tool. It never reads, changes or creates run, score or stats data. Restoring copies your own backup back unchanged.

Not affiliated with RUST LTD.

> **Christmas preview 0.2.2rc1 - UNTESTED IN GAME.** Keep a separate backup on your
> computer before trying this version. Start with a spare slot. For the stable release use
> [0.2.1](https://github.com/boybopper11/h3vr2-save-editor/releases/tag/v0.2.1).

## Troubleshooting a Quest connection

* **USB-01** - Developer Mode alone does not establish a connection. Unlock the headset,
  connect directly with a USB data cable, put on the headset and accept USB debugging.
  Try another cable and port. On Windows check the ADB driver in Device Manager.
* **ADB-01** - Check the prompt inside the headset. Allowing file access is separate from
  allowing debugging. If the prompt is missing, reconnect while wearing the headset.
* **ADB-02** - Wake the headset, close competing ADB tools, reconnect and refresh.
* **ADB-03** - Check Linux USB permissions and udev rules. Sign in again after group changes.
* **ADB-04** - Select the platform-tools ADB executable in Settings or use the download offer.

### Recovery restore (experimental)

Select an existing PC backup, choose **Restore backup**, and select the affected Quest slot.
If the Quest denies read access before a write, the editor offers a separate recovery prompt.
Choose **No** to cancel. Recovery cannot check for an active run or create a PC backup of the
locked slot. Only continue with a backup you trust and the game fully closed.

The editor verifies the staged files, renames the original beside the slot, and checks the
replacement. It tries to roll back if verification fails. Keep the location shown after recovery.
The preserved folder is still on the headset and uninstalling the game can remove it. If USB
disconnects or rollback fails, leave the game closed and keep all folders until you can identify
the original. Recovery cannot extract an unreadable profile.

### USB file transfer (MTP)

Quit the game and allow file access on the Quest. In **Manual mode**, choose **Import USB
transfer (MTP)**. Select a mounted Profile folder or a local copy, then a separate local
destination. On Windows, copy the entire Profile folder with File Explorer first. On macOS
use an MTP transfer app or mount. On Linux you can use a filesystem mount such as GVfs.
The editor checks the visible files and opens a new local working copy. Hidden or inaccessible
files cannot be verified. There is no automatic MTP write-back. Keep the original.

## Who it is for

- Restoring a lost or damaged save from one of your own backups.
- Testing mods against a known save state.
- Debugging single-player behaviour.

Every save and restore first backs up what it replaces and checks the written files afterwards.
Writing to a headset is refused while the game is running or a run is in progress (a run state
that cannot be read also refuses). Saving edits also needs a save that has done at least one
facility run; one that never did can be viewed but not saved. Saving edits to a folder on disk
skips only the game-running check: it still refuses a save with a run in progress or one that
never did a run.
Restoring to a folder skips the game and run checks. Venture saves on this PC are the exception:
there, saving and restoring are refused while a Venture game is running, and restoring also checks
for a run in progress.

## Supported platforms

- Windows 10/11 (x64), macOS (universal2: Intel and Apple silicon), Linux (x64).
- Headsets:
  - **Meta Quest:** Quest 2, Quest 3, Quest 3S and Quest Pro, connected over USB with developer mode on (`adb`).
  - **Steam Frame:** H3VR2 ported via FramePort (Lepton), connected over USB or Wi-Fi (`ssh`).
- Venture (the Quest emulator for PC) on Windows and Linux: its saves are listed on their own.

You can also open a `Profile<N>` folder from disk (for example a copy you made earlier).

### Venture (PC)

If you play H3VR2 in [Venture](https://github.com/Villagers654/Venture), the editor finds its saves
on this computer and lists them under **Venture (this PC)**, one entry per Venture account (and per
pinned game version). They open and save like a folder, with a backup first. Close the game in
Venture before saving: the editor refuses to write while any Venture game is running, because it
cannot tell which game is open. It looks in Venture's data folder: `%LOCALAPPDATA%/Venture` on
Windows, `~/.local/share/venture` on Linux, or `VENTURE_DATA_DIR` if you set it. Venture support
has only been tested against a copy of its folder layout, not a real Venture install yet.

### Manual mode (no headset)

When no headset is detected, or H3VR2 isn't installed on it, the left panel offers **Manual mode:
edit a save on this computer…**. Choose a save file (any `.json.gz` in a `footlong.base` folder),
a `Profile<N>` folder (a renamed copy works too), or the `SaveData` folder that holds them, or paste
its path. A single save file opens its whole Profile folder, because the run checks need the
files next to it. On the Quest the saves are in `Android/data/com.rustltd.h3vr2/files/SaveData`
(newer installs may use a longer folder name ending in `com.rustltd.h3vr2`, such as
`mr.com.rustltd.h3vr2`; the editor finds either on a connected headset and in Venture):
copy the whole Profile folder over, edit it, then copy it back with the game closed.

**"Can't be read over adb (permission denied)".** On some installs, for example after the saves
were restored by the game itself, only the game can open its own save folders, and adb is refused.
The editor then lists those profiles as warnings and offers manual mode. Editing on the headset is
not possible for them, so the save has to be copied off and back by something running inside the
game (such as a save backup/restore mod), and edited here in manual mode.

## Download and first launch

Downloads are on the Releases page: `H3VR2SaveEditor-<version>-windows-x64.zip`,
`-macos-universal2.zip` and `-linux-x64.tar.gz`. Unpack the whole folder and keep its files together.
On Debian, Ubuntu (22.04 or newer) and Mint you can instead install
`H3VR2SaveEditor-<version>-linux-amd64.deb` with `sudo apt install ./H3VR2SaveEditor-<version>-linux-amd64.deb`:
it goes to `/opt/h3vr2-save-editor`, adds **H3VR2 Save Editor** to the app menu and the
`h3vr2-save-editor` command, and pulls in the libraries it needs.

The builds are **not code-signed**, so your system warns you the first time:

- **Windows:** SmartScreen shows "Windows protected your PC". Click **More info → Run anyway**.
- **macOS:** right-click `H3VR2SaveEditor.app` → **Open**, then **Open** again. Or remove the
  quarantine flag in Terminal: `xattr -dr com.apple.quarantine H3VR2SaveEditor.app`
- **Linux:** run `./H3VR2SaveEditor/H3VR2SaveEditor` (`chmod +x` it if needed).

## adb and Steam Frame SSH

For **Quest** headsets, the app talks to the headset through `adb`, which is never bundled. It looks for the path set in
Settings, then `adb` on your PATH, then the usual install places (such as an Android SDK).
If it cannot find one (and no Steam Frame is connected) it asks before downloading Google's platform-tools; nothing is downloaded
unless you click Yes. You can instead pick an existing adb in Settings.

For **Steam Frame** headsets with H3VR2 installed through FramePort, the app uses your system's built-in OpenSSH (`ssh`) and automatically picks up the Steam Frame address and SSH pairing keys saved by FramePort (as well as direct USB `10.86.200.233` or Frame hotspot `10.35.78.1` links). You can also enter a Steam Frame address (`[user@]host[:port]`) or SSH private key manually in **Settings**.
The first connection to a Steam Frame records its host key, and later connections must match it.

Steam Frame support was contributed by [ahward21](https://github.com/ahward21) (from
[h3vr2-save-editor-Frame](https://github.com/ahward21/h3vr2-save-editor-Frame)). It is
community-tested: the maintainers do not have a Steam Frame to test it on.

See [Credits](#credits) for everyone whose work is in this editor.

## Using it

1. **Close the game before saving.** Writes to a headset are refused while H3VR2 is running or a
   run is in progress, but closing the game first avoids surprises.
2. Choose a source on the left: a headset, a backup, or a folder. You can also drag a save
   folder (a Profile folder, SaveData, or one save file in it) onto the window to open it.
3. Edit on the tabs and press **Save to source**. A backup of what is being replaced is made first.

**Settings** also has a **Theme**: Facility (the default, a dark look from the Venture edition), the
same as your system, Light or Dark. Facility comes with a little animation (a wobbling hot-dog logo,
guns firing hot dogs, a burst of them when you save or add to storage); turn it off with
**Animations** in Settings. **Sound** in Settings turns the button and dialog sounds off or on
(on at first), turns on a short menu music loop (off at first) and sets the volume.

The editor only writes a save that has done at least one facility run (it checks that the
game has a run history for the save, and never reads what is in it) and that has no run in
progress. A save that has never done a run can be opened and looked at, but not saved: play one
run in the game, quit, then try again.

The **Storage** tab draws each page as the game's grid, with the item's wiki picture on each tile
when the wiki is on. Drag an item to move it to another free spot on its page: the outline is
green where it fits and red where it doesn't, and Esc cancels. Nothing is ever removed.

Any item that can be stored can be added (except the paid preorder gloves). Only capsules are
confirmed to load in the game; other items are marked **Experimental**, because they go in with
no extra parts (a gun has no magazine, a bag is empty). Your save is backed up when you save, so
**Restore backup** undoes it if an item doesn't load right.
To add one, click **Add item…** (or **Add to storage…** in the Wiki tab), pick the item, then
move over the page and click where it goes. **Put at first free spot** places it for you,
**Keep placing** adds several in a row, and Esc stops. The grid shows row 0 at the bottom, the
way the game's save data counts rows: checked in game on 2026-12-13. The game draws its pages
mirrored left to right compared with the editor's picture, so a cell can look like it sits on the
other side; the cell the editor saves is the cell the game uses, only the drawing is flipped.
**Quick add…** lets you search every item by name, or pick a group (such as every capsule), tick
what you want and add it all to the first free spots, skipping items you already have (including
ones inside a pouch or pocket) unless you untick that.

Adding is free unless you choose otherwise. **Pay with** (in the placing bar and in Quick add)
can instead take **Money** (the price the wiki lists under Sellable, which the game's store may
not match) or the **VendO cost** in meat, metal and mustard from the save's Economy. A warning
shows while a paid choice is picked, and the editor asks before taking anything, showing what
will be left. Nothing is paid if the item doesn't fit, nothing goes in if the save can't pay, and
nothing is written until you click **Save to source** (Restore backup undoes a save). Prices are
filled in from the wiki when the wiki is turned on in Settings; otherwise type them in.

## What it edits

You can edit money and resources, XP and level, VendO spawner unlocks, base upgrades, level
unlocks, hub merchants, loadouts and story NPCs, items added to storage, worn gear, cosmetics
(gloves and outfit), store stock (prices and items) and scans. It writes only these save files:
Economy, Experience, VendOS, Flags, Inventory, Cosmetics, ScanData, Stores and PlayerHubState.

- **Worn gear:** what you wear in the hub (head, face, chest, belt, backpack, ears). A slot whose
  item still holds things in its pockets cannot be changed: empty its pockets in the game first.
  Health, body pockets and status effects are never changed.
- **Cosmetics:** your gloves and outfit, picked from every glove and outfit in the game.
- **Store stock:** the price and item of each box on the hub shop shelves. Boxes are never added
  or removed. The game restocks shops after you complete a facility level, which replaces edited
  stock.
- **Scans:** which WienRpedia entries are scanned, with **Mark all scanned**.
- **Story NPCs:** on Base & Levels, whether Canned Meat has been rescued and shows in the hub.

## All files tab

The **All files** tab is an advanced, raw view of the save: every value in every file, by name,
with a search box and a **Numbers only** switch. Values in the files the editor writes anyway
(the ones the other tabs change) can be edited: double-click a value and type a new one. A value
keeps its kind (a whole number stays a whole number, true/false stays true/false), and nothing is
added or removed, only changed. A change goes straight into the file with no other checks, so use
the other tabs where you can; the tab that shows the same file updates at once, and if it can't
show the new value the change is undone. Other files are shown read-only. Files with run, score
or statistics data are never shown, the paid preorder gloves can't be typed in, and saving still
refuses a save with a run in progress or one that has never done a run.

## Wiki tab

The **Wiki** tab lists every item in the open save's catalog by category, with a search box.
Click an item to see its type, grid size, whether it can be unlocked in the VendO spawner or
stored, and its game id. **Open on the H3VR2 Wiki** opens its page in your browser, and
**Add to storage…** switches to the Storage tab so you can click where it goes.

Item pictures, and the prices used when paying for items in Storage, come from the community
[H3VR2 Wiki](https://wiki.h3vr2.com). The wiki is off until you click **Use the wiki** in the tab
(or turn it on in **Settings**). Only each item's game id or name is sent to wiki.h3vr2.com, only
pictures on screen are loaded, prices are fetched only when you pay for an item, everything is
kept in this computer's cache folder, and no pictures are fetched while another tab is open. Apart from this,
the adb download you agree to and connecting to your headset, the app does not go online.

## Backups and restoring

Backups go to `<Documents>/My Games/H3VR2_SaveBackups` (you can choose another folder in
Settings). To restore, select a backup and use **Restore…**, then pick the headset or folder to
restore it to. The restore first backs up what it replaces and copies your backup back unchanged.

## After a game update, or with mods

Reports have come in of the game crashing or freezing while loading a save after a newer game
version was installed. Copying a whole profile folder onto the headset from a computer was the
first suspicion, but a test on 2026-12-04F found the game loads a profile folder that adb wrote
just as readily as one it wrote itself, so that is not the explanation on its own.

Whatever the cause, keep your data safe:

1. Back up every profile you care about. The editor copies a profile and checks it.
2. After an update, launch the new game version once, load the save you want, and quit it fully.
   Then open that save with the editor and use **Save to source**, or copy your files *over* the
   ones the game has just written.
3. If a save refuses to load, keep it. Do not delete the folder: it is the only evidence of what
   went wrong.

The editor keeps working across game updates and on modded installs. Ids it has no item data for,
such as a mod's own items or items a newer version added, are still saved, and entries a save
already had are never dropped. What no version of the editor can do is make the game load files it
refuses to read.

## Development

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # Scripts/ is bin/ on macOS and Linux
.venv/Scripts/python -m pytest
.venv/Scripts/python -m PyInstaller h3vr2save.spec   # builds dist/H3VR2SaveEditor
dist/H3VR2SaveEditor/H3VR2SaveEditor --smoke-test    # prints "ok" (or --smoke-test=<file> writes it there)
```

Pushing a tag like `v0.1.0` builds and attaches the three packages to a GitHub Release.

## Credits

**[buizness](https://github.com/buizness)(Discord : buizness.)**, for the Venture edition:
**[h3vr2-save-editor-pcvr-only-venture](https://github.com/buizness/h3vr2-save-editor-pcvr-only-venture)**
(MIT). It is a separate project, not a GitHub fork of this one, so it does not show up in this
repository's forks; it is a single-file editor for H3VR2 saves in Venture on PC. From it:

- **Venture support**: how H3VR2 saves are laid out in Venture, used to find them on this PC.
- **The facelift**: the Facility look (the default theme), its hot-dog and gun drawings, and the
  animations (wobbling logo, toolbar gun, start-screen gun scene, hot-dog burst).
- **The wiki feature**: item pictures from the H3VR2 Wiki, the way they are looked up (by game
  id, then by the item's wiki page) and wiki prices for paying for storage items.
- **Interface sounds and the menu music loop**, made in code with no recordings.
- **Storage**: the grid drawn as tiles with item pictures, adding any storable item (marked
  experimental), and paying for items.
- **Drag and drop** of save folders onto the window, and the **All files** tab.

Most of these were rewritten for this editor rather than copied; the license is in
`LICENSES/MIT-Venture-edition.txt` and the details are in `THIRD_PARTY.md`.

**[ahward21](https://github.com/ahward21)**, for Steam Frame (FramePort) support:
[h3vr2-save-editor-Frame](https://github.com/ahward21/h3vr2-save-editor-Frame).

Item pictures and prices come from the community-run [H3VR2 Wiki](https://wiki.h3vr2.com) when
you turn it on. Fonts: Chakra Petch, Barlow and JetBrains Mono (SIL Open Font License).

## License

MIT, see `LICENSE`. Qt/PySide6 are LGPLv3, see `THIRD_PARTY.md`. No game art is included.
