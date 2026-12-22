"""A shopper's view re-reads a stale offer's page and stores what it finds."""

from __future__ import annotations

import json
import urllib.error
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from test_public_api import ApiRequester, add_offer, policy_file

from fashion_finder_data import live_check
from fashion_finder_data.catalogue.models import PriceObservation, RetailerOffer
from fashion_finder_data.live_check import Gate, recheck
from fashion_finder_data.source_policy import load_policies
from fashion_finder_data.sources import SOURCES
from fashion_finder_data.storage import open_database

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
# Older than the 13-hour re-check limit, so a shopper's view reads the page again.
CHECKED = NOW - timedelta(hours=15)
# Past the re-check limit after a check at NOW.
LATER = NOW + timedelta(hours=14)
URL = "https://www.reserved.com/hu/hu/jacket-1"


def page(price: str, *, url: str = URL, robots: str = "") -> bytes:
    product = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Black jacket 1",
        "sku": "1",
        "url": url,
        "image": "https://www.reserved.com/images/1.jpg",
        "offers": {
            "@type": "Offer",
            "price": price,
            "priceCurrency": "HUF",
            "availability": "https://schema.org/InStock",
            "url": url,
        },
    }
    meta = f'<meta name="robots" content="{robots}">' if robots else ""
    return (
        f'<html><head>{meta}<script type="application/ld+json">{json.dumps(product)}</script>'
        "</head><body></body></html>"
    ).encode()


