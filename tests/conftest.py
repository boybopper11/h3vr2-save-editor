import os
import shutil
from pathlib import Path

import pytest

# Qt widgets in tests never open a real window.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FIXTURES = Path(__file__).parent / "fixtures"


class RecordingSound:
    """Stands in for audio in every test: remembers what would have played."""

    def __init__(self):
        self.played, self.music_calls = [], []

    def play(self, name, volume):
        self.played.append(name)

    def music(self, on, volume):
        self.music_calls.append((on, volume))


@pytest.fixture(autouse=True)
def sounds():
    """No test touches an audio device; the sound settings go back to their defaults after."""
    from h3vr2save.ui import sound
    rec = RecordingSound()
    sound.set_backend(rec)
    sound.configure(effects=True, music=False, volume=60)
    sound._last_hover = 0.0  # a hover in the test before must not swallow this test's first one
    yield rec
    sound.set_backend(None)
    sound.configure(effects=True, music=False, volume=60)


@pytest.fixture(autouse=True)
def isolate_frameport(tmp_path, monkeypatch):
    """Tests never read the developer's real FramePort folder or probe USB/hotspot interfaces."""
    monkeypatch.setenv("FRAMEPORT_HOME", str(tmp_path / "no-frameport"))
    monkeypatch.setattr("h3vr2save.devices.frame.local_ipv4s", lambda: set())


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


@pytest.fixture(autouse=True)
def no_real_wiki(tmp_path_factory, monkeypatch):
    """Tests never go online or touch the real picture cache: a wiki request fails as if offline
    (unless a test supplies its own fake), and the cache is an empty temp folder."""
    from h3vr2save import wiki

    def offline(url):
        raise wiki.WikiError("tests never go online")

    class NoOpener:
        def open(self, *a, **k):
            raise AssertionError("a test tried to reach the real wiki")
    monkeypatch.setattr(wiki, "_real_http_get", wiki.http_get, raising=False)  # for its own tests
    monkeypatch.setattr(wiki, "http_get", offline)
    monkeypatch.setattr(wiki, "_opener", NoOpener())
    cache = tmp_path_factory.mktemp("wiki-cache")
    monkeypatch.setattr("h3vr2save.ui.wiki_tab.wiki_cache_dir", lambda: cache)


@pytest.fixture(autouse=True)
def no_real_venture(tmp_path_factory, monkeypatch):
    """Tests never look in this computer's real Venture folder: its data root is an empty temp
    folder unless a test points VENTURE_DATA_DIR elsewhere."""
    monkeypatch.setenv("VENTURE_DATA_DIR", str(tmp_path_factory.mktemp("no-venture")))
    monkeypatch.delenv("QUESTPORT_DATA_DIR", raising=False)
