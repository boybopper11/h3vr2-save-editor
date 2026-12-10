"""wiki.py: URLs, picture lookup, the stay-on-the-wiki rules and the picture cache. Nothing here
goes online (conftest's no_real_wiki)."""
import io
import json
import urllib.error
import urllib.request

import pytest

from h3vr2save import wiki
from h3vr2save.catalog import CatalogItem

PNG = b"\x89PNG\r\n\x1a\n" + b"rest"
JPEG = b"\xff\xd8\xff\xe0" + b"rest"


def _item(id="extref://footlong.base/CoachGun12g", name="Coach Gun 12ga"):
    return CatalogItem(id=id, name=name, kind="firearm", folders=[], hidden=False,
                       footprint=(3, 1), spawnable=True, storable=True, bounds_center=None)


@pytest.mark.parametrize("url,ok", [
    ("https://wiki.h3vr2.com/images/a.png", True),
    ("https://wiki.h3vr2.com:443/x", True),
    ("http://wiki.h3vr2.com/x", False),
    ("https://wiki.h3vr2.com.evil.example/x", False),
    ("https://evil.example/wiki.h3vr2.com/x", False),
    ("https://user@wiki.h3vr2.com/x", False),
    ("https://wiki.h3vr2.com:8443/x", False),
    ("file:///etc/passwd", False),
    ("https://wiki.h3vr2.com:abc/x", False),
    ("https://[::1/x", False),
])
def test_on_wiki(url, ok):
    assert wiki.on_wiki(url) is ok


def test_urls():
    it = _item(name="M1911 / A1")
    assert wiki.file_url(it, 160) == "https://wiki.h3vr2.com/Special:FilePath/CoachGun12g.png?width=160"
    assert wiki.page_url(it) == "https://wiki.h3vr2.com/M1911_/_A1"
    assert "titles=M1911+%2F+A1" in wiki.api_images_url(it)


def _answer(*pages):
    return {"query": {"pages": {str(n): p for n, p in enumerate(pages)}}}


def _page(title, url):
    return {"title": title, "imageinfo": [{"thumburl": url}]}


def test_pick_api_image_prefers_the_game_id_and_skips_logos_and_other_hosts():
    it = _item()
    data = _answer(_page("File:Wiki logo.png", "https://wiki.h3vr2.com/logo.png"),
                   _page("File:Shotguns.jpg", "https://wiki.h3vr2.com/shotguns.jpg"),
                   _page("File:CoachGun12g.png", "https://wiki.h3vr2.com/coach.png"),
                   _page("File:CoachGun12g big.png", "https://evil.example/coach.png"))
    assert wiki.pick_api_image(data, it) == "https://wiki.h3vr2.com/coach.png"
    assert wiki.pick_api_image(_answer(_page("File:Wiki logo.png", "https://wiki.h3vr2.com/l.png")), it) is None
    assert wiki.pick_api_image({"batchcomplete": ""}, it) is None
    assert wiki.pick_api_image("junk", it) is None


def test_image_kind():
    assert wiki.image_kind(PNG) == "png" and wiki.image_kind(JPEG) == "jpeg"
    assert wiki.image_kind(b"<svg xmlns='http://www.w3.org/2000/svg'/>") is None
    assert wiki.image_kind(b"<!DOCTYPE html>") is None


def _fake_get(answers: dict):
    calls = []

    def get(url):
        calls.append(url)
        for key, value in answers.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise wiki._NotFound()
    return get, calls


def test_fetch_uses_the_file_for_the_game_id_first():
    get, calls = _fake_get({"Special:FilePath/CoachGun12g.png": PNG})
    assert wiki.fetch_picture(_item(), get) == PNG
    assert len(calls) == 1


def test_fetch_falls_back_to_the_page_named_after_the_item():
    api = json.dumps(_answer(_page("File:CoachGun12g.png", "https://wiki.h3vr2.com/thumb/coach.png")))
    get, calls = _fake_get({"api.php": api.encode(), "thumb/coach.png": JPEG})
    assert wiki.fetch_picture(_item(), get) == JPEG
    assert len(calls) == 3


def test_fetch_file_that_is_not_a_picture_falls_back():
    get, _ = _fake_get({"Special:FilePath": b"<html>", "api.php": b'{"batchcomplete": ""}'})
    assert wiki.fetch_picture(_item(), get) is None


def test_fetch_no_picture_anywhere_is_none():
    get, _ = _fake_get({"api.php": b'{"batchcomplete": ""}'})
    assert wiki.fetch_picture(_item(), get) is None


def test_fetch_treats_a_thumb_that_is_not_png_or_jpeg_as_no_picture():
    """Not an outage: it is cached as a miss instead of counting toward the stop."""
    api = json.dumps(_answer(_page("File:CoachGun12g.svg", "https://wiki.h3vr2.com/thumb/coach.svg")))
    get, _ = _fake_get({"api.php": api.encode(), "thumb/coach.svg": b"<svg/>"})
    assert wiki.fetch_picture(_item(), get) is None


