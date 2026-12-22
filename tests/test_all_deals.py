"""All deals: discounts from every kind of shop, by type, while the search stays fashion."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from test_public_api import ApiRequester

from fashion_finder_data.departments import department_for
from fashion_finder_data.image_index import image_skip_reason
from fashion_finder_data.schema import RetailerOffer
from fashion_finder_data.source_policy import load_policies
from fashion_finder_data.sources import _source
from fashion_finder_data.storage import offer_rows, open_database, upsert_offer

NOW = datetime.now(UTC).replace(microsecond=0)
URLS = {
    "reserved": "https://www.reserved.com/hu/hu/{}",
    "ikea": "https://www.ikea.com/hu/hu/p/{}/",
    "emag": "https://www.emag.hu/{}/pd/X1/",
}


def policies(tmp_path):
    path = tmp_path / "policies.json"
    path.write_text(
        json.dumps(
            [
                {
                    "source_key": key,
                    "approval_status": "approved",
                    "evidence_ref": "test",
                    "allow_public_listing": True,
                    "allow_image_display": True,
                    "allow_image_processing": True,
                    "freshness_hours": 24,
                }
                for key in URLS
            ]
        ),
        encoding="utf-8",
    )
    return path


def put(database, source, sku, title, price, *, was=None, category=None, shop_category=None):
    url = URLS[source].format(sku)
    upsert_offer(
        database,
        RetailerOffer(
            source_key=source,
            source_url=url,
            canonical_url=url,
            source_product_id=sku,
            title=title,
            category=category,
            source_category=shop_category,
            price_amount=Decimal(price),
            original_price_amount=Decimal(was) if was else None,
            currency="HUF",
            image_urls=[f"https://img.example.hu/{sku}.jpg"],
            colour_names=[],
            size_options=[],
            availability_status="in_stock",
            source_fetched_at=NOW - timedelta(hours=1),
        ),
    )


@pytest.fixture
def shops(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    put(database, "reserved", "jacket", "Fekete dzseki", "10000", was="20000", category="jackets")
    put(database, "reserved", "coat", "Gyapjúkabát", "30000", category="coats")  # full price
    put(database, "ikea", "lamp", "HEKTAR lámpa", "4000", was="10000")  # 60 %
    put(
        database,
        "emag",
        "phone",
        "Samsung Galaxy A15, 128GB",
        "75000",
        was="100000",
        shop_category="Mobiltelefonok",
    )  # 25 %
    put(database, "emag", "tee", "Férfi póló", "7000", was="10000", category="tops")  # 30 %
    put(database, "emag", "art", "Vermeer, vászonkép", "18990", shop_category="Festmények")
    return path, policies(tmp_path)


def ids(response):
    return [item["source_product_id"] for item in response["items"]]


def test_all_deals_lists_every_kind_of_shop_by_discount_with_type_counts(shops):
    with ApiRequester(*shops) as api:
        everything = api.get("/api/v1/all-deals").json()
        tech = api.get("/api/v1/all-deals", {"type": "electronics"}).json()
        big = api.get("/api/v1/all-deals", {"min_discount": "40"}).json()
        lamp = api.get("/api/v1/all-deals", {"q": "lampa"}).json()
        cheap = api.get("/api/v1/all-deals", {"sort": "price-asc", "max_price": "9000"}).json()

    assert ids(everything) == ["lamp", "jacket", "tee", "phone"]
    assert {item["source_product_id"]: item["type"] for item in everything["items"]} == {
        "lamp": "home",
        "jacket": "fashion",
        "tee": "fashion",
        "phone": "electronics",
    }
    assert everything["items"][0]["type_label"] == "Home & garden"
    assert everything["items"][0]["deal"] == {"was": "10000", "percent": 60, "basis": "shop"}
    facets = everything["facets"]
    assert facets["total"] == 4
    assert {t["key"]: t["count"] for t in facets["types"]} == {
        "fashion": 2,
        "electronics": 1,
        "home": 1,
    }
    assert facets["discounts"] == [
        {"min": 20, "count": 4},
        {"min": 40, "count": 2},
        {"min": 60, "count": 1},
    ]
    assert {s["key"]: s["count"] for s in facets["shops"]} == {"emag": 2, "reserved": 1, "ikea": 1}

    # Choosing a type keeps the other types' counts, so the shopper can switch.
    assert ids(tech) == ["phone"]
    assert {t["key"]: t["count"] for t in tech["facets"]["types"]}["fashion"] == 2
    assert {s["key"]: s["count"] for s in tech["facets"]["shops"]} == {"emag": 1}
    assert ids(big) == ["lamp", "jacket"]
    assert big["facets"]["discounts"][0] == {"min": 20, "count": 4}
    assert ids(lamp) == ["lamp"]
    assert ids(cheap) == ["lamp", "tee"]


def test_the_search_the_shop_list_and_photo_search_stay_fashion(shops):
    path, policy_path = shops
    with ApiRequester(path, policy_path) as api:
        search = api.get("/api/v1/search", {"sort": "price-asc"}).json()
        deals = api.get("/api/v1/search", {"on_sale": "1"}).json()
        listed = api.get("/api/v1/shops").json()["shops"]
        rows = {row["source_product_id"]: row for row in offer_rows(api.database)}

    assert sorted(ids(search)) == ["coat", "jacket", "tee"]
    assert sorted(ids(deals)) == ["jacket", "tee"]
    # eMAG is listed for its clothing only; IKEA sells no clothing.
    assert {shop["key"]: shop["offers"] for shop in listed} == {"emag": 1, "reserved": 2}
    loaded = load_policies(policy_path)
    for sku, indexed in (("lamp", False), ("tee", True)):
        row = rows[sku]
        reason = image_skip_reason(row, json.loads(row["image_urls"])[0], loaded, NOW)
        assert (reason is None) is indexed


def test_all_deals_pages_without_repeats_and_rejects_bad_filters(shops):
    seen: list[str] = []
    with ApiRequester(*shops) as api:
        page = api.get("/api/v1/all-deals", {"limit": "1"}).json()
        first = page["next_cursor"]
        while True:
            seen += ids(page)
            assert page["facets"] is None or len(seen) == 1
            if not page["next_cursor"]:
                break
            page = api.get("/api/v1/all-deals", {"limit": "1", "cursor": page["next_cursor"]})
            page = page.json()
        other_filters = api.get("/api/v1/all-deals", {"type": "home", "cursor": first})
        bad = [
            api.get("/api/v1/all-deals", params).status_code
            for params in (
                {"type": "cars"},
                {"min_discount": "95"},
                {"min_discount": "-5"},
                {"min_discount": "half"},
                {"sort": "recent"},
                {"limit": "0"},
                {"max_price": "NaN"},
            )
        ]

    assert seen == ["lamp", "jacket", "tee", "phone"]
    assert other_filters.status_code == 400
    assert bad == [400] * 7


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"category": "bags", "title": "Laptop táska"}, "fashion"),
        ({"source_category": "Festmények Képáruház", "title": "Juan Gris, vászonkép"}, "home"),
        ({"title": "Xiaomi robotporszívó"}, "electronics"),
        ({"title": "Magnézium tabletta, 60 db"}, "beauty"),
        ({"title": "Kutyaágy, 80 cm"}, "pets"),
        ({"title": "Bőr autósülés-huzat"}, "other"),  # bőr (leather) is not bor (wine)
        ({"title": "Játékkonzol, 1 TB"}, "electronics"),
        ({"title": "LEGO City rendőrautó"}, "toys"),
        # Tchibo files nothing: its clothing is fashion by the title, the rest is not.
        ({"title": "Női termoleggings, sötétkék"}, "fashion"),
        ({"title": "Női puha melltartó, csipkés"}, "fashion"),
        ({"title": "4 kerek tányéralátét, zöld"}, "home"),
        # A laptop line named "...book" is not a book (Notebook.hu, 2026-12-22).
        ({"source_category": "HP EliteBook sorozat", "title": "HP 200 G2i 16"}, "electronics"),
        ({"title": "Apple MacBook Air 13, M5"}, "electronics"),
        ({"title": "Az aromaterápia bibliája - könyv"}, "books"),
        # "kontroller" ends in "roller" (scooter); HangszerPláza, 2026-12-22.
        ({"title": "Pioneer DDJ-400 DJ kontroller"}, "electronics"),
        ({"title": "Gyerek roller, összecsukható"}, "sport"),
        # "Kiegészítő" (accessory) alone is not fashion; a named garment or a fashion
        # word beside it is (Kifli and GymBeam samples, 2026-12-22).
        ({"source_category": "Kiegészítők", "title": "Csuklóbandázs - GymBeam"}, "other"),
        (
            {
                "source_category": "Cumisüvegek, kiegészítő termékek",
                "title": "LIVSANE Fültisztító pálcika 200x",
            },
            "toys",  # filed with baby bottles (cumisüveg)
        ),
        ({"source_category": "Kiegészítők", "title": "Kötött sál, szürke"}, "fashion"),
        ({"source_category": "Női kiegészítők", "title": "Hajcsat, arany"}, "fashion"),
    ],
)
def test_a_marketplace_offer_is_typed_from_its_category_and_title(row, expected):
    assert department_for(row, "mixed") == expected


def test_a_shop_sells_one_department_unless_it_is_a_marketplace():
    assert department_for({"title": "Kutyaágy"}, "home") == "home"
    with pytest.raises(ValueError, match="department"):
        _source("cars", {"host": "auto.hu", "department": "cars"})
