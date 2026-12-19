"""Shopify and WooCommerce JSON product lists become one honest offer per product.

The fixtures are trimmed copies of what vans.hu/products.json and the daalarna.com
WooCommerce Store API returned on 2026-12-19; only names and numbers were shortened.
"""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal

import pytest
from scrapy.http import Request, TextResponse

from fashion_finder_data.collectors import (
    CrawlState,
    ProductSpider,
    rendering_groups,
    shopify_record,
    woo_record,
)
from fashion_finder_data.schema import normalize
from fashion_finder_data.sources import SOURCES, _source

SHOPIFY_PATH = "https://cdn.shopify.com/s/files/1/0917/1848/4349/"
SHOE_PHOTO = SHOPIFY_PATH + "files/Authentic-Platform-Canvas-Shoe-VANS-Black-HERO.jpg?v=1797524258"
SHOE = {
    "id": 9182736455,
    "title": "Vans Authentic Platform CANVAS",
    "handle": "vans-authentic-platform-canvas-black-tru",
    "body_html": "<p>Vászon <strong>platform</strong> cipő.</p>",
    "vendor": "VANS",
    "product_type": "Cipő",
    "tags": ["Cipő", "Férfi"],
    "variants": [
        # The cheaper size is sold out: the price shown must be one that can be bought.
        {
            "id": 1,
            "option1": "EU: 35",
            "price": "29990.00",
            "compare_at_price": None,
            "available": False,
        },
        {
            "id": 2,
            "option1": "EU: 36",
            "price": "33990.00",
            "compare_at_price": "39990.00",
            "available": True,
        },
    ],
    "options": [{"name": "Méret", "position": 1, "values": ["EU: 35", "EU: 36"]}],
    "images": [{"src": SHOE_PHOTO}],
}
GIFT_CARD = {
    "id": 77,
    "title": "NUBU gift card",
    "handle": "nubu-gift-card",
    "product_type": "GIFT CARD",
    "variants": [{"id": 3, "price": "10000.00", "available": True}],
    "options": [{"name": "Denominations", "values": ["Ft 10,000.00"]}],
    "images": [],
}
GLOVES = {
    "id": 4410,
    "name": "Theta Gloves &amp; Ribbon",
    "permalink": "https://daalarna.com/theta-gloves/",
    "sku": "",
    "short_description": "<p>Silk bridal gloves.</p>",
    "prices": {
        "price": "19500",
        "regular_price": "24000",
        "currency_code": "EUR",
        "currency_minor_unit": 2,
    },
    "is_in_stock": False,
    "attributes": [{"name": "Size", "terms": [{"name": "S"}, {"name": "M"}]}],
    "categories": [{"name": "Accessoires"}],
    "brands": [],
    "images": [{"src": "https://daalarna.com/wp-content/uploads/theta-1.jpg"}],
}


def json_response(url: str, payload, headers=None) -> TextResponse:
    return TextResponse(
        url=url,
        body=json.dumps(payload).encode(),
        encoding="utf-8",
        headers={"Content-Type": "application/json", **(headers or {})},
        request=Request(url, meta={"kind": "listing"}),
    )


def test_shopify_product_is_one_offer_at_a_price_that_can_be_bought() -> None:
    record = shopify_record(SHOE, SOURCES["vans"], "https://vans.hu/products.json?limit=250")
    offer = normalize(record)
    assert (
        offer.canonical_url == "https://vans.hu/products/vans-authentic-platform-canvas-black-tru"
    )
    assert (offer.price_amount, offer.currency) == (Decimal("33990.00"), "HUF")
    assert offer.original_price_amount == Decimal("39990.00")
    assert offer.size_options == ["EU: 35", "EU: 36"]  # one offer, not one per size
    assert offer.availability_status == "in_stock"
    assert offer.description == "Vászon platform cipő."
    # The photo index keeps only shop-domain photos; Shopify serves the same file there.
    assert offer.image_urls == [SHOE_PHOTO.replace(SHOPIFY_PATH, "https://vans.hu/cdn/shop/")]


