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


def _stored(tmp_path, records, how):
    """What the catalogue holds for each CCC product after a run's records are applied."""
    from fashion_finder_data.pipeline import ingest_records
    from fashion_finder_data.runner import observation
    from fashion_finder_data.scheduler import apply_batch
    from fashion_finder_data.storage import offer_rows, open_database

    database = open_database(tmp_path / how / "catalogue.sqlite3")
    if how == "local run":
        ingest_records(database, tmp_path / how, "ccc", records, archive=False)
    else:  # the scheduled run sends every record to the ingest API, in order
        apply_batch(database, [observation(record) for record in records])
    return sorted((row["source_url"], row["original_price_amount"]) for row in offer_rows(database))


def test_a_category_list_entry_never_replaces_the_product_page(tmp_path) -> None:
    product_page = (PAGES / "deal-ccc-product.html").read_text(encoding="utf-8")
    for order in ("product page first", "category page first"):
        state = CrawlState()
        spider = ProductSpider([SOURCES["ccc"]], state, 10)
        assert spider._reserve_product("ccc", CCC_PRODUCT)  # its own page is on the way
        pages = [answer(CCC_PRODUCT, product_page), answer(CCC_CATEGORY, ccc_category())]
        for response in pages if order == "product page first" else pages[::-1]:
            list(spider.parse_page(response, SOURCES["ccc"]))
        for how in ("local run", "through the API"):
            stored = _stored(tmp_path / order.replace(" ", "-"), state.records["ccc"], how)
            assert stored == [(CCC_PRODUCT, "32995"), (CCC_OTHER, None)], (order, how)


def test_a_list_entry_is_kept_while_its_product_page_is_only_scheduled(tmp_path) -> None:
    # The run may end before the page is read (time budget): the offer must not be lost.
    state = CrawlState()
    spider = ProductSpider([SOURCES["ccc"]], state, 10)
    assert spider._reserve_product("ccc", CCC_PRODUCT)
    list(spider.parse_page(answer(CCC_CATEGORY, ccc_category()), SOURCES["ccc"]))
    stored = _stored(tmp_path, state.records["ccc"], "local run")
    assert stored == [(CCC_PRODUCT, None), (CCC_OTHER, None)]


def test_category_pages_that_list_products_wait_for_the_likelier_product_shape() -> None:
    from fashion_finder_data.shape_learning import ShapeLearner

    # CCC (2026-12-19): its sitemap lists only category pages, whose ItemList holds
    # products, so a category probe can answer "product" before the /p/ probes do.
    products = [f"https://ccc.eu/hu/hu/p/bokacsizma-jenny-ceo-hy{n}-fekete" for n in range(6)]
    names = ("bokacsizmak", "csizmak", "bakancsok", "felcipok", "sneakers", "papucsok")
    categories = [f"https://ccc.eu/hu/hu/c/noi/cipok/{name}" for name in names]
    learner = ShapeLearner.from_urls(products + categories, first=set(products[:3]))
    probes = learner.next_urls(40)
    assert probes == [products[0], categories[0], products[1], categories[1]]
    learner.record(categories[0], found_product=True)
    assert learner.next_urls(40) == []  # the /p/ shape has not answered yet
    learner.record(products[0], found_product=True)
    learner.record(products[1], found_product=True)
    # The page linked from a sale page, the other products, then the categories.
    assert learner.next_urls(5) == [products[2], *products[3:], categories[2]]


def test_sale_linked_pages_of_every_product_shape_come_before_the_rest() -> None:
    from fashion_finder_data.shape_learning import ShapeLearner

    # New Balance (2026-12-19): sitemap products carry a photo; /akcio also links
    # products the chosen sitemap pages leave out, which form a sibling shape.
    listed = [
        f"https://newbalance.hu/ferfi_cipo_new_balance_m{n}_fekete" for n in range(1000, 1006)
    ]
    sale_only = [
        "https://newbalance.hu/gyermek_szandal_new_balance_sia750d3_rozsaszin",
        "https://newbalance.hu/gyerek_cipo_new_balance_nw327rf_narancssarga",
    ]
    ordered = [listed[3], *sale_only, *listed[:3], *listed[4:]]  # sale page links first
    learner = ShapeLearner.from_urls(
        ordered, with_images=set(listed), first={listed[3], *sale_only}
    )
    probes = learner.next_urls(40)
    assert probes == [listed[3], listed[0]]
    for url in probes:
        learner.record(url, found_product=True)
    assert learner.next_urls(40) == [*sale_only, listed[1], listed[2], listed[4], listed[5]]


def test_a_local_run_keeps_the_product_pages_record_when_a_list_entry_came_first(tmp_path):
    from datetime import UTC, datetime, timedelta

    from fashion_finder_data.pipeline import ingest_records
    from fashion_finder_data.schema import RawProductRecord
    from fashion_finder_data.storage import offer_rows, open_database

    # Both name the product the same way (same SKU), so the run keeps only one of them.
    seen = datetime.now(UTC) - timedelta(minutes=5)
    product = {"url": CCC_PRODUCT, "sku": "5907964522614", "name": "Bokacsizma"}
    listed = RawProductRecord(
        source_key="ccc",
        source_url=CCC_CATEGORY,
        fetched_at=seen,
        product={**product, "price": "19795", "currency": "HUF"},
    )
    own = RawProductRecord(
        source_key="ccc",
        source_url=CCC_PRODUCT,
        fetched_at=seen + timedelta(minutes=1),
        product={**product, "price": "19795", "original_price": "32995", "currency": "HUF"},
    )
    database = open_database(tmp_path / "catalogue.sqlite3")
    report = ingest_records(database, tmp_path, "ccc", [listed, own], archive=False)
    assert [row["original_price_amount"] for row in offer_rows(database)] == ["32995"]
    assert report["duplicates_in_run"] == 1
