"""Paying for storage items (model/purchase.py) and reading prices from wiki pages (wiki.py)."""
import json
import random

import pytest

from h3vr2save import wiki
from h3vr2save.model import fields, purchase
from h3vr2save.model.inventory import NoRoomError, list_inventory, stored_ids
from h3vr2save.model.profile import Profile
from h3vr2save.model.purchase import Cost, NotEnoughError, buy_item, buy_many, plan

CAPSULE = "extref://footlong.base/PowerupCapsule_Health"


@pytest.fixture
def p(profile_copy):
    return Profile.load(profile_copy)


def _capsule(p_):
    from h3vr2save.ui.main_window import default_catalog_loader
    cat = default_catalog_loader(None)
    return cat.by_id(CAPSULE), cat


# --- Cost -----------------------------------------------------------------------------------------

def test_cost_checks_and_describes():
    assert Cost().free and Cost().describe() == "nothing"
    assert Cost(money=1250).describe() == "1,250 money"
    assert Cost(meat=50, mustard=250).describe() == "50 meat, 250 mustard"
    assert (Cost(meat=1) + Cost(meat=2, metal=3)) == Cost(meat=3, metal=3)
    for bad in (-1, True, 1.5, 2**31):
        with pytest.raises(ValueError):
            Cost(money=bad)


# --- buying one -----------------------------------------------------------------------------------

def test_buying_takes_exactly_the_cost(p):
    item, _ = _capsule(p)
    before = fields.get_economy(p)
    buy_item(p, item, Cost(meat=50, mustard=250), rng=random.Random(1))
    after = fields.get_economy(p)
    assert (after.money, after.meat, after.metal, after.mustard) == (
        before.money, before.meat - 50, before.metal, before.mustard - 250)
    assert CAPSULE in stored_ids(p)


def test_free_never_touches_economy(p):
    item, _ = _capsule(p)
    buy_item(p, item, purchase.FREE, rng=random.Random(1))
    assert p.dirty() == {"Inventory"}


def test_not_enough_changes_nothing(p):
    item, _ = _capsule(p)
    with pytest.raises(NotEnoughError, match=r"Money \(need 9,999,999, have 7,341\)"):
        buy_item(p, item, Cost(money=9_999_999))
    assert p.dirty() == set()


def test_no_room_means_no_charge(p, monkeypatch):
    item, _ = _capsule(p)

    def full(*a, **k):
        raise NoRoomError("no room")
    monkeypatch.setattr(purchase, "add_item", full)
    with pytest.raises(NoRoomError):
        buy_item(p, item, Cost(money=400))
    assert p.dirty() == set()


@pytest.mark.parametrize("odd", [True, -5, "7341", None, 2**40])
def test_unusual_saved_values_are_refused_not_rewritten(p, odd):
    item, _ = _capsule(p)
    d = p.data("Economy")
    d["Money"] = odd
    p._parsed["Economy"]["Data"] = d  # as if the file held it (set_data would refuse some)
    with pytest.raises(NotEnoughError, match="Money"):
        buy_item(p, item, Cost(money=1))
    assert p.data("Economy")["Money"] == odd and "Inventory" not in p.dirty()


def test_only_charged_fields_are_written(p):
    item, _ = _capsule(p)
    d = p.data("Economy")
    d["Metal"] = -3  # unusual, but not being charged: left exactly as it is
    p._parsed["Economy"]["Data"] = d
    buy_item(p, item, Cost(money=10), rng=random.Random(1))
    assert p.data("Economy")["Metal"] == -3
    assert p.data("Economy")["Money"] == 7341 - 10


def test_a_save_without_economy_cannot_pay(p):
    item, _ = _capsule(p)
    del p._raw["Economy"]
    assert not purchase.can_pay_from(p)
    with pytest.raises(NotEnoughError, match="no Economy file"):
        buy_item(p, item, Cost(money=1))
    buy_item(p, item, purchase.FREE, rng=random.Random(1))  # free still works
    assert "Economy" not in p.names()  # never created


# --- buying many ----------------------------------------------------------------------------------

def test_plan_buys_in_order_until_the_money_runs_out():
    a, b, c = (type("I", (), {"id": k, "name": k})() for k in "abc")
    costs = {"a": Cost(money=300), "b": Cost(money=300), "c": Cost(money=100)}
    ok, poor, total = plan({"money": 450, "meat": 0, "metal": 0, "mustard": 0}, [a, b, c],
                           lambda i: costs[i.id])
    assert [i.id for i in ok] == ["a", "c"] and [i.id for i in poor] == ["b"]
    assert total == Cost(money=400)


