# Third-party notices

## PySide6 and Qt (LGPLv3)

H3VR2 Save Editor's user interface uses [PySide6](https://pypi.org/project/PySide6/) (Qt for
Python) and the [Qt](https://www.qt.io/) libraries, which are licensed under the GNU Lesser
General Public License version 3 (LGPLv3). The license text is at
<https://www.gnu.org/licenses/lgpl-3.0.html>; Qt's source code is available from
<https://code.qt.io/> and PySide6's from <https://code.qt.io/cgit/pyside/pyside-setup.git/>.

This program's own code is MIT licensed (see `LICENSE`). Qt is not modified.

### License texts

Every download contains the full texts of the LGPLv3 and the GPLv3 (which the LGPLv3 builds on)
as `LICENSES/LGPL-3.0.txt` and `LICENSES/GPL-3.0.txt`, next to this file and our own `LICENSE`.

### Replacing the Qt libraries

The Windows and Linux downloads are an unpacked folder (PyInstaller "onedir"), not a single
self-extracting file. The Qt and PySide6 libraries are ordinary files inside it, under
`H3VR2SaveEditor/_internal/PySide6/` (for example `Qt6Core.dll` and `Qt6Widgets.dll` on Windows,
`libQt6*.so*` on Linux), so you can replace them with your own build of a compatible Qt version.
The macOS app keeps them inside `H3VR2SaveEditor.app/Contents/` and can be changed the same way,
after which the app must be re-signed ad hoc (`codesign --force --deep -s - H3VR2SaveEditor.app`).

## Other components

- [PyInstaller](https://pyinstaller.org/) builds the packages (GPLv2 with a bootloader
  exception that allows distributing the resulting programs under any license).
- Python and its standard library: PSF License.
- Google's Android platform-tools (`adb`) are never bundled. If you agree, the app downloads
  them from Google on first use; they are covered by Google's own terms.

No game art or game assets are included.
