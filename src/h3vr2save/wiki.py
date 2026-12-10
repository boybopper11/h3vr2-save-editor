"""Item pictures (for the Wiki tab) and item prices (for paying in the Storage tab) from the
H3VR2 Wiki (wiki.h3vr2.com).

Only used once the user turns the wiki on. Nothing is sent but the item's game id or name (in
the URL). A picture is looked up two ways:

1. Special:FilePath/<last part of the game id>.png, the wiki's own file for that id;
2. the MediaWiki API: the pictures on the wiki page named after the item.

Every request and every redirect must stay on https://wiki.h3vr2.com, the answer is capped in
size, and only PNG or JPEG bytes are kept (checked by their first bytes, never by what the server
says). Pictures are cached on disk by a hash of the item id; "no picture" is remembered for a
while, but only when both lookups said so (a timeout or being offline is never cached).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

from . import __version__
from .catalog import CatalogItem

WIKI_HOST = "wiki.h3vr2.com"
WIKI = f"https://{WIKI_HOST}"
USER_AGENT = f"H3VR2SaveEditor/{__version__} (desktop save editor)"
WIDTH = 320  # one size is fetched; the grid scales it down
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 10
MISSING_FOR = 7 * 24 * 3600  # how long "the wiki has no picture" is remembered

_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"


class WikiError(Exception):
    """The wiki could not be reached or answered with something unusable (not cached)."""


class _NotFound(Exception):
    pass


def _last_segment(ref_id: str) -> str:
    return ref_id.rstrip("/").rsplit("/", 1)[-1]


def on_wiki(url: str) -> bool:
    """True only for https URLs on the wiki's own host (no other host, port or user part)."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:  # a malformed port or address
        return False
    return (u.scheme == "https" and u.hostname == WIKI_HOST and port in (None, 443)
            and u.username is None)


def page_url(item: CatalogItem) -> str:
    """The wiki page named after the item (opened in the user's browser)."""
    return f"{WIKI}/" + urllib.parse.quote(item.name.replace(" ", "_"), safe="/")


def file_url(item: CatalogItem, width: int = WIDTH) -> str:
    return (f"{WIKI}/Special:FilePath/" + urllib.parse.quote(_last_segment(item.id) + ".png")
            + f"?width={width}")


def api_images_url(item: CatalogItem, width: int = WIDTH) -> str:
    q = urllib.parse.urlencode({
        "action": "query", "titles": item.name, "redirects": 1, "generator": "images",
        "gimlimit": 5, "prop": "imageinfo", "iiprop": "url", "iiurlwidth": width,
        "format": "json"})
    return f"{WIKI}/api.php?{q}"


def pick_api_image(data, item: CatalogItem) -> str | None:
    """The best picture URL from an API answer: skips logos and icons, prefers a file named
    after the item's game id. None when there is none."""
    pages = data.get("query", {}).get("pages", {}) if isinstance(data, dict) else {}
    found: list[tuple[bool, str]] = []
    key = _last_segment(item.id).casefold().replace("_", " ")
    for pg in pages.values() if isinstance(pages, dict) else []:
        if not isinstance(pg, dict):
            continue
        title = str(pg.get("title", ""))
        info = pg.get("imageinfo")
        if not isinstance(info, list) or not info or not isinstance(info[0], dict):
            continue
        if any(w in title.casefold() for w in ("logo", "icon")):
            continue
        url = info[0].get("thumburl") or info[0].get("url")
        if isinstance(url, str) and on_wiki(url):
            found.append((key in title.casefold().replace("_", " "), url))
    found.sort(key=lambda f: not f[0])  # a match on the game id first; stable otherwise
    return found[0][1] if found else None


def image_kind(data: bytes) -> str | None:
    """"png" or "jpeg" from the first bytes, else None (SVG, HTML, anything else)."""
    if data.startswith(_PNG):
        return "png"
    if data.startswith(_JPEG):
        return "jpeg"
    return None