def test_shopify_page_skips_gift_cards_and_asks_for_the_next_full_page() -> None:
    source = SOURCES["vans"]
    state = CrawlState()
    spider = ProductSpider([source], state, 10)
    url = "https://vans.hu/products.json?limit=2"
    requests = list(spider.parse_page(json_response(url, {"products": [SHOE, GIFT_CARD]}), source))
    [record] = state.records["vans"]
    assert record.product["name"] == "Vans Authentic Platform CANVAS"
    assert [request.url for request in requests] == ["https://vans.hu/products.json?limit=2&page=2"]

    # A short page is the last one: nothing more is requested.
    last = "https://vans.hu/products.json?limit=2&page=2"
    assert list(spider.parse_page(json_response(last, {"products": []}), source)) == []


def test_shopify_page_stops_at_the_offer_limit() -> None:
    source = SOURCES["vans"]
    state = CrawlState()
    spider = ProductSpider([source], state, 1)
    second = SHOE | {"id": 2, "handle": "vans-sk8-hi-navy"}
    url = "https://vans.hu/products.json?limit=2"
    assert list(spider.parse_page(json_response(url, {"products": [SHOE, second]}), source)) == []
    assert len(state.records["vans"]) == 1


def test_woocommerce_product_reads_minor_units_and_stock() -> None:
    url = "https://daalarna.com/wp-json/wc/store/v1/products?per_page=100"
    offer = normalize(woo_record(GLOVES, SOURCES["daalarna"], url))
    assert offer.title == "Theta Gloves & Ribbon"
    # "19500" with currency_minor_unit 2 is 195.00, not 19,500.
    assert (offer.price_amount, offer.currency) == (Decimal("195.00"), "EUR")
    assert offer.original_price_amount == Decimal("240.00")
    assert offer.size_options == ["S", "M"]
    assert offer.availability_status == "out_of_stock"
    assert offer.source_product_id == "4410"  # an empty SKU falls back to the product ID


def test_woocommerce_pages_follow_the_total_pages_header() -> None:
    source = SOURCES["daalarna"]
    state = CrawlState()
    spider = ProductSpider([source], state, 50)
    first = "https://daalarna.com/wp-json/wc/store/v1/products?per_page=2"
    gift = GLOVES | {"id": 9, "name": "Gift card", "permalink": "https://daalarna.com/gift-card/"}
    more = json_response(first, [GLOVES, gift], {"X-WP-TotalPages": "2"})
    assert [request.url for request in spider.parse_page(more, source)] == [first + "&page=2"]
    assert [record.product["name"] for record in state.records["daalarna"]] == [
        "Theta Gloves & Ribbon"
    ]
    done = json_response(first + "&page=2", [GLOVES], {"X-WP-TotalPages": "2"})
    assert list(spider.parse_page(done, source)) == []


def test_a_json_shop_stays_on_plain_http_when_everything_else_uses_a_browser() -> None:
    groups = rendering_groups([SOURCES["vans"], SOURCES["aboutyou"], SOURCES["sportano"]], True)
    assert [source.key for source in groups["http"]] == ["vans"]
    assert [source.key for source in groups["browser"]] == ["aboutyou", "sportano"]


def test_a_shopify_shop_must_name_its_currency() -> None:
    raw = {
        "name": "Shop",
        "host": "shop.example",
        "status": "auto",
        "market_paths": ["/"],
        "listing": "shopify",
        "category_url": "https://shop.example/products.json",
    }
    with pytest.raises(ValueError, match="extraction.currency"):
        _source("shop", raw)
    assert _source("shop", raw | {"extraction": {"currency": "HUF"}}).listing == "shopify"


def test_a_product_url_outside_the_storefront_is_refused() -> None:
    source = replace(SOURCES["vans"], market_paths=("/hu/",))
    with pytest.raises(ValueError, match="outside the Hungarian storefront"):
        shopify_record(SHOE, source, "https://vans.hu/products.json")
