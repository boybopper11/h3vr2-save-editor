import os
import shutil
from pathlib import Path

import pytest

# Qt widgets in tests never open a real window.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixture_profile() -> Path:
    return FIXTURES / "Profile0"


@pytest.fixture
def profile_copy(tmp_path) -> Path:
    dst = tmp_path / "Profile0"
    shutil.copytree(FIXTURES / "Profile0", dst)
    return dst


UNOPENED_PAGE = 4


@pytest.fixture
def profile_unopened_page(tmp_path) -> Path:
    """Profile0 with 6 storage pages where page index 4 is saved as gridSize [0, 0] with no
    items, as the game wrote it in-game at Inventory Capacity 5 (pages = capacity + 1)."""
    from h3vr2save.model.profile import Profile

    dst = tmp_path / "unopened" / "Profile0"
    shutil.copytree(FIXTURES / "Profile0", dst)
    p = Profile.load(dst)
    d = p.data("Inventory")
    pages = d["InventoryPages"]
    version = pages[0].get("Version", 0)
    while len(pages) < 6:
        pages.append({"gridSize": [12, 8], "items": [], "Version": version})
    pages[UNOPENED_PAGE] = {"gridSize": [0, 0], "items": [], "Version": version}
    p.set_data("Inventory", d)
    p.write(dst)
    return dst