class _StayOnWiki(urllib.request.HTTPRedirectHandler):
    """Refuses a redirect to anywhere but the wiki, before it is followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not on_wiki(newurl):
            raise WikiError(f"the wiki redirected off {WIKI_HOST}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_StayOnWiki())


def http_get(url: str) -> bytes:
    """GET a wiki URL: at most MAX_BYTES, redirects only within the wiki. Raises _NotFound for a
    404 and WikiError for anything else that fails."""
    if not on_wiki(url):
        raise WikiError(f"not a {WIKI_HOST} address")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with _opener.open(req, timeout=TIMEOUT) as resp:
            if not on_wiki(resp.geturl()):
                raise WikiError(f"the wiki redirected off {WIKI_HOST}")
            data = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise _NotFound() from None
        raise WikiError(f"the wiki answered {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise WikiError(f"cannot reach {WIKI_HOST} ({e})") from None
    if len(data) > MAX_BYTES:
        raise WikiError("the wiki's answer is too large")
    return data


def fetch_picture(item: CatalogItem, get: Callable[[str], bytes] | None = None) -> bytes | None:
    """PNG or JPEG bytes of the item's picture, or None when the wiki has none (or only has
    it in another format, such as SVG or GIF). Raises WikiError when the wiki cannot be reached
    or its answer cannot be read."""
    get = get or http_get  # looked up per call, so tests can replace http_get
    try:
        data = get(file_url(item))
        if image_kind(data):
            return data
    except _NotFound:
        pass
    try:
        answer = json.loads(get(api_images_url(item)).decode("utf-8"))
    except _NotFound:
        return None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise WikiError("the wiki's answer cannot be read") from None
    url = pick_api_image(answer, item)
    if url is None:
        return None
    try:
        data = get(url)
    except _NotFound:
        return None
    return data if image_kind(data) else None  # another format: treated as no picture


@dataclass
class Cached:
    data: bytes | None  # None: the wiki has no picture for it (remembered for MISSING_FOR)


class PictureCache:
    """Pictures on disk, one file per item (named by a hash of its id), plus missing.json for
    items the wiki has no picture for."""

    def __init__(self, folder: Path, clock: Callable[[], float] = time.time):
        self.folder = Path(folder)
        self._clock = clock
        self._missing: dict[str, float] | None = None
        self._lock = threading.Lock()  # pictures are fetched on several worker threads

    def _file(self, item_id: str) -> Path:
        return self.folder / (hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:32] + ".img")

    def _missing_map(self) -> dict[str, float]:
        if self._missing is None:
            try:
                d = json.loads((self.folder / "missing.json").read_text(encoding="utf-8"))
                self._missing = {k: float(v) for k, v in d.items()} if isinstance(d, dict) else {}
            except (OSError, ValueError, TypeError):
                self._missing = {}
        return self._missing

    def get(self, item_id: str) -> Cached | None:
        """Cached(bytes), Cached(None) for a remembered miss, or None when not cached."""
        try:
            data = self._file(item_id).read_bytes()
            if image_kind(data):
                return Cached(data)
        except OSError:
            pass
        with self._lock:
            when = self._missing_map().get(item_id)
        if when is not None and self._clock() - when < MISSING_FOR:
            return Cached(None)
        return None

    def put(self, item_id: str, data: bytes | None) -> None:
        """Store a picture, or remember that the wiki has none. Errors writing are ignored: the
        cache only saves downloads."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if data is not None:
                self._file(item_id).write_bytes(data)
                return
            with self._lock:
                m = self._missing_map()
                m[item_id] = self._clock()
                (self.folder / "missing.json").write_text(json.dumps(m), encoding="utf-8")
        except OSError:
            pass


# --- prices ---------------------------------------------------------------------------------------
# Only used for paying for items in the Storage tab, and only once the wiki is turned on in
# Settings. The item's wiki page is read through the MediaWiki API (action=parse) and its infobox
# values are picked out by their data-source keys. "Sellable" is the money price the wiki lists
# under Sellable (what the wiki says the item sells for); "Vendable" is the VendO cost in meat,
# metal and mustard.

PRICES_FOR = 7 * 24 * 3600  # prices (and "no price") are fetched again after a week
_PRICE_KEYS = ("sellable_price", "vendable_meat", "vendable_metal", "vendable_mustard")
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
         "track", "wbr"}


@dataclass(frozen=True)
class Prices:
    price: int | None  # money (the wiki's Sellable price), None when the wiki has none
    vend: tuple[int, int, int] | None  # meat, metal, mustard; None when the wiki has none

    @property
    def known(self) -> bool:
        return self.price is not None or self.vend is not None


