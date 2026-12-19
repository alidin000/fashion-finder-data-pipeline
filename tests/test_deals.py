"""Deals: the shop's crossed-out price first, then a price drop we saw ourselves."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from test_public_api import ApiRequester, policy_file

from fashion_finder_data.deals import deal_for, drop_from_history
from fashion_finder_data.schema import RetailerOffer
from fashion_finder_data.storage import open_database, upsert_offer

NOW = datetime.now(UTC).replace(microsecond=0)


def at(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def put(database, sku, price, checked, *, was=None, title=None):
    url = f"https://www.reserved.com/hu/hu/item-{sku}"
    upsert_offer(
        database,
        RetailerOffer(
            source_key="reserved",
            source_url=url,
            canonical_url=url,
            source_product_id=sku,
            title=title or f"Black jacket {sku}",
            category="jackets",
            price_amount=Decimal(price),
            original_price_amount=Decimal(was) if was else None,
            currency="HUF",
            image_urls=[],
            colour_names=["Black"],
            size_options=["M"],
            availability_status="in_stock",
            source_fetched_at=checked,
        ),
    )


@pytest.mark.parametrize(
    ("history", "expected"),
    [
        # 20 000 for weeks, cut to 15 000 two days ago: a drop from 20 000.
        ([(at(50), "20000"), (at(2), "15000")], "20000"),
        # Staged cuts: the reference is the lowest price before the latest cut.
        ([(at(40), "20000"), (at(10), "18000"), (at(1), "15000")], "18000"),
        # Raised, then "cut" back to where it was: no deal.
        ([(at(20), "10000"), (at(10), "15000"), (at(1), "10000")], None),
        # Back up after a cut: no deal.
        ([(at(20), "20000"), (at(10), "15000"), (at(1), "16000")], None),
        # The cut is older than 30 days: it is the normal price now.
        ([(at(90), "20000"), (at(31), "15000")], None),
        # Only one price seen: nothing to compare with.
        ([(at(3), "15000")], None),
        # The price in force when the 30-day window opened still counts.
        ([(at(200), "30000"), (at(1), "15000")], "30000"),
        # Only that one: a price replaced before the window opened is history.
        ([(at(200), "12000"), (at(100), "30000"), (at(1), "15000")], "30000"),
        # Two readings minutes apart disagree: a parsing difference, not a sale.
        ([(at(1.003), "21390"), (at(1), "8556")], None),
    ],
)
def test_a_tracked_drop_compares_with_the_lowest_price_of_the_30_days_before(history, expected):
    drop = drop_from_history(history, NOW)
    assert (drop.was if drop else None) == expected


def test_shop_price_wins_and_tiny_or_absurd_cuts_are_not_deals():
    row = {"id": 1, "price_amount": "9990", "original_price_amount": "14990"}
    assert deal_for(row) == {"was": "14990", "percent": 33, "basis": "shop"}
    # Rounded down, never up: 9 995 off 14 990 is 66.7 %, shown as 66.
    assert deal_for({**row, "price_amount": "4995"})["percent"] == 66
    assert deal_for({**row, "original_price_amount": "9990"}) is None
    assert deal_for({**row, "original_price_amount": "10000"}) is None  # 0.1 %
    assert deal_for({**row, "original_price_amount": "999000"}) is None  # 98 %: a slip


def test_search_shows_deals_filters_to_them_and_sorts_by_discount(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    put(database, "full", "9990", NOW - timedelta(hours=1))
    put(database, "shop", "9990", NOW - timedelta(hours=1), was="19980")  # 50 %
    put(database, "small", "18000", NOW - timedelta(hours=1), was="20000")  # 10 %
    # Our own history: 20 000 for a month, 16 000 since yesterday (20 %).
    put(database, "tracked", "20000", NOW - timedelta(days=40))
    put(database, "tracked", "16000", NOW - timedelta(hours=2))
    put(database, "tiny", "10000", NOW - timedelta(days=40))
    put(database, "tiny", "9800", NOW - timedelta(hours=2))  # 2 %: under the bar

    with ApiRequester(path, policy_file(tmp_path)) as api:
        everything = api.get("/api/v1/search", {"sort": "price-asc"}).json()["items"]
        deals = api.get("/api/v1/search", {"on_sale": "1", "sort": "discount"}).json()
        one = api.get(f"/api/v1/offers/{_id(everything, 'tracked')}").json()
        bad = api.get("/api/v1/search", {"on_sale": "yes"})

    by_sku = {item["source_product_id"]: item["deal"] for item in everything}
    assert by_sku["full"] is None and by_sku["tiny"] is None
    assert by_sku["shop"] == {"was": "19980", "percent": 50, "basis": "shop"}
    assert by_sku["tracked"]["was"] == "20000" and by_sku["tracked"]["basis"] == "tracked"
    assert [item["source_product_id"] for item in deals["items"]] == ["shop", "tracked", "small"]
    assert one["deal"]["percent"] == 20
    assert bad.status_code == 400


def test_discount_paging_does_not_repeat_or_skip_and_cursors_bind_to_on_sale(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    for number in range(7):
        put(
            database,
            f"d{number}",
            "10000",
            NOW - timedelta(hours=1),
            was=str(11000 + number * 1000),
        )
    put(database, "full", "5000", NOW - timedelta(hours=1))

    seen: list[str] = []
    with ApiRequester(path, policy_file(tmp_path)) as api:
        params = {"on_sale": "1", "sort": "discount", "limit": "3"}
        page = api.get("/api/v1/search", params).json()
        first_cursor = page["next_cursor"]
        while True:
            seen += [item["source_product_id"] for item in page["items"]]
            if not page["next_cursor"]:
                break
            page = api.get("/api/v1/search", {**params, "cursor": page["next_cursor"]}).json()
        reused = api.get(
            "/api/v1/search", {"sort": "discount", "limit": "3", "cursor": first_cursor}
        )

    assert seen == [f"d{number}" for number in range(6, -1, -1)]
    assert reused.status_code == 400


def _id(items, sku):
    return next(item["id"] for item in items if item["source_product_id"] == sku)
