"""A product page's regular ("was") price is read where the shop states it, never borrowed.

The fixtures are trimmed copies of real product pages saved on 2026-12-19: the
JSON-LD and OpenGraph meta as published, and only the fields of the payload that
states the regular price.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from scrapy.http import HtmlResponse, Request

from fashion_finder_data.collectors import extract_records
from fashion_finder_data.schema import normalize
from fashion_finder_data.sources import SOURCES
from fashion_finder_data.structured_data import devalue, extract

PAGES = Path(__file__).parent / "fixtures" / "pages"

NEWBALANCE = "https://newbalance.hu/noi_futocipo_new_balance_fresh_foam_evoz_v4_wevozru4_feher"
GEOX = "https://www.geox.com/en-HU/ankle_boots_with_laces-black-iridea_woman-D16HRF00043C9999.html"
JDSPORTS = "https://www.jdsports.hu/tornacipok/55-reebok-club-c-85"
SPORTANO = (
    "https://sportano.hu/p/966079/noi-cipok-nike-initiator-phantom-light-bone-sail-mink-brown"
)
SPORTANO_P2 = "https://sportano.hu/p/930402/noi-cipok-nike-initiator-summit-white-spruce-aura-steam"
BONPRIX = "https://www.bonprix.hu/harisnyanadrag-fonott-mintaval-70-den/p-3994476460/966222/"
SPORTSDIRECT = (
    "https://www.sportsdirect.hu/adidas-mens-bos-blank-cotton-short-sleeve-t-shirt-336973"
)
MOUNTEX = "https://mountex.hu/termek/10319639/the-north-face-w-hedgehog-mid-goretex"
MOUNTEX_P1 = "https://mountex.hu/termek/10318930/salomon-brilliant-pant-sinadrag"
TCHIBO = "https://www.tchibo.hu/products/148118932564/termokabat?article_id=196858312206"
TCHIBO_P2 = (
    "https://www.tchibo.hu/products/198930319238/si-es-snowboardnadrag?article_id=193593613690"
)
TAKKO = "https://www.takko.com/hu-hu/nadrag/24374300001-103.html"


def page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


def prices(text: str, url: str, source: str) -> list[tuple[str | None, str | None]]:
    result = extract(text, url, SOURCES[source])
    return [(product["price"], product["original_price"]) for product in result.products]


@pytest.mark.parametrize(
    ("name", "url", "source", "price", "regular"),
    [
        # Generic: OpenGraph product:sale_price:amount beside product:price:amount.
        ("deal-newbalance.html", NEWBALANCE, "newbalance", "29990", "55990"),
        # Generic: the GA4 view_item event names the discount (41151.1 + 10938.9).
        ("deal-geox.html", GEOX, "geox", "41151.10", "52090.0"),
        # Configured script_pattern; an earlier NB_METRIC_DATA = false is skipped.
        ("deal-jdsports.html", JDSPORTS, "jdsports", "17990.00", "32990.00"),
        # Configured script_pattern into Magento's price_info.
        ("deal-sportano-p1.html", SPORTANO, "sportano", "26410", "32575"),
        # Configured script id holding JSON.
        ("deal-bonprix.html", BONPRIX, "bonprix", "2699", "5799"),
        # Configured attribute holding JSON, one statement per size SKU.
        ("deal-sportsdirect.html", SPORTSDIRECT, "sportsdirect", "2700.0", "13500.0"),
        # Configured Nuxt 3 devalue payload, matched by variant SKU.
        ("deal-mountex-p2.html", MOUNTEX, "mountex", "44900", "59990.00"),
        # Configured Nuxt 3 devalue payload in fillér (minor_units = 2).
        ("deal-tchibo-p1.html", TCHIBO, "tchibo", "17995.00", "31995.00"),
        # Configured single-value attribute, tied to the variant by sku_attribute.
        ("deal-takko.html", TAKKO, "takko", "5995", "8995.0"),
    ],
)
def test_shops_state_the_regular_price_beside_their_structured_data(
    name, url, source, price, regular
) -> None:
    found = prices(page(name), url, source)
    assert found and set(found) == {(price, regular)}  # every variant offer agrees
    records, _, _ = extract_records(
        HtmlResponse(url=url, body=page(name).encode(), encoding="utf-8", request=Request(url)),
        SOURCES[source],
    )
    offer = normalize(records[0])
    assert offer.price_amount == Decimal(price)
    assert offer.original_price_amount == Decimal(regular)


def test_a_sibling_variant_reduced_elsewhere_lends_no_regular_price() -> None:
    # Mountex: the in-stock colour costs 113990 and is not reduced; out-of-stock
    # sizes of another colour cost 87900, reduced from 109990.
    assert prices(page("deal-mountex-p1.html"), MOUNTEX_P1, "mountex") == [("113990", None)]


def test_two_regular_prices_for_one_price_are_ambiguous() -> None:
    # Tchibo: every article costs 12995 Ft, but some were 22995 and some 19995.
    assert prices(page("deal-tchibo-p2.html"), TCHIBO_P2, "tchibo") == [("12995.00", None)]


def test_a_statement_for_another_price_is_ignored() -> None:
    # Sportano: JSON-LD says 22445 (a basket rule), price_info says 26410 from 32575.
    assert prices(page("deal-sportano-p2.html"), SPORTANO_P2, "sportano") == [("22445", None)]


def test_a_regular_price_that_is_not_higher_is_dropped() -> None:
    text = page("deal-bonprix.html").replace(
        '"product_old_price": 5799', '"product_old_price": 2699'
    )
    assert prices(text, BONPRIX, "bonprix") == [("2699", None)]


def test_a_statement_for_another_variant_is_ignored() -> None:
    text = page("deal-takko.html").replace('data-pid="82527671030302"', 'data-pid="1234"')
    assert prices(text, TAKKO, "takko") == [("5995", None)]


def test_a_recommended_product_at_the_same_price_borrows_nothing() -> None:
    related = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Recommended boot",
        "url": "https://www.geox.com/en-HU/another-boot.html",
        "offers": {"@type": "Offer", "price": 41151.1, "priceCurrency": "HUF"},
    }
    text = page("deal-geox.html").replace(
        "</head>", f'<script type="application/ld+json">{json.dumps(related)}</script></head>'
    )
    result = extract(text, GEOX, SOURCES["geox"])
    by_url = {product["url"]: product["original_price"] for product in result.products}
    # The page's own product keeps its stated regular price; the other one gets none.
    assert by_url == {GEOX: "52090.0", "https://www.geox.com/en-HU/another-boot.html": None}


def test_devalue_hydrates_wrappers_shared_values_and_cycles() -> None:
    payload = [
        ["ShallowReactive", 1],
        {"pinia": 2, "again": 4, "missing": -1},
        ["Reactive", 3],
        {"price": 4, "self": 2},
        "44900.00",
    ]
    root = devalue(payload)
    assert root["pinia"]["price"] == "44900.00" and root["again"] == "44900.00"
    assert root["missing"] is None
    assert root["pinia"]["self"] is None  # a wrapper that contains itself stops