NO_PRICES = Prices(None, None)


def api_parse_url(item: CatalogItem) -> str:
    q = urllib.parse.urlencode({"action": "parse", "page": item.name, "redirects": 1,
                                "prop": "text", "format": "json"})
    return f"{WIKI}/api.php?{q}"


class _Infobox(HTMLParser):
    """Collects the text of each portable-infobox value, by its data-source key."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values: dict[str, str] = {}
        self._source: str | None = None
        self._depth = 0  # open tags inside the value being read; 0 when not reading one
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self._depth:
            if tag not in _VOID:
                self._depth += 1
            return
        if a.get("data-source"):
            self._source = a["data-source"]
        elif self._source and "pi-data-value" in (a.get("class") or "").split() \
                and tag not in _VOID:
            self._depth, self._text = 1, []

    def handle_endtag(self, tag):
        if not self._depth:
            return
        self._depth -= 1
        if not self._depth:
            self.values.setdefault(self._source, "".join(self._text).strip())
            self._source = None

    def handle_data(self, data):
        if self._depth:
            self._text.append(data)


def _number(text: str | None) -> int | None:
    """A whole number written like "1,250", or None for anything else."""
    if text is None:
        return None
    t = text.replace(",", "").replace("\xa0", "").strip()
    if not t.isdigit() or not t.isascii():
        return None
    return min(int(t), 2**31 - 1)


def parse_prices(html: str) -> Prices:
    box = _Infobox()
    box.feed(html)
    box.close()
    got = {k: _number(box.values.get(k)) for k in _PRICE_KEYS}
    vend = [got["vendable_meat"], got["vendable_metal"], got["vendable_mustard"]]
    return Prices(got["sellable_price"],
                  None if all(v is None for v in vend) else tuple(v or 0 for v in vend))


def fetch_prices(item: CatalogItem, get: Callable[[str], bytes] | None = None) -> Prices:
    """The item's prices from its wiki page; NO_PRICES when there is no such page or it lists
    none. Raises WikiError when the wiki cannot be reached or its answer cannot be read."""
    get = get or http_get
    try:
        answer = json.loads(get(api_parse_url(item)).decode("utf-8"))
    except _NotFound:
        return NO_PRICES
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise WikiError("the wiki's answer cannot be read") from None
    if not isinstance(answer, dict) or "error" in answer:  # e.g. missingtitle: no such page
        return NO_PRICES
    html = answer.get("parse", {}).get("text", {}).get("*") if isinstance(
        answer.get("parse"), dict) else None
    if not isinstance(html, str):
        return NO_PRICES
    return parse_prices(html)


class PriceCache:
    """prices.json in the wiki cache folder: item id -> [when, price, vend]."""

    def __init__(self, folder: Path, clock: Callable[[], float] = time.time):
        self.path = Path(folder) / "prices.json"
        self._clock = clock
        self._lock = threading.Lock()
        self._map: dict | None = None

    def _load(self) -> dict:
        if self._map is None:
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self._map = d if isinstance(d, dict) else {}
            except (OSError, ValueError):
                self._map = {}
        return self._map

    def get(self, item_id: str) -> Prices | None:
        """The cached prices, or None when not cached (or cached over a week ago)."""
        with self._lock:
            e = self._load().get(item_id)
        try:
            when, price, vend = e
            if self._clock() - float(when) >= PRICES_FOR:
                return None
            return Prices(price if isinstance(price, int) else None,
                          tuple(vend) if isinstance(vend, list) and len(vend) == 3
                          and all(isinstance(v, int) for v in vend) else None)
        except (TypeError, ValueError):
            return None

    def put(self, item_id: str, prices: Prices) -> None:
        """Remember prices (errors writing are ignored: the cache only saves downloads)."""
        with self._lock:
            m = self._load()
            m[item_id] = [self._clock(), prices.price, list(prices.vend) if prices.vend else None]
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(m), encoding="utf-8")
            except OSError:
                pass


def prices_for(item: CatalogItem, cache: PriceCache,
               get: Callable[[str], bytes] | None = None) -> Prices:
    """Cached prices, or fetched ones (then cached). A WikiError is raised, never cached."""
    hit = cache.get(item.id)
    if hit is not None:
        return hit
    found = fetch_prices(item, get)
    cache.put(item.id, found)
    return found