def test_fetch_offline_raises_instead_of_saying_no_picture():
    get, _ = _fake_get({"Special:FilePath": wiki.WikiError("cannot reach wiki.h3vr2.com")})
    with pytest.raises(wiki.WikiError):
        wiki.fetch_picture(_item(), get)
    with pytest.raises(wiki.WikiError):
        wiki.fetch_picture(_item())  # the default request is offline in tests


def test_unreadable_api_answer_is_an_error():
    get, _ = _fake_get({"api.php": b"\xff not json"})
    with pytest.raises(wiki.WikiError, match="cannot be read"):
        wiki.fetch_picture(_item(), get)


def test_redirect_off_the_wiki_is_refused_before_it_is_followed():
    handler = wiki._StayOnWiki()
    req = urllib.request.Request("https://wiki.h3vr2.com/Special:FilePath/x.png")
    with pytest.raises(wiki.WikiError, match="redirected off"):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/x.png")
    nxt = handler.redirect_request(req, None, 302, "Found", {}, "https://wiki.h3vr2.com/images/x.png")
    assert nxt.full_url == "https://wiki.h3vr2.com/images/x.png"


class _Resp:
    def __init__(self, data, url="https://wiki.h3vr2.com/images/x.png"):
        self._data, self._url = io.BytesIO(data), url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self._data.read(n)

    def geturl(self):
        return self._url


class _Opener:
    def __init__(self, result):
        self.result, self.requests = result, []

    def open(self, req, timeout=None):
        self.requests.append((req, timeout))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_http_get_sends_a_plain_user_agent_and_caps_the_size(monkeypatch):
    op = _Opener(_Resp(PNG))
    monkeypatch.setattr(wiki, "_opener", op)
    assert wiki._real_http_get("https://wiki.h3vr2.com/images/x.png") == PNG
    req, timeout = op.requests[0]
    assert req.get_header("User-agent").startswith("H3VR2SaveEditor/") and timeout == wiki.TIMEOUT
    monkeypatch.setattr(wiki, "_opener", _Opener(_Resp(b"x" * (wiki.MAX_BYTES + 1))))
    with pytest.raises(wiki.WikiError, match="too large"):
        wiki._real_http_get("https://wiki.h3vr2.com/images/x.png")


def test_http_get_errors(monkeypatch):
    url = "https://wiki.h3vr2.com/images/x.png"
    monkeypatch.setattr(wiki, "_opener", _Opener(urllib.error.HTTPError(url, 404, "nf", {}, None)))
    with pytest.raises(wiki._NotFound):
        wiki._real_http_get(url)
    monkeypatch.setattr(wiki, "_opener", _Opener(urllib.error.HTTPError(url, 503, "busy", {}, None)))
    with pytest.raises(wiki.WikiError, match="503"):
        wiki._real_http_get(url)
    monkeypatch.setattr(wiki, "_opener", _Opener(urllib.error.URLError("offline")))
    with pytest.raises(wiki.WikiError, match="cannot reach"):
        wiki._real_http_get(url)
    monkeypatch.setattr(wiki, "_opener", _Opener(_Resp(PNG, url="https://evil.example/x.png")))
    with pytest.raises(wiki.WikiError, match="redirected off"):
        wiki._real_http_get(url)


def test_http_get_never_opens_another_host(monkeypatch):
    op = _Opener(_Resp(PNG))
    monkeypatch.setattr(wiki, "_opener", op)
    with pytest.raises(wiki.WikiError):
        wiki._real_http_get("https://evil.example/x.png")
    assert op.requests == []


def test_cache_keeps_pictures_and_remembered_misses(tmp_path):
    now = [1000.0]
    c = wiki.PictureCache(tmp_path / "wiki", clock=lambda: now[0])
    assert c.get("extref://a/B") is None
    c.put("extref://a/B", PNG)
    c.put("extref://a/None", None)
    again = wiki.PictureCache(tmp_path / "wiki", clock=lambda: now[0])
    assert again.get("extref://a/B").data == PNG
    assert again.get("extref://a/None").data is None
    now[0] += wiki.MISSING_FOR + 1
    assert again.get("extref://a/None") is None  # asked again after a week
    names = {p.name for p in (tmp_path / "wiki").iterdir()}
    assert "missing.json" in names
    assert not any("extref" in n or "/" in n for n in names)  # files are named by a hash


def test_cache_ignores_a_file_that_is_not_a_picture(tmp_path):
    c = wiki.PictureCache(tmp_path)
    c.put("x", PNG)
    c._file("x").write_bytes(b"<svg/>")
    assert c.get("x") is None


def test_cache_tolerates_a_broken_missing_list(tmp_path):
    (tmp_path / "missing.json").write_text("not json", encoding="utf-8")
    assert wiki.PictureCache(tmp_path).get("x") is None
