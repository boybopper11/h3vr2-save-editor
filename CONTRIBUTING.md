# Contributing

Thanks for helping. This tool edits real save data, so changes are judged first on whether they
can lose or corrupt someone's save.

## Ground rules

- Never add code that writes a save without taking a backup first, and keep the check that reads
  the written files back.
- Do not read or write run, score or stats data. The editor writes only the files in
  `WRITABLE` (`src/h3vr2save/model/profile.py`), which the README's "What it edits" section
  describes; a run, score or stats file must never be added to it.
- Keep new item kinds out of `ADDABLE_KINDS` until an in-game test confirms the game accepts
  them.
- The UI talks to hardware and disks through `workers.run`; do not block the Qt event loop.

## Development

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"   # Scripts/ is bin/ on macOS and Linux
.venv/Scripts/python -m pytest
.venv/Scripts/python -m PyInstaller h3vr2save.spec
```

The tests use a fixture profile under `tests/fixtures/` and a fake adb (`tests/fake_adb.py`);
they never touch a real headset or your own backups.

## Pull requests

- Keep the change focused, and add or update tests for behaviour changes.
- Run the full test suite before opening a pull request; CI runs it on Windows, macOS and Linux.
- Describe how the change was checked. Changes that touch save or restore logic should say what
  was tested against a real save, or why that was not possible.
- By contributing you agree your work is licensed under the project's MIT license.
