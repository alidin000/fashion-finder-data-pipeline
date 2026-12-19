"""A product page without product markup is read from the shop's analytics event."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from fashion_finder_data.page_events import js_object, view_item
from fashion_finder_data.sources import SOURCES, _source
from fashion_finder_data.structured_data import extract

# Budmil's product page (2026-12-19), as served: an old price in "price", the paid
# price in "value". The page's own data says price "5 593", originalPrice "7 990".
BUDMIL = """<script type="text/javascript">
        gtag('event', 'view_item', {
            currency: "HUF",
            value: 5593.00,
            items: [
                {
                    item_id: "33528",
                    item_name: "Póló",
                    discount: 2397,
                    item_category: "Póló",
                    price: 7990.00,
                }
            ]
        });
</script>"""


def test_budmil_event_gives_the_paid_price_and_the_old_one() -> None:
    found = view_item(BUDMIL)
    assert found is not None
    assert (found["price"], found["original_price"]) == (Decimal("5593.00"), Decimal("7990.00"))
    assert (found["name"], found["sku"], found["currency"]) == ("Póló", "33528", "HUF")


def test_event_in_googles_own_form_gives_the_same_prices() -> None:
    # Google's form: "price" is already the discounted price, "value" the same.
    page = """dataLayer.push({ event: 'view_item', ecommerce: {
        currency: 'HUF', value: 5593, items: [{ item_name: 'Póló', price: 5593, discount: 2397 }]
    }});"""
    found = view_item(page)
    assert found is not None
    assert (found["price"], found["original_price"]) == (Decimal(5593), Decimal(7990))


def test_older_detail_event_is_read() -> None:
    page = """dataLayer.push({'ecommerce': {'currencyCode': 'HUF',
        'detail': {'products': [{'name': 'Ing', 'id': 'A1', 'price': '4990'}]}}});"""
    found = view_item(page)
    assert found is not None
    assert (found["name"], found["price"], found["currency"]) == ("Ing", Decimal(4990), "HUF")


@pytest.mark.parametrize(
    "page",
    [
        # A category page lists items, even when it shows only one.
        """dataLayer.push({event: 'view_item_list', ecommerce: {currency: 'HUF',
            items: [{item_name: 'Ing', price: 4990}]}});""",
        # A basket or a set of products is not one product page.
        """gtag('event', 'view_item', {currency: 'HUF', value: 9980,
            items: [{item_name: 'Ing', price: 4990}, {item_name: 'Sál', price: 4990}]});""",
        # Prices computed in the browser are code, not data.
        """gtag('event', 'view_item', {currency: 'HUF', value: getPrice(),
            items: [{item_name: 'Ing', price: getPrice()}]});""",
        """gtag('event', 'view_item', {currency: 'HUF', value: 4990,
            items: [{item_name: productName, price: 4990}]});""",
        """gtag('event', 'view_item', {currency: 'HUF', items: [{item_name: 'Ing', price: 0}]});""",
    ],
)
def test_events_that_do_not_describe_one_product_are_ignored(page: str) -> None:
    assert view_item(page) is None


def test_javascript_objects_become_json() -> None:
    text = """{ a: 'it\\'s', "b": [1, 2,], // a comment
        c: { d: null, e: true, }, f: 'say "hi"' }"""
    assert js_object(text, 0) == {
        "a": "it's",
        "b": [1, 2],
        "c": {"d": None, "e": True},
        "f": 'say "hi"',
    }


def test_page_without_product_markup_is_read_from_its_event() -> None:
    url = "https://budmil.eu/termek/20300455-017261/polo"
    page = (
        '<html><head><meta property="og:title" content="Póló | budmil">'
        '<meta property="og:image" content="https://budmil.eu/storage/4443998/20300455_017.jpg">'
        f"</head><body>{BUDMIL}</body></html>"
    )
    result = extract(page, url, SOURCES["budmil"])
    [product] = result.products
    assert result.method == "analytics"
    assert (product["name"], product["price"], product["currency"]) == ("Póló", "5593.0", "HUF")
    assert product["original_price"] == "7990.0"
    assert product["images"] == ["https://budmil.eu/storage/4443998/20300455_017.jpg"]
    # Product markup, where a page has it, still decides.
    node = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Póló",
        "offers": {"@type": "Offer", "price": "6000", "priceCurrency": "HUF"},
    }
    marked = page.replace(
        "</head>", f'<script type="application/ld+json">{json.dumps(node)}</script></head>'
    )
    assert extract(marked, url, SOURCES["budmil"]).products[0]["price"] == "6000"


# Tamaris's product block (2026-12-19): its recommendations' offers sit inside it.
TAMARIS = """<html><body><div itemscope itemtype="http://schema.org/Product">
<meta itemprop="name" content="Pumps - blue">
<meta itemprop="url" content="https://tamaris.com/en-HU/pumps---blue/1-22471-48-800.html">
<div itemprop="offers" itemscope itemtype="http://schema.org/Offer">
<meta itemprop="price" content="31990.0"><meta itemprop="priceCurrency" content="HUF">
<meta itemprop="availability" content="http://schema.org/InStock"></div>
<div class="recommendations"><div itemprop="offers" itemscope itemtype="http://schema.org/Offer">
<meta itemprop="price" content="40990.0"><meta itemprop="priceCurrency" content="HUF">
<meta itemprop="availability" content="http://schema.org/InStock"></div></div>
</div></body></html>"""


def test_a_shop_can_say_its_first_offer_is_the_products_own() -> None:
    url = "https://tamaris.com/en-HU/pumps---blue/1-22471-48-800.html"
    [product] = extract(TAMARIS, url, SOURCES["tamaris"]).products
    assert (product["price"], product["currency"]) == ("31990.0", "HUF")
    # Without the setting, different prices on one URL stay ambiguous.
    plain = SOURCES["intimissimi"]
    other = extract(
        TAMARIS.replace("tamaris.com/en-HU", "www.intimissimi.com/hu"),
        "https://www.intimissimi.com/hu/pumps---blue/1-22471-48-800.html",
        plain,
    )
    assert other.rejected == ["variants on one offer URL have different prices"]


def test_offer_setting_accepts_only_first() -> None:
    values = {"name": "x", "host": "x.hu", "status": "auto", "market_paths": ["/"]}
    with pytest.raises(ValueError, match="extraction.offer"):
        _source("tamaris", values | {"extraction": {"offer": "last"}})
