"""Discovery reads a shop's sale pages first, so reduced products are fetched early.

Links and page shapes are trimmed from the shops' real pages of 2026-12-19.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from scrapy.http import HtmlResponse, Request, XmlResponse
from twisted.python.failure import Failure

from fashion_finder_data.collectors import CrawlState, ProductSpider
from fashion_finder_data.sources import SOURCES

PAGES = Path(__file__).parent / "fixtures" / "pages"
JD = "https://www.jdsports.hu"
SALE = f"{JD}/cipok/ferfi/great-deals"
ON_SALE = [  # product links on JD Sports' men's "great deals" page
    f"{JD}/tornacipok/55-reebok-club-c-85",
    f"{JD}/tornacipok/5867-new-balance-574",
    f"{JD}/tornacipok/2382-nike-air-zoom-spiridon-cage-2",
]
OTHERS = [  # the same page's navigation: stores, brands, categories, login
    f"{JD}/uzletek",
    f"{JD}/termekek/nike/",
    f"{JD}/tornacipok/ferfi+uniszex/",
    f"{JD}/bejelentkezes?back_url={SALE}",
]
SITEMAP = [f"{JD}/tornacipok/{n}-model-{n}" for n in range(9001, 9007)] + [ON_SALE[1]]


def jdsports():
    return replace(SOURCES["jdsports"], sale_urls=(SALE,))


def sale_page(request: Request) -> HtmlResponse:
    links = "".join(f'<a href="{url}">x</a>' for url in OTHERS[:2] + ON_SALE + OTHERS[2:])
    return HtmlResponse(
        request.url, body=f"<html><body>{links}</body></html>".encode(), request=request
    )


def sitemap(request: Request, locs: list[str]) -> XmlResponse:
    body = (
        '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{loc}</loc></url>" for loc in locs)
        + "</urlset>"
    )
    return XmlResponse(request.url, body=body.encode(), request=request)


def product(request: Request) -> HtmlResponse:
    node = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Cipő",
        "sku": request.url.rsplit("/", 1)[1].split("-")[0],
        "offers": {"@type": "Offer", "price": "17990", "priceCurrency": "HUF"},
    }
    body = f'<script type="application/ld+json">{json.dumps(node)}</script>'
    return HtmlResponse(request.url, body=body.encode(), encoding="utf-8", request=request)


def crawl(spider: ProductSpider, source, queue: list[Request]) -> list[str]:
    """Answer every request like the shop would; return the product pages fetched."""
    fetched = []
    while queue:
        request = queue.pop(0)
        if re.search(r"/tornacipok/\d+-", request.url):
            fetched.append(request.url)
            queue += list(spider.parse_page(product(request), source))
        else:
            body = b"<html><body>category</body></html>"
            queue += list(
                spider.parse_page(HtmlResponse(request.url, body=body, request=request), source)
            )
    return fetched


def test_products_on_the_sale_page_are_fetched_before_the_rest_of_the_sitemap() -> None:
    source = jdsports()
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    sale, index = list(spider.start_requests())
    assert (sale.url, sale.meta["kind"]) == (SALE, "sale")
    # The sitemap answers first: discovery waits for the sale page.
    assert list(spider.parse_sitemap(sitemap(index, SITEMAP), source)) == []
    queue = list(spider.parse_sale(sale_page(sale), source))
    fetched = crawl(spider, source, queue)
    # Two of the three are not in the chosen sitemap at all.
    assert fetched == ON_SALE
    assert [record.product["url"] for record in state.records["jdsports"]] == ON_SALE


def test_a_sale_page_that_fails_does_not_hold_up_discovery() -> None:
    source = jdsports()
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    sale, index = list(spider.start_requests())
    assert list(spider.parse_sitemap(sitemap(index, SITEMAP), source)) == []
    failure = Failure(ConnectionRefusedError("refused"))
    failure.request = sale
    probes = spider.failed(failure)
    assert [request.url for request in probes] == SITEMAP[:2]  # the sitemap's own order


def test_a_refresh_or_a_given_url_reads_no_sale_page() -> None:
    source = jdsports()
    refresh = ProductSpider([source], CrawlState(), 3, mode="refresh")
    assert all(request.meta["kind"] != "sale" for request in refresh.start_requests())
    given = ProductSpider([source], CrawlState(), 3, {"jdsports": [ON_SALE[0]]})
    assert [request.url for request in given.start_requests()] == [ON_SALE[0]]


CCC_PRODUCT = "https://ccc.eu/hu/hu/p/bokacsizma-badura-c-kd039669-25-1-fekete-5907964522614"
CCC_OTHER = "https://ccc.eu/hu/hu/p/bokacsizma-lasocki-ceo-truck-100-mb-barna-5907964634867"
CCC_CATEGORY = "https://ccc.eu/hu/hu/c/noi/cipok/bokacsizmak"


def ccc_category() -> str:
    # ccc.eu category pages: a CollectionPage whose ItemList gives each product's
    # current price only, never its regular price.
    items = [
        {
            "@type": "ListItem",
            "position": position,
            "item": {
                "@type": "Product",
                "name": "Bokacsizma",
                "url": url,
                "image": "https://necom-cdn.ccc.eu/photos/5907964634867_1-public",
                "offers": {"@type": "Offer", "price": price, "priceCurrency": "HUF"},
            },
        }
        for position, (url, price) in enumerate(((CCC_PRODUCT, 19795), (CCC_OTHER, 26995)), 1)
    ]
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "CollectionPage", "url": CCC_CATEGORY, "name": "Bokacsizmák"},
            {"@type": "ItemList", "numberOfItems": 2, "itemListElement": items},
        ],
    }
    return f'<script type="application/ld+json">{json.dumps(graph)}</script>'


def answer(url: str, body: str) -> HtmlResponse:
    request = Request(url, meta={"kind": "product"})
    return HtmlResponse(url, body=body.encode(), encoding="utf-8", request=request)


def test_a_category_list_entry_never_replaces_the_product_page() -> None:
    product_page = (PAGES / "deal-ccc-product.html").read_text(encoding="utf-8")
    for order in ("product page first", "category page first"):
        state = CrawlState()
        spider = ProductSpider([SOURCES["ccc"]], state, 10)
        assert spider._reserve_product("ccc", CCC_PRODUCT)  # its own page is on the way
        pages = [answer(CCC_PRODUCT, product_page), answer(CCC_CATEGORY, ccc_category())]
        for response in pages if order == "product page first" else pages[::-1]:
            list(spider.parse_page(response, SOURCES["ccc"]))
        stored = sorted(
            (record.product["url"], record.product["original_price"])
            for record in state.records["ccc"]
        )
        assert stored == [(CCC_PRODUCT, "32995"), (CCC_OTHER, None)], order
        assert state.skipped["ccc"]["list entry for a product read from its own page"] == 1