class Shop:
    """Answers each page request from a script and counts the requests."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[str] = []

    def __call__(self, url: str):
        self.requests.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        final, body = answer if isinstance(answer, tuple) else (url, answer)
        return final, body, {"content-type": "text/html; charset=utf-8"}


class AllowAll:
    def allowed(self, _url: str) -> bool:
        return True


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def catalogue(tmp_path):
    database = open_database(tmp_path / "catalogue.sqlite3")
    policies = load_policies(policy_file(tmp_path))
    add_offer(database, "1", "14990", CHECKED)
    return database, policies


def run(catalogue, shop, *, now=NOW, gate=None, robots=None):
    database, policies = catalogue
    return recheck(
        database, 1, policies, now=now, fetch=shop, gate=gate or Gate(), robots=robots or AllowAll()
    )


def stored(database):
    return RetailerOffer.objects.using(database.alias).get(pk=1)


def test_a_stale_offer_is_read_again_and_its_new_price_is_stored_with_history(catalogue):
    database, _ = catalogue
    shop = Shop(page("12990"))

    answer = run(catalogue, shop)

    assert shop.requests == [URL]
    assert answer["result"] == "updated"
    assert Decimal(answer["previous_price"]) == 14990
    assert Decimal(answer["offer"]["price_amount"]) == 12990
    assert answer["offer"]["last_checked_at"] == NOW.isoformat()
    assert Decimal(stored(database).price_amount) == 12990
    prices = PriceObservation.objects.using(database.alias).filter(offer_id=1)
    assert sorted(Decimal(row.price_amount) for row in prices) == [12990, 14990]


def test_the_same_page_again_only_moves_the_check_time(catalogue):
    database, _ = catalogue
    later = LATER

    first = run(catalogue, Shop(page("14990")))  # stock goes from unknown to in stock
    second = run(catalogue, Shop(page("14990")), now=later)

    assert first["result"] == "updated" and "previous_price" not in first
    assert second["result"] == "unchanged" and "previous_price" not in second
    assert second["offer"]["last_checked_at"] == later.isoformat()
    assert PriceObservation.objects.using(database.alias).filter(offer_id=1).count() == 1


def test_a_recently_checked_offer_is_not_fetched(catalogue):
    shop = Shop()

    answer = run(catalogue, shop, now=CHECKED + timedelta(hours=12))

    assert answer["result"] == "fresh"
    assert shop.requests == []


def test_a_404_needs_a_second_answer_six_hours_later_before_the_offer_goes(catalogue, monkeypatch):
    database, policies = catalogue
    # Two shopper re-checks 13 hours apart do not fit in the test policy's 24-hour
    # freshness, so this test lowers the re-check limit to the gone rule's 6 hours.
    monkeypatch.setenv(live_check.AFTER_ENV, "6")
    gone = urllib.error.HTTPError(URL, 404, "Not Found", {}, None)

    first = run(catalogue, Shop(gone))
    assert first["result"] == "gone"
    assert stored(database).status == "active"  # one 404 alone never hides an offer

    later = NOW + timedelta(hours=7)
    second = run(catalogue, Shop(gone), now=later)
    assert second["result"] == "gone"
    assert stored(database).status == "unavailable"
    assert recheck(database, 1, policies, now=later, fetch=Shop(), gate=Gate()) is None


def test_a_sold_out_page_takes_the_offer_out_of_results(catalogue):
    database, _ = catalogue
    sold_out = page("14990").replace(b"InStock", b"OutOfStock")

    answer = run(catalogue, Shop(sold_out))

    assert answer == {"result": "unavailable", "offer": None}
    assert stored(database).availability_status == "out_of_stock"


def test_a_failed_read_keeps_the_offer_and_pauses_further_reads(catalogue):
    database, _ = catalogue
    clock = FakeClock()
    gate = Gate(clock)
    shop = Shop(TimeoutError("timed out"), page("12990"))

    first = run(catalogue, shop, gate=gate)
    clock.now += 60
    second = run(catalogue, shop, gate=gate)
    clock.now += live_check.FAILURE_PAUSE_SECONDS
    third = run(catalogue, shop, gate=gate)

    assert first["result"] == "failed" and Decimal(first["offer"]["price_amount"]) == 14990
    assert second["result"] == "failed" and len(shop.requests) == 2
    assert third["result"] == "updated"
    assert Decimal(stored(database).price_amount) == 12990


def test_a_page_without_the_product_is_a_failure_not_a_removal(catalogue):
    database, _ = catalogue
    wall = b"<html><head><title>Security Verification</title></head><body></body></html>"

    answer = run(catalogue, Shop(wall))

    assert answer["result"] == "failed"
    assert stored(database).status == "active"
    assert stored(database).gone_checks == 0


@pytest.mark.parametrize(
    "final",
    [
        "https://www.reserved.com/de/de/jacket-1",
        "https://static.reserved.com/hu/hu/jacket-1",
    ],
)
def test_a_page_that_lands_outside_the_hungarian_shop_is_not_stored(catalogue, final):
    database, _ = catalogue

    answer = run(catalogue, Shop((final, page("9990"))))  # the page still names the HU URL

    assert answer["result"] == "failed" and "outside" in answer["detail"]
    assert Decimal(stored(database).price_amount) == 14990


def test_a_very_large_page_is_read_from_its_head_and_json_ld(catalogue):
    database, _ = catalogue
    small = page("12990")
    head = small.split(b"</head>")[0]
    filler = b"<div>" + b"x" * (2 * 1024 * 1024) + b"</div>"
    script_at_end = head.split(b"<script")[0] + b"</head><body>" + filler
    script_at_end += b"<script" + head.split(b"<script")[1] + b"</body></html>"
    assert len(script_at_end) > live_check.SLIM_OVER_BYTES  # like Sinsay's 4.6 MB pages

    answer = run(catalogue, Shop(script_at_end))

    assert answer["result"] == "updated"
    assert Decimal(stored(database).price_amount) == 12990
    assert len(live_check.slim_page(script_at_end)) < 4096


def test_limits_answer_busy_without_touching_the_shop(catalogue):
    clock = FakeClock()
    gate = Gate(clock, gap=3.0, cap=2)
    shop = Shop()

    assert gate.enter("www.reserved.com")
    assert run(catalogue, shop, gate=gate)["result"] == "busy"  # one re-check at a time
    gate.leave(1, failed=False)
    assert run(catalogue, shop, gate=gate)["result"] == "busy"  # same shop within 3 s
    clock.now += 3
    assert gate.enter("www.other.hu")
    gate.leave(2, failed=False)
    assert run(catalogue, shop, gate=gate)["result"] == "busy"  # hourly cap of 2 reached
    assert shop.requests == []


def test_shops_that_need_a_browser_robots_rules_and_the_switch_are_respected(
    catalogue, monkeypatch
):
    shop = Shop()

    class DenyAll:
        def allowed(self, _url: str) -> bool:
            return False

    denied = run(catalogue, shop, robots=DenyAll())
    assert denied["result"] == "skipped" and "robots.txt" in denied["detail"]

    monkeypatch.setitem(SOURCES, "reserved", replace(SOURCES["reserved"], rendering="browser"))
    assert run(catalogue, shop)["result"] == "skipped"

    monkeypatch.setenv(live_check.ENABLE_ENV, "0")
    assert run(catalogue, shop)["result"] == "skipped"
    assert shop.requests == []


def test_page_opt_outs_count_only_while_politeness_is_on(catalogue, monkeypatch):
    database, _ = catalogue
    opted_out = page("12990", robots="noindex")

    assert run(catalogue, Shop(opted_out))["result"] == "skipped"
    assert Decimal(stored(database).price_amount) == 14990

    monkeypatch.setenv("FASHION_FINDER_POLITENESS", "off")
    assert run(catalogue, Shop(opted_out))["result"] == "updated"


def test_the_api_rechecks_shown_offers_only_and_health_says_so(tmp_path, monkeypatch):
    path = tmp_path / "catalogue.sqlite3"
    add_offer(open_database(path), "1", "14990", datetime.now(UTC) - timedelta(hours=15))
    shop = Shop(page("12990"))
    monkeypatch.setattr(live_check, "fetch_page", shop)
    monkeypatch.setattr(live_check, "GATE", Gate())
    monkeypatch.setattr(live_check, "_ROBOTS", AllowAll())

    with ApiRequester(path, policy_file(tmp_path)) as api:
        assert api.get("/api/v1/health").json()["live_recheck"] == "available"
        assert api.client.get("/api/v1/offers/1/recheck").status_code == 405
        assert api.client.post("/api/v1/offers/99/recheck").status_code == 404
        response = api.client.post("/api/v1/offers/1/recheck")
        assert response.status_code == 200
        assert response.json()["result"] == "updated"
        assert Decimal(api.get("/api/v1/offers/1").json()["price_amount"]) == 12990
        monkeypatch.setenv(live_check.ENABLE_ENV, "0")
        assert api.get("/api/v1/health").json()["live_recheck"] == "off"
