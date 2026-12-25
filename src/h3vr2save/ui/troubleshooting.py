"""Keep the original diagnostic, with a stable support code and specific next steps."""
import re

_RULES = (
    ("ADB-01", r"unauthorized|authorizing", "Unlock the Quest and allow USB debugging for this computer. If the prompt is missing, reconnect USB while wearing the headset. File access is a separate prompt. Refresh."),
    ("ADB-02", r"device offline|device is offline", "Wake the headset. Reconnect the data cable, close other ADB tools and refresh. If it stays offline, restart the headset."),
    ("ADB-03", r"no permissions", "On Linux, check the Android USB udev rules and your user group permissions. Reconnect the device after signing in again."),
    ("ADB-04", r"adb scan failed|cannot run adb|adb (was )?not found", "In Settings, select the platform-tools adb executable or download it. Close other ADB tools and refresh."),
    ("USB-01", r"no headset|no devices|device .*not found", "Quest: enable Developer Mode, unlock the headset, use a USB data cable directly on the computer and allow USB debugging. Try another port or cable, then Refresh. On Windows check the ADB driver. For Steam Frame check FramePort pairing and the address in Settings."),
    ("SAVE-01", r"orphan|interrupted|rollback|safety copy|swap.*failed|_old", "Keep every copy. Leave the game closed and reconnect the same device. Check the paths above before retrying. If unsure, share this code and the folder names with support."),
    ("SAVE-02", r"adb was denied|can.t be read over adb|remote .*failed: permission denied|cannot read.*profile over adb", "Close the game and reconnect. Keep the original and any complete backup. If access stays blocked, copy the entire profile through USB file transfer if available and open the local copy in Manual mode."),
    ("SAVE-03", r"checksum|do not match|damaged|incomplete|corrupt|gzip|truncated", "Keep both copies. Check free space and the connection. Compare the files with a known good backup before attempting another restore."),
    ("SAVE-04", r"h3vr2 is running|game.*running|close the game|still running", "Quit the game fully and let any transfer finish. Refresh before retrying."),
    ("SAVE-05", r"run in progress|active run|never .*run|not done a facility run|run state|mid.run", "Return to the hub and finish a run in game. Quit normally, then reload the profile before editing."),
    ("SAVE-06", r"not installed|not a save|not an H3VR2 save|path of a save", "Confirm the headset account and game installation. For a new game create a slot and quit normally. For a local copy select the whole Profile folder containing footlong.base."),
    ("SAVE-07", r"inside the backup folder|backup folder .* is inside", "In Settings choose a separate backup folder outside your working saves. Open a working copy to edit."),
    ("SAVE-08", r"not what this profile was loaded from|missing .*edits change", "Keep your edits separate. Reload the intended slot and check its contents before reapplying changes."),
    ("SAVE-09", r"no save data|no profiles yet", "Check the slot and headset account. If this is a new profile, complete a run and quit normally before refreshing."),
    ("FRAME-01", r"ssh|frameport|steam frame", "Check the FramePort pairing, network address and SSH key in Settings. Verify the host identity before accepting a changed key."),
    ("DISK-01", r"no space|disk full|free space", "Check available space on both devices. Keep all backups and free space elsewhere before retrying."),
    ("FILE-01", r"permission denied|access is denied|read.only|winerror 5", "Check the reported path. Close other programs using it and choose a writable local folder. Check temporary folder permissions."),
    ("NET-01", r"download failed|wiki|timed? ?out|network", "Check the connection and retry. For ADB downloads you can also select an existing platform-tools installation in Settings."),
    ("MTP-01", r"USB import failed", "Close the game, allow USB file access and copy the entire Profile folder again. Choose a separate writable local destination. Keep the original."),
    ("EDIT-01", r"cannot pay|money|afford|price", "Check the price and available balance. Reduce the quantity or select another available payment option."),
    ("EDIT-02", r"cannot add|cannot move|no room|overlap", "Check the item restrictions and available grid space. Try a free area on another page or reduce the quantity."),
    ("EDIT-03", r"cannot change|can't change|invalid value", "Check the allowed values and game version. Reopen a clean copy if the field is missing or unsupported."),
)


def explain(title: str, detail: object) -> str:
    text = str(detail)
    for code, pattern, tip in _RULES:
        if re.search(pattern, text + " " + title, re.I):
            break
    else:
        code = "APP-01"
        tip = "Keep your backups. Record the action, game and editor versions and this message for support. Remove private paths before sharing."
    return f"[{code}] {text}\n\nWhat to do next\n{tip}"
