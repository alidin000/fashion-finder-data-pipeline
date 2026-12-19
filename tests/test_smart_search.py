"""Search reads words like a shop assistant: filters from words, sizes on one scale, live counts."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from test_public_api import ApiRequester

from fashion_finder_data.schema import RetailerOffer
from fashion_finder_data.sizes import matches_size, size_labels, size_order
from fashion_finder_data.smart_query import understand
from fashion_finder_data.storage import open_database, upsert_offer
from fashion_finder_data.text_match import fits_type, item_types

NOW = datetime.now(UTC).replace(microsecond=0)


def policies(tmp_path, *shops):
    path = tmp_path / "policies.json"
    path.write_text(
        json.dumps(
            [
                {
                    "source_key": shop,
                    "approval_status": "approved",
                    "evidence_ref": f"private approval record {shop}",
                    "allow_public_listing": True,
                    "allow_image_display": False,
                    "freshness_hours": 24,
                }
                for shop in shops
            ]
        ),
        encoding="utf-8",
    )
    return path


def put(database, sku, title, price="10000", *, shop="reserved", sizes=(), was=None, **fields):
    url = (
        fields.pop("url", None)
        or f"https://www.{shop}.com/hu/hu/{fields.pop('path', 'item')}-{sku}"
    )
    upsert_offer(
        database,
        RetailerOffer(
            source_key=shop,
            source_url=url,
            canonical_url=url,
            source_product_id=sku,
            title=title,
            price_amount=Decimal(price),
            original_price_amount=Decimal(was) if was else None,
            currency="HUF",
            image_urls=list(fields.pop("images", ())),
            size_options=list(sizes),
            availability_status="in_stock",
            source_fetched_at=NOW - timedelta(hours=1),
            **fields,
        ),
    )


@pytest.mark.parametrize(
    ("typed", "query", "gender", "size"),
    [
        ("men's football shoes 42", "football shoes", "men", "42"),
        ("férfi focicipő 42-es", "focicipő", "men", "42"),
        ("női kabát M-es", "kabát", "women", "M"),
        ("football shoes for men", "football shoes", "men", None),
        ("size xl hoodie", "hoodie", None, "XL"),
        # Not sizes: a shop name, a model number, money, a lone number.
        ("H&M dress", "H&M dress", None, None),
        ("Air Max 90", "Air Max 90", None, None),
        ("kabát 35 000 Ft", "kabát 35 000 Ft", None, None),
        ("42", "42", None, None),
        # Two genders ask for nothing in particular.
        ("men's and women's coat", "coat", None, None),
    ],
)
def test_who_and_which_size_come_out_of_the_words(typed, query, gender, size):
    understood = understand(typed)
    assert (understood.query, understood.gender, understood.size) == (query, gender, size)


def test_lone_letters_and_fillers_are_never_required_words():
    assert [word for word, _ in understand("H&M dress").words] == ["dress"]
    assert [word for word, _ in understand("shoes for men").words] == ["shoes"]
    assert [word for word, _ in understand("t-shirt").words] == ["tshirt"]


@pytest.mark.parametrize(
    ("raw", "labels"),
    [
        ("EU: 40 x US: 7.5 x UK: 6.5 x CM: 25.5", ("40",)),
        ("EU 42", ("42",)),
        ("40,5", ("40.5",)),
        ("41.5 D", ("41.5",)),  # a shoe width letter
        ("75 B", ("75 B",)),  # a bra size is not size 75
        ("36_23", ("36 2/3",)),
        ("M/L", ("M", "L")),
        ("2xl", ("XXL",)),
        ("One Size", ("One size",)),
        ("W30 L32", ("W30 L32",)),
    ],
)
def test_shop_size_spellings_share_one_label(raw, labels):
    assert size_labels(raw) == labels


def test_size_matching_uses_the_common_label_and_sizes_sort_naturally():
    assert matches_size("40", ["EU: 40 x US: 7.5 x UK: 6.5 x CM: 25.5"])
    assert not matches_size("4", ["40"])
    assert matches_size("m", ["XS/S", "M/L"])
    labels = ["42", "M", "One size", "XS", "38.5", "XL", "110", "S"]
    assert sorted(labels, key=size_order) == ["XS", "S", "M", "XL", "38.5", "42", "110", "One size"]


def test_mens_football_shoes_42_finds_boots_for_men_listed_in_42_first(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    put(database, "listed-42", "Férfi stoplis focicipő", sizes=["EU: 42 x US: 8.5"])
    # The shop's name is its only category; it lists no sizes and names nobody.
    put(database, "unlisted", "Predator League FG", "9000", source_category="Focicipőbolt")
    # Only the stud type says football: firm ground.
    put(database, "studs", "Adidas Predator FG cipő", "12000", sizes=["42"])
    put(database, "womens", "Női focicipő", sizes=["42"])
    put(database, "not-42", "Férfi focicipő", sizes=["44"])
    put(database, "shorts", "Men's Football Shorts", sizes=["42"])

    with ApiRequester(path, policies(tmp_path, "reserved")) as api:
        params = {"q": "men's football shoes 42", "sort": "price-asc", "limit": "1"}
        first = page = api.get("/api/v1/search", params).json()
        shown = []
        while True:
            shown += [item["source_product_id"] for item in page["items"]]
            if not page["next_cursor"]:
                break
            page = api.get("/api/v1/search", {**params, "cursor": page["next_cursor"]}).json()

    assert first["understood"] == {
        "query": "football shoes",
        "words": ["football", "shoes"],
        "gender": "men",
        "size": "42",
        "dropped": [],
    }
    # Listed in 42 first, though dearer; then the offer whose shop lists no sizes.
    assert shown == ["listed-42", "studs", "unlisted"]
    facets = first["facets"]
    # Size chips count offers that list the size, whatever size is chosen now.
    assert facets["sizes"] == [{"value": "42", "count": 2}, {"value": "44", "count": 1}]
    # Like sizes, each person counts the offers that say they are for them.
    assert facets["genders"] == [
        {"value": "women", "count": 1},
        {"value": "men", "count": 1},
        {"value": "kids", "count": 0},
    ]


@pytest.mark.parametrize(
    ("title", "kinds"),
    [
        ("Nike Academy Total 90 futball-labda", {"gear"}),
        ("Cipőápoló Coccine NANO POLISH 75 ml", {"gear"}),  # shoe care, though it ends in "póló"
        ("Adidas Copa League kapuskesztyű", {"accessories"}),  # by the compound's last part
        ("Férfi focicipő", {"shoes"}),
        ("Cipőtáska", {"bags"}),  # a shoe bag is a bag
        ("W SALTON RELAX CROP SS", set()),  # a model name, not "sál" (scarf) with an ending
        ("Predator League FG", set()),
    ],
)
def test_what_kind_of_item_a_title_names(title, kinds):
    assert item_types(title) == kinds


def test_close_kinds_and_the_shops_own_category_still_fit():
    assert fits_type(frozenset({"jackets"}), "Steppelt puffer kabát")  # coat for "jacket"
    assert fits_type(frozenset({"coats"}), "Hosszú kardigán", "coats")  # the shop says coats
    assert not fits_type(frozenset({"dresses"}), "Steppelt puffer kabát", "jackets")
    # A brand is not a kind of item.
    assert fits_type(
        frozenset({"dresses"}), "POLO RALPH LAUREN-Sukienka", None, "Polo Ralph Lauren"
    )


def test_shoe_care_that_names_a_shoe_is_not_a_shoe():
    # It ranked second for "sneakers" on the 19 Dec catalogue copy.
    title = "Cipőápoló Coccine SNEAKERS WHITENER 75 G Fehér"
    assert not fits_type(frozenset({"shoes"}), title)
    assert not fits_type(frozenset({"shoes"}), title, "shoes")  # filed under shoes
    assert not fits_type(frozenset({"shoes"}), "Talpbetét GO SOFT GEL SHOE STOPPER")
    assert fits_type(frozenset({"shoes"}), "Férfi focicipő")


def test_football_shoes_skip_balls_and_gloves_and_the_best_match_beats_a_mens_sneaker(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    # The football shop's own name is the only category of everything it sells, so its
    # ball, shin guard and goalkeeper gloves matched "football" and "shoes" (2026-12-19).
    shop = {"shop": "focicipobolt", "source_category": "Focicipőbolt"}
    put(
        database,
        "boots",
        "Nike Mercurial Vapor 15 Academy FG/MG",
        "30000",
        url="https://focicipobolt.hu/boots",
        **shop,
    )
    put(
        database,
        "ball",
        "Nike Academy Total 90 futball-labda",
        "9000",
        url="https://focicipobolt.hu/ball",
        **shop,
    )
    put(
        database,
        "shin",
        "Nike Mercurial Lite SuperLock sípcsontvédő",
        "8000",
        url="https://focicipobolt.hu/shin",
        **shop,
    )
    put(
        database,
        "gloves",
        "Adidas Copa League kapuskesztyű",
        "7000",
        url="https://focicipobolt.hu/gloves",
        **shop,
    )
    # A sneaker that says it is for men, and matches only through the shop's name.
    put(
        database,
        "sneaker",
        "Nike Shox R4 'Iron Man'",
        "5000",
        description="Férfi",
        url="https://focicipobolt.hu/sneaker",
        **shop,
    )

    with ApiRequester(path, policies(tmp_path, "focicipobolt")) as api:
        english = api.get("/api/v1/search", {"q": "men's football shoes", "sort": "relevance"})
        hungarian = api.get("/api/v1/search", {"q": "focicipő", "sort": "relevance"})
        ball = api.get("/api/v1/search", {"q": "labda"})

    assert [item["source_product_id"] for item in english.json()["items"]] == ["boots", "sneaker"]
    assert {item["source_product_id"] for item in hungarian.json()["items"]} == {"boots", "sneaker"}
    # Asking for the ball still finds it.
    assert [item["source_product_id"] for item in ball.json()["items"]] == ["ball"]


def test_one_product_sold_as_one_page_per_size_is_one_result_with_every_size(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    page = "https://newbalance.hu/noi_leggings_new_balance_wp51235gab_kek"
    photo = ["https://newbalance.hu/picture/wp51235gab-1.jpg"]
    for size, price in (("S", "11990"), ("M", "12990"), ("L", "11990")):
        put(
            database,
            f"#pv-{size}",
            f"Női leggings New Balance WP51235GAB – kék - {size}",
            price,
            shop="newbalance",
            sizes=[size],
            url=f"{page}?size={size}",
            images=photo,
        )
    put(
        database,
        "other",
        "Női leggings New Balance WP51235GAB – fekete - M",
        "11990",
        shop="newbalance",
        sizes=["M"],
        url="https://newbalance.hu/noi_leggings_new_balance_wp51235gab_fekete?size=M",
        images=["https://newbalance.hu/picture/wp51235gab-black.jpg"],
    )
    # Retro Jeans titles stored before the reader fix were page addresses.
    put(
        database,
        "path-title",
        "/shop/amora-blouse-pink-21263?category=73",
        shop="newbalance",
        url="https://newbalance.hu/shop/amora-blouse-pink-21263?category=73",
    )

    with ApiRequester(path, policies(tmp_path, "newbalance")) as api:
        body = api.get("/api/v1/search", {"q": "leggings", "sort": "price-asc"}).json()
        in_m = api.get("/api/v1/search", {"q": "leggings", "size": "M"}).json()
        blouse = api.get("/api/v1/search", {"q": "amora"}).json()

    blue, black = body["items"]
    assert blue["title"] == "Női leggings New Balance WP51235GAB – kék"
    assert blue["size_options"] == ["S", "M", "L"]
    assert blue["source_url"] == f"{page}?size=S"  # the cheapest page stands for it
    assert black["title"] == "Női leggings New Balance WP51235GAB – fekete"
    assert body["facets"]["sizes"] == [
        {"value": "S", "count": 1},
        {"value": "M", "count": 2},
        {"value": "L", "count": 1},
    ]
    # With a size chosen, the link opens that size.
    links = {item["title"]: item["source_url"] for item in in_m["items"]}
    assert links["Női leggings New Balance WP51235GAB – kék"] == f"{page}?size=M"
    assert [item["title"] for item in blouse["items"]] == ["Amora blouse pink"]


def test_choosing_men_on_deals_puts_offers_marked_for_men_first_across_pages(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    # Most titles name nobody; before, "Men" kept them all in discount order, so the
    # page looked unchanged.
    put(database, "plain-70", "Kapucnis parkadzseki", "3000", was="10000")
    put(database, "mens-20", "Férfi steppelt kabát", "8000", was="10000")
    put(database, "unisex-30", "Unisex pulóver", "7000", was="10000")
    put(database, "womens-80", "Női ruha", "2000", was="10000")
    put(database, "plain-50", "Ingdzseki", "5000", was="10000")

    with ApiRequester(path, policies(tmp_path, "reserved")) as api:
        params = {"on_sale": "1", "sort": "discount", "gender": "men", "limit": "2"}
        first = page = api.get("/api/v1/search", params).json()
        shown = []
        while True:
            shown += [item["source_product_id"] for item in page["items"]]
            if not page["next_cursor"]:
                break
            page = api.get("/api/v1/search", {**params, "cursor": page["next_cursor"]}).json()

    # Marked for men (or unisex) first, biggest discount first; then the ones that name
    # nobody; the women's dress is gone.
    assert shown == ["unisex-30", "mens-20", "plain-70", "plain-50"]
    assert first["facets"]["genders"] == [
        {"value": "women", "count": 2},
        {"value": "men", "count": 2},
        {"value": "kids", "count": 1},
    ]


def test_when_no_offer_has_every_word_the_most_common_word_is_left_out(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    put(database, "shirt", "Blue football shirt")
    put(database, "jacket", "Red jacket")
    put(database, "dress", "Red dress")

    with ApiRequester(path, policies(tmp_path, "reserved")) as api:
        relaxed = api.get("/api/v1/search", {"q": "red football shirt"}).json()
        unknown = api.get("/api/v1/search", {"q": "red xyzzy"}).json()
        nothing = api.get("/api/v1/search", {"q": "xyzzy"}).json()
        nonsense = api.get("/api/v1/search", {"q": "xyzzy plugh"}).json()

    assert [item["source_product_id"] for item in relaxed["items"]] == ["shirt"]
    assert relaxed["understood"]["dropped"] == ["red"]
    assert relaxed["understood"]["words"] == ["football", "shirt"]
    # A word no offer has goes first; red offers are what is left.
    assert unknown["understood"]["dropped"] == ["xyzzy"]
    assert {item["source_product_id"] for item in unknown["items"]} == {"jacket", "dress"}
    # Never every word: nonsense finds nothing rather than the whole catalogue.
    assert nothing["items"] == [] and nothing["understood"]["dropped"] == []
    assert nonsense["items"] == [] and nonsense["understood"]["dropped"] == []


def test_each_filter_count_is_what_choosing_that_value_would_give(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    put(
        database,
        "m-dress",
        "Black dress",
        "10000",
        shop="mohito",
        sizes=["M"],
        colour_names=["fekete"],
    )
    put(
        database,
        "r-dress",
        "Black dress",
        "20000",
        sizes=["S", "M"],
        was="30000",
        colour_names=["fekete"],
        category="dresses",
    )
    put(
        database,
        "r-red",
        "Red dress",
        "5000",
        sizes=["L"],
        colour_names=["piros"],
        category="dresses",
    )
    put(database, "r-coat", "Black coat", "40000", sizes=["M"], category="coats")

    with ApiRequester(path, policies(tmp_path, "reserved", "mohito")) as api:
        body = api.get("/api/v1/search", {"q": "dress", "source": "reserved", "size": "M"}).json()
        cheap = api.get("/api/v1/search", {"q": "dress", "min_price": "6000"}).json()
        bad_gender = api.get("/api/v1/search", {"gender": "aliens"})
        bad_price = api.get("/api/v1/search", {"min_price": "-1"})

    assert [item["source_product_id"] for item in body["items"]] == ["r-dress"]
    facets = body["facets"]
    # The other shop still shows what it has in M.
    assert facets["sources"] == [
        {"value": "mohito", "label": "Mohito", "count": 1},
        {"value": "reserved", "label": "Reserved", "count": 1},
    ]
    assert facets["sizes"] == [
        {"value": "S", "count": 1},
        {"value": "M", "count": 1},
        {"value": "L", "count": 1},
    ]
    assert facets["categories"] == [{"value": "dresses", "count": 1}]
    assert facets["colours"] == [{"value": "black", "count": 1}]
    assert facets["on_sale"] == 1
    assert facets["price"] == {"min": "20000", "max": "20000"}
    assert [item["source_product_id"] for item in cheap["items"]] == ["m-dress", "r-dress"]
    assert bad_gender.status_code == 400 and bad_price.status_code == 400