def test_buy_many_pays_for_what_went_in(p):
    _, cat = _capsule(p)
    from h3vr2save.model.inventory import can_add
    items = [i for i in cat.items if can_add(i) and i.kind == "capsule"][:3]  # 1x1: all fit
    p_econ = fields.get_economy(p)
    r = buy_many(p, items, lambda i: Cost(money=3000), rng=random.Random(1))
    assert len(r.added) == 2 and len(r.too_poor) == 1  # 7,341 pays for two
    assert r.paid == Cost(money=6000)
    assert fields.get_economy(p).money == p_econ.money - 6000
    assert len(list_inventory(p, cat)) >= 2


# --- wiki prices ----------------------------------------------------------------------------------

INFOBOX = """
<aside class="portable-infobox">
<section class="pi-item pi-group"><h2>Sellable</h2>
<div class="pi-item pi-data" data-source="sellable_price">
  <h3 class="pi-data-label">Price</h3><div class="pi-data-value pi-font">1,250</div></div>
</section>
<section class="pi-item pi-group"><h2>Vendable</h2>
<div class="pi-item pi-data" data-source="vendable_meat">
  <h3 class="pi-data-label">Meat</h3><div class="pi-data-value pi-font"><a href="/Meat">50</a><br></div></div>
<div class="pi-item pi-data" data-source="vendable_mustard">
  <h3 class="pi-data-label">Mustard</h3><div class="pi-data-value pi-font">250&nbsp;</div></div>
</section>
<div class="pi-item pi-data" data-source="storable_grid_size">
  <h3 class="pi-data-label">Grid Size</h3><div class="pi-data-value pi-font">1x1</div></div>
</aside>
"""


def test_prices_are_read_by_their_infobox_keys():
    assert wiki.parse_prices(INFOBOX) == wiki.Prices(1250, (50, 0, 250))  # metal missing: 0


def test_odd_or_missing_values_are_no_price():
    html = INFOBOX.replace("1,250", "about 1k").replace(">50<", ">-<").replace("250&nbsp;", "")
    assert wiki.parse_prices(html) == wiki.Prices(None, None)
    assert not wiki.parse_prices("<p>No infobox</p>").known


def _answer(html):
    return json.dumps({"parse": {"title": "Health Capsule", "text": {"*": html}}}).encode()


@pytest.fixture
def item():
    _, cat = _capsule(None)
    return cat.by_id(CAPSULE)


def test_fetch_reads_the_parse_api(item):
    urls = []

    def get(url):
        urls.append(url)
        return _answer(INFOBOX)
    assert wiki.fetch_prices(item, get) == wiki.Prices(1250, (50, 0, 250))
    assert wiki.on_wiki(urls[0]) and "action=parse" in urls[0] and "origin" not in urls[0]
    assert "page=Health+Capsule" in urls[0]


def test_missing_page_is_no_price(item):
    assert wiki.fetch_prices(item, lambda url: json.dumps(
        {"error": {"code": "missingtitle"}}).encode()) == wiki.NO_PRICES

    def not_found(url):
        raise wiki._NotFound()
    assert wiki.fetch_prices(item, not_found) == wiki.NO_PRICES


def test_unreadable_answer_is_an_error(item):
    with pytest.raises(wiki.WikiError):
        wiki.fetch_prices(item, lambda url: b"\xff not json")


def test_price_cache_keeps_answers_for_a_week(tmp_path, item):
    now = [1000.0]
    cache = wiki.PriceCache(tmp_path, clock=lambda: now[0])
    calls = []

    def get(url):
        calls.append(url)
        return _answer(INFOBOX)
    assert wiki.prices_for(item, cache, get).price == 1250
    assert wiki.prices_for(item, wiki.PriceCache(tmp_path, clock=lambda: now[0]), get).price == 1250
    assert len(calls) == 1  # the second came from prices.json
    now[0] += wiki.PRICES_FOR
    wiki.prices_for(item, cache, get)
    assert len(calls) == 2  # stale after a week


def test_errors_are_never_cached(tmp_path, item):
    cache = wiki.PriceCache(tmp_path)

    def offline(url):
        raise wiki.WikiError("cannot reach")
    with pytest.raises(wiki.WikiError):
        wiki.prices_for(item, cache, offline)
    assert cache.get(item.id) is None


def test_no_price_is_cached_too(tmp_path, item):
    cache = wiki.PriceCache(tmp_path)
    wiki.prices_for(item, cache, lambda url: json.dumps({"error": {}}).encode())
    assert cache.get(item.id) == wiki.NO_PRICES
