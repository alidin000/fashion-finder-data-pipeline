"""Generic structured-data extraction turns shop pages into honest offers."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from scrapy.http import HtmlResponse, Request

from fashion_finder_data.collectors import CrawlState, ProductSpider, extract_records
from fashion_finder_data.schema import normalize
from fashion_finder_data.sources import SOURCES
from fashion_finder_data.structured_data import extract, robots_directives

PAGES = Path(__file__).parent / "fixtures" / "pages"


def page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


def response(url: str, name: str, **meta) -> HtmlResponse:
    return HtmlResponse(
        url=url,
        body=page(name).encode(),
        encoding="utf-8",
        request=Request(url, meta=meta),
    )


def test_product_group_variants_become_one_offer_per_colour_url() -> None:
    result = extract(
        page("ecipo-productgroup.html"),
        "https://ecipo.hu/p/bor-bokacsizma-ec7781-fekete",
        SOURCES["ecipo"],
    )
    assert result.method == "jsonld"
    black, brown = sorted(result.products, key=lambda product: product["url"])[::-1]
    assert black["url"].endswith("-fekete")
    assert black["name"] == "Bőr bokacsizma"  # " | Ecipo.hu" stripped by config
    assert black["sku"] == "EC-7781"  # two size variants share the group ID
    assert black["sizes"] == ["38", "39"]
    assert black["availability"] == "in_stock"  # one size in stock is enough
    assert (black["price"], black["original_price"]) == ("34990", "49990")
    assert black["category_key"] == "shoes" and black["category"] == "Cipők"
    assert black["images"] == [
        "https://img.ecipo.hu/media/boot-front.jpg",
        "https://img.ecipo.hu/media/boot-side.jpg",
    ]  # the size chart is dropped
    assert brown["sku"] == "EC-7781-38B" and brown["availability"] == "out_of_stock"
    offer = normalize(
        extract_records(
            response("https://ecipo.hu/p/bor-bokacsizma-ec7781-fekete", "ecipo-productgroup.html"),
            SOURCES["ecipo"],
        )[0][0]
    )
    assert offer.description == "Bélelt & vízálló bőr bokacsizma."
    assert offer.colour_names == ["Fekete"]
    assert offer.original_price_amount == Decimal(49990)


def test_listing_ignores_priceless_category_node_and_follows_product_links() -> None:
    source = SOURCES["modivo"]
    result = extract(
        page("modivo-category.html"),
        "https://modivo.hu/c/noi/ruhazat/kabatok",
        source,
        listing=True,
    )
    assert result.products == []
    spider = ProductSpider([source], CrawlState(), 5)
    requests = list(
        spider.parse_page(
            response(
                "https://modivo.hu/c/noi/ruhazat/kabatok", "modivo-category.html", kind="listing"
            ),
            source,
        )
    )
    assert [request.url for request in requests] == [
        "https://modivo.hu/p/gyapju-kabat-md1001",
        "https://modivo.hu/p/steppelt-dzseki-md1002",
        # rel-next pagination: the category's next page is queued after its products.
        "https://modivo.hu/c/noi/ruhazat/kabatok?page=2",
    ]
    # A product page with only a price range is rejected with a reason, not guessed.
    on_product_page = extract(
        page("modivo-category.html"), "https://modivo.hu/p/gyapju-kabat-md1001", source
    )
    assert on_product_page.products == []
    assert on_product_page.rejected == ["price range without one concrete price"]


def test_a_product_name_written_on_its_link_is_the_link_text_not_the_address() -> None:
    # Retro Jeans (Odoo) listing cards, as stored on 2026-12-19: the name sat on the link,
    # and 615 offers were titled "/shop/…?category=…".
    card = """
    <div itemscope itemtype="http://schema.org/Product">
      <a itemprop="url" href="/shop/amora-blouse-pink-21263?category=73">
        <img itemprop="image" src="/web/image/product.template/21263/image_512">
      </a>
      <h6><a itemprop="name" href="/shop/amora-blouse-pink-21263?category=73">Amora blouse</a></h6>
      <div itemprop="offers" itemscope itemtype="http://schema.org/Offer">
        <span itemprop="price">7995.0</span><meta itemprop="priceCurrency" content="HUF">
      </div>
    </div>"""
    result = extract(
        f"<html><body>{card}</body></html>",
        "https://retrojeans.com/shop/category/noi-1",
        SOURCES["retrojeans"],
        listing=True,
    )
    [product] = result.products
    assert product["name"] == "Amora blouse"
    assert product["url"] == "https://retrojeans.com/shop/amora-blouse-pink-21263?category=73"


def _size_group(prices: list[str]) -> str:
    page = "https://www.zalando.hu/asics-gel-1130-a0h15o07o-q11.html"
    variants = [
        {
            "@type": "Product",
            "url": f"{page}?size={size}",
            "sku": f"A0H15O07O-Q11000{size}",
            "size": size,
            "offers": {"@type": "Offer", "price": price, "priceCurrency": "HUF"},
        }
        for size, price in zip(("36", "37", "38"), prices, strict=True)
    ]
    group = {
        "@context": "https://schema.org",
        "@type": "ProductGroup",
        "name": "GEL-1130 UNISEX - Sportcipő",
        "url": page,
        "productGroupID": "A0H15O07O-Q11",
        "variesBy": ["https://schema.org/size"],
        "hasVariant": variants,
    }
    return f'<script type="application/ld+json">{json.dumps(group)}</script>'


def test_a_product_group_that_varies_only_by_size_is_one_product_with_every_size() -> None:
    # Zalando (2026-12-19) gives each size a "?size=36" page; 20 sizes became 20 offers.
    page = "https://www.zalando.hu/asics-gel-1130-a0h15o07o-q11.html"
    one = extract(_size_group(["39990"] * 3), page, SOURCES["zalando"])
    [product] = one.products
    assert (product["url"], product["price"], product["sizes"]) == (
        page,
        "39990",
        ["36", "37", "38"],
    )
    # A size on sale at its own price is still its own offer, as before.
    split = extract(_size_group(["39990", "29990", "39990"]), page, SOURCES["zalando"])
    assert sorted((p["url"][-7:], p["price"]) for p in split.products) == [
        ("size=36", "39990"),
        ("size=37", "29990"),
        ("size=38", "39990"),
    ]


def test_localised_schema_types_and_comma_decimals_are_understood() -> None:
    result = extract(
        page("localised-types.html"), "https://sportano.hu/futokabat-sd4410", SOURCES["sportano"]
    )
    product = result.products[0]
    assert (product["price"], product["currency"]) == ("24750.0", "HUF")
    assert product["colours"] == ["Sötétkék", "Fehér"]
    assert product["brand"] == "Példa Sport"


def test_microdata_product_ignores_nested_recommendations() -> None:
    result = extract(
        page("microdata-product.html"), "https://sportano.hu/pamut-polo-sp200", SOURCES["sportano"]
    )
    assert result.method == "microdata"
    [product] = result.products
    assert product["name"] == "Pamut póló"
    assert (product["price"], product["currency"], product["sku"]) == ("7990", "HUF", "SP-200")
    assert product["availability"] == "in_stock"  # LimitedAvailability can still be bought
    assert product["images"] == ["https://sportano.hu/media/polo-main.jpg"]


def test_microdata_currency_written_in_lower_case_is_read() -> None:
    # Gémklub's shop platform (2026-12-22) writes itemprop="pricecurrency".
    html = (
        '<html><body><div itemscope itemtype="//schema.org/Product">'
        '<h1 itemprop="name">Flip Voyage</h1>'
        '<div itemprop="offers" itemscope itemtype="//schema.org/Offer">'
        '<meta itemprop="price" content="12990"/>'
        '<meta itemprop="pricecurrency" content="HUF"/>'
        '<link itemprop="availability" href="http://schema.org/InStock"/>'
        "</div></div></body></html>"
    )
    result = extract(html, "https://sportano.hu/flip-voyage-16946", SOURCES["sportano"])
    [product] = result.products
    assert (product["price"], product["currency"]) == ("12990", "HUF")


def test_opengraph_fallback_reads_sale_and_regular_price() -> None:
    result = extract(
        page("opengraph-only.html"),
        "https://sportano.hu/kotott-pulover-sp77?utm_source=x",
        SOURCES["sportano"],
    )
    [product] = result.products
    assert result.method == "opengraph"
    assert (product["price"], product["original_price"]) == ("9990", "12990")
    assert product["availability"] == "out_of_stock"
    assert product["url"] == "https://sportano.hu/kotott-pulover-sp77"


def test_a_product_stated_as_the_object_of_a_buy_action_is_read() -> None:
    # MediaMarkt's shape (2026-12-22): the Product sits under BuyAction.object.
    node = {
        "@context": "https://schema.org/",
        "@type": "BuyAction",
        "object": {
            "@type": "Product",
            "name": "MSI MAG Z790 TOMAHAWK WIFI Alaplap",
            "sku": "100030624",
            "brand": {"@type": "Brand", "name": "MSI"},
            "offers": [
                {
                    "@type": "Offer",
                    "price": 96805,
                    "priceCurrency": "HUF",
                    "availability": "https://schema.org/InStock",
                }
            ],
        },
    }
    url = "https://www.mediamarkt.hu/hu/product/_msi-mag-z790-tomahawk-wifi-alaplap-100030624.html"
    html = f'<script type="application/ld+json">{json.dumps(node)}</script>'
    [product] = extract(html, url, SOURCES["mediamarkt"]).products
    assert (product["name"], product["price"], product["currency"]) == (
        "MSI MAG Z790 TOMAHAWK WIFI Alaplap",
        "96805",
        "HUF",
    )
    assert product["brand"] == "MSI"


def test_variants_with_different_prices_on_one_url_are_rejected() -> None:
    result = extract(
        page("variants-differ.html"), "https://sportano.hu/farmer-j1", SOURCES["sportano"]
    )
    assert result.products == []
    assert result.rejected == ["variants on one offer URL have different prices"]


def test_noai_page_stops_the_source_and_stores_nothing() -> None:
    source = SOURCES["sportano"]
    state = CrawlState()
    spider = ProductSpider([source], state, 5)
    list(
        spider.parse_page(
            response("https://sportano.hu/kabat-1", "noai-product.html", kind="product"), source
        )
    )
    assert state.records == {}
    assert spider.telemetry.stopped("sportano") == "page opts out of AI use (robots noai)"


def test_robots_directives_for_other_crawlers_do_not_apply() -> None:
    assert robots_directives(None, "googlebot: noindex, nofollow") == set()
    assert robots_directives(None, "fashionfinderbot: noai") == {"noai"}
    assert robots_directives(None, "noindex, unavailable_after: 25 Jun 2026") >= {"noindex"}


def test_offers_inside_an_aggregate_offer_inherit_its_currency() -> None:
    # Mountex product pages (2026-12-19) name HUF only on the outer AggregateOffer.
    node = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Merino zokni",
        "sku": "10340701",
        "offers": {
            "@type": "AggregateOffer",
            "priceCurrency": "HUF",
            "lowPrice": 11990,
            "highPrice": 11990,
            "offers": [
                {
                    "@type": "Offer",
                    "price": 11990,
                    "sku": "10333926",
                    "availability": "https://schema.org/InStock",
                },
                {
                    "@type": "Offer",
                    "price": 11990,
                    "sku": "10333927",
                    "availability": "https://schema.org/InStock",
                },
            ],
        },
    }
    html = f'<script type="application/ld+json">{json.dumps(node)}</script>'
    [product] = extract(
        html, "https://mountex.hu/termek/10340701/zokni", SOURCES["mountex"]
    ).products
    assert (product["price"], product["currency"]) == ("11990", "HUF")


def test_a_shop_definition_supplies_the_currency_its_markup_misspells() -> None:
    # bikepro.hu (2026-12-22): Offer microdata names the currency in a lower-case
    # itemprop="pricecurrency", which schema.org does not define; the page shows Ft.
    html = """
    <div itemscope itemtype="//schema.org/Product">
      <h1 itemprop="name">Hauser sárvédő szett</h1>
      <div itemprop="offers" itemscope itemtype="//schema.org/Offer">
        <meta itemprop="price" content="1490"/>
        <meta itemprop="pricecurrency" content="HUF"/>
      </div>
    </div>"""
    url = "https://bikepro.hu/hauser_muanyag_sarvedo_szett_37896"
    [product] = extract(html, url, SOURCES["bikepro"]).products
    assert (product["price"], product["currency"]) == ("1490", "HUF")
    # Without the setting the currency stays unknown instead of being guessed.
    plain = replace(SOURCES["bikepro"], extraction={})
    assert [p["currency"] for p in extract(html, url, plain).products] == [None]


def test_an_offer_url_on_a_backend_host_falls_back_to_the_page() -> None:
    # Intimissimi's HU product pages (2026-12-19) name an internal Salesforce host.
    page_url = "https://www.intimissimi.com/hu/product/fehernemu-mosozsak-AI018.html"
    node = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Fehérnemű-mosózsák",
        "offers": {
            "@type": "Offer",
            "url": "https://production-eu02-calzedonia.demandware.net/hu/product/"
            "fehernemu-mosozsak-AI018.html?quantity=undefined",
            "price": 4990.0,
            "priceCurrency": "HUF",
        },
    }
    html = f'<script type="application/ld+json">{json.dumps(node)}</script>'
    [product] = extract(html, page_url, SOURCES["intimissimi"]).products
    assert product["url"] == page_url
    assert (product["price"], product["currency"]) == ("4990.0", "HUF")
    # Another country's page on the shop's own domain still decides, as before.
    other = node | {"offers": node["offers"] | {"url": "https://www.intimissimi.com/it/x.html"}}
    html = f'<script type="application/ld+json">{json.dumps(other)}</script>'
    assert extract(html, page_url, SOURCES["intimissimi"]).rejected == [
        "product URL is outside the Hungarian storefront"
    ]


def test_an_offer_url_on_the_platform_path_falls_back_to_the_page() -> None:
    # Calzedonia's HU product pages (2026-12-19) name the platform's internal path.
    page_url = (
        "https://www.calzedonia.com/hu/product/"
        "mintas_ferfi_hosszu_szaru_furdonadrag_formentera-0UB107.html"
    )
    node = {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Mintás férfi hosszú szárú fürdőnadrág Formentera",
        "sku": "0UB107",
        "offers": {
            "@type": "Offer",
            "url": "https://www.calzedonia.com/s/calzedonia-hu/product/"
            "mintas_ferfi_hosszu_szaru_furdonadrag_formentera-0UB107.html",
            "availability": "https://schema.org/InStock",
            "priceCurrency": "HUF",
            "price": 18000,
        },
    }
    html = f'<script type="application/ld+json">{json.dumps(node)}</script>'
    [product] = extract(html, page_url, SOURCES["calzedonia"]).products
    assert product["url"] == page_url
    assert (product["price"], product["currency"]) == ("18000", "HUF")


def test_a_zero_priced_brand_page_is_not_a_product() -> None:
    # Fashion Days brand pages (/g/formula-1, 2026-12-19) mark the brand up as a
    # Product priced 0.00; it reached the catalogue checks as an invalid offer.
    def brand_page(price: str) -> str:
        return (
            '<div itemscope itemtype="https://schema.org/Product">'
            '<span itemprop="name">Formula 1 | Fashion Days</span>'
            '<div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
            f'<meta itemprop="price" content="{price}">'
            '<meta itemprop="priceCurrency" content="HUF"></div></div>'
        )

    url = "https://www.fashiondays.hu/g/formula-1"
    result = extract(brand_page("0.00"), url, SOURCES["fashiondays"])
    assert result.products == []
    assert result.rejected == ["price is zero, not a concrete price"]
    [product] = extract(brand_page("12990"), url, SOURCES["fashiondays"]).products
    assert (product["price"], product["currency"]) == ("12990", "HUF")


def _sheet(offer_urls: list[str | None]) -> str:
    # Tchibo (2026-12-19): one Product url, three sizes as offers with their own price.
    prices = ["8995.00", "9995.00", "7995.00"]
    node = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Gumis jersey lepedő, nagy méret, bézs",
        "url": "/products/116748307916/?article_id=103624975086",
        "offers": [
            {"@type": "Offer", "price": price, "priceCurrency": "HUF"}
            | ({"url": offer_url} if offer_url else {})
            for price, offer_url in zip(prices, offer_urls, strict=True)
        ],
    }
    return f'<script type="application/ld+json">{json.dumps(node, ensure_ascii=False)}</script>'


def test_variants_with_their_own_page_and_price_become_one_offer_each() -> None:
    page_url = "https://www.tchibo.hu/products/116748307916/"
    ids = ["103624975086", "105500710879", "101749239293"]
    html = _sheet([f"/products/116748307916/?article_id={article}" for article in ids])
    result = extract(html, page_url, SOURCES["tchibo"])
    assert result.rejected == []
    assert {(product["url"], product["price"]) for product in result.products} == {
        (f"{page_url}?article_id=103624975086", "8995.00"),
        (f"{page_url}?article_id=105500710879", "9995.00"),
        (f"{page_url}?article_id=101749239293", "7995.00"),
    }
    # Without a page of their own, even for one offer, the prices still clash and
    # nothing is guessed.
    for pages in (
        [None, None, None],
        [
            f"/products/116748307916/?article_id={ids[0]}",
            None,
            f"/products/116748307916/?article_id={ids[2]}",
        ],
    ):
        result = extract(_sheet(pages), page_url, SOURCES["tchibo"])
        assert result.products == []
        assert result.rejected == ["variants on one offer URL have different prices"]
