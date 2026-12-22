"""A product page's regular ("was") price is read where the shop states it, never borrowed.

The fixtures are trimmed copies of real product pages saved on 2026-12-19: the
JSON-LD and OpenGraph meta as published, and only the fields of the payload that
states the regular price.
"""

from __future__ import annotations

import json
from decimal import Decimal
from html import escape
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
JYSK = "https://jysk.hu/haloszoba/matracok/matracvedok/matracvedo-80x200-bergsfjorden"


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
        # Configured attribute; the normal price is per piece ("12900 Ft /db"), 2026-12-22.
        ("deal-jysk.html", JYSK, "jysk", "3850", "12900"),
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


# Shops beyond fashion (2026-12-22). Synthetic pages shaped like the shops' product
# pages: Product JSON-LD with the current price, plus the data the shop renders its
# crossed-out price from. Only the fields that matter are kept.
EMAG = (
    "https://www.emag.hu/televizio-blaupunkt-led-81-cm-keret-nelkuli-smart-webos-hd-e-osztaly-"
    "32hlw4000s/pd/DTWVKR3BM/"
)
PRAKTIKER = (
    "https://www.praktiker.hu/konyha/konyhai-gep/turmixgep-botmixer/"
    "midea-kezimixer-400w-5-sebessegfokozat/p/421676"
)
PEPITA = (
    "https://pepita.hu/alulfagyasztos-hutoszekrenyek-c6168/"
    "lg-szabadonallo-kombi-hutoszekreny-220l113l-e-ezust-p25366924"
)


def product_page(url: str, price: int, body: str) -> str:
    product = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Termék",
        "offers": {
            "@type": "Offer",
            "url": url,
            "price": price,
            "priceCurrency": "HUF",
            "availability": "https://schema.org/InStock",
        },
    }
    return (
        "<html><head><title>Termék</title>"
        f'<script type="application/ld+json">{json.dumps(product)}</script>'
        f"</head><body>{body}</body></html>"
    )


def emag_page(price: int, lowest: dict, rrp: dict | None = None) -> str:
    # EM.product names the offer's price as a plain JS object; EM.offer carries the
    # price box the page renders, as JSON values under unquoted keys.
    box = {
        "current": price,
        "recommended_retail_price": rrp or {"amount": 0, "is_visible": False, "label": "RRP:"},
        "lowest_price_30_days": lowest,
        "initial": price,
    }
    script = (
        "EM.product = {\n    id: 1,\n    offer: {\n        id: 2,\n        price: {\n"
        f"            current: {price},\n        }}\n    }},\n}};\n"
        "EM.offer = {\n"
        '    availability: {"id":3,"code":"in_stock"},\n'
        '    bundle_first: "",\n'
        f"    price: {json.dumps(box)},\n"
        "    gifts: null,\n};"
    )
    return product_page(EMAG, price, f"<script>{script}</script>")


def praktiker_page(price: int, old: int | None) -> str:
    box = {"price": price, "oldPrice": old, "isLoyaltyPrice": False}
    data = {"props": {"pageProps": {"product": {"price": box, "loyalty": [{"price": box}]}}}}
    script = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    return product_page(PRAKTIKER, price, script)


def pepita_page(price: int, offers: list[dict]) -> str:
    data = json.dumps({"publicProductId": 25366924, "structuredOfferVoCollection": offers})
    body = f'<div class="postload-structured-data" data-structured-data="{escape(data)}"></div>'
    return product_page(PEPITA, price, body)


SHOWN = {"amount": 49999, "is_visible": True}


@pytest.mark.parametrize(
    ("text", "url", "source", "price", "regular"),
    [
        # eMAG: the 30-day lowest price before the reduction, shown crossed out.
        (emag_page(47499, SHOWN), EMAG, "emag", "47499", "49999"),
        # Praktiker: the public price box's oldPrice ("Korábbi ár").
        (praktiker_page(9999, 16990), PRAKTIKER, "praktiker", "9999", "16990"),
        # Pepita: the buy-box seller's flagged lowestPrice; another seller's offer at
        # another price lends nothing.
        (
            pepita_page(
                129990,
                [
                    {"price": 169899, "lowestPrice": 189990, "canShowLowestPrice": True},
                    {"price": 129990, "lowestPrice": 149990, "canShowLowestPrice": True},
                ],
            ),
            PEPITA,
            "pepita",
            "129990",
            "149990",
        ),
    ],
)
def test_shops_beyond_fashion_state_the_crossed_out_price(
    text, url, source, price, regular
) -> None:
    assert prices(text, url, source) == [(price, regular)]
    records, _, _ = extract_records(
        HtmlResponse(url=url, body=text.encode(), encoding="utf-8", request=Request(url)),
        SOURCES[source],
    )
    offer = normalize(records[0])
    assert offer.price_amount == Decimal(price)
    assert offer.original_price_amount == Decimal(regular)


def test_a_lowest_price_the_page_does_not_show_is_not_a_regular_price() -> None:
    # Pepita (2026-12-22): a page with no discount still names the buy-box offer's
    # 30-day lowest price, higher than its price, with canShowLowestPrice false.
    hidden = [{"price": 129990, "lowestPrice": 144990, "canShowLowestPrice": False}]
    assert prices(pepita_page(129990, hidden), PEPITA, "pepita") == [("129990", None)]
    # eMAG keeps the amount but marks it not visible.
    unshown = {"amount": 49999, "is_visible": False}
    assert prices(emag_page(47499, unshown), EMAG, "emag") == [("47499", None)]


def test_a_supplier_recommended_price_is_never_a_regular_price() -> None:
    rrp = {"amount": 59999, "is_visible": True, "label": "RRP:"}
    text = emag_page(47499, {"amount": 0, "is_visible": False}, rrp)
    assert prices(text, EMAG, "emag") == [("47499", None)]
