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


# ------------------------------------------------- sale pages found on the home page
# A made-up shop and synthetic pages: discovery finds the sale pages itself.
SHOP = "https://www.shop.hu"
HOME_LINKS = [
    ("/kosar", "Kosár"),
    ("/c/123", "Akciók"),  # only the text says sale
    ("/akcios-termekek", '<img src="/banner.jpg" alt="Téli akció">'),  # URL and alt text
    ("/noi/outlet", "Női"),  # only the URL says sale
    ("/learazas/", "LEÁRAZÁS -50%"),
    ("/termek/akcios-polo", "Akciós póló"),  # a product page (product_pattern)
    ("/akcios-noi-sapka-77", "Akciós női sapka 4 990 Ft"),  # a product card: a price
    ("/fiokom/akcioim", "Akcióim"),  # the customer's account
    ("https://www.other.hu/akcio", "Akció"),  # another site
    ("/blog/akcios-tippek", "Akciós tippek"),
    ("/akcios-katalogus.pdf", "Akciós katalógus"),
    ("/ajanlatkeres", "Ajánlatkérés"),  # a quote request, not offers
    ("/ujdonsagok", "Újdonságok"),
    ("/c/123#top", "Akciók"),  # the same page again
]
FOUND = [f"{SHOP}/akcios-termekek", f"{SHOP}/learazas/", f"{SHOP}/noi/outlet"]
LISTED = [f"{SHOP}/termek/modell-{n}" for n in range(1, 7)]  # the sitemap's products
ON_SALE_HERE = [f"{SHOP}/termek/sapka-1", f"{SHOP}/termek/sal-2"]  # not in the sitemap


def shop(**changes):
    from fashion_finder_data.sources import Source

    source = Source(
        "shop",
        "shop.hu",
        None,
        None,
        r"/termek/[a-z0-9-]+$",
        hosts=("www.shop.hu",),
        market_paths=("/",),
        status="auto",
        sitemaps=(f"{SHOP}/sitemap.xml",),
    )
    return replace(source, **changes)


def page(request: Request, links: list[tuple[str, str]], status: int = 200) -> HtmlResponse:
    body = "".join(f'<a href="{href}">{text}</a>' for href, text in links)
    return HtmlResponse(
        request.url,
        status=status,
        body=f"<html><body>{body}</body></html>".encode(),
        encoding="utf-8",
        request=request,
    )


def answer_all(spider: ProductSpider, queue: list[Request], pages: dict) -> list[str]:
    """Answer each request like the shop would; return the product pages fetched."""
    fetched = []
    while queue:
        request = queue.pop(0)
        if "/termek/" in request.url:
            fetched.append(request.url)
            response = product(request)
        else:
            response = page(request, pages.get(request.url, []))
        queue += list(request.callback(response, **request.cb_kwargs))
    return fetched


def test_sale_pages_on_the_home_page_are_ranked_and_other_links_ignored() -> None:
    from fashion_finder_data.collectors import sale_page_links

    home = page(Request(f"{SHOP}/"), HOME_LINKS)
    # URL and text say sale, then the URL alone, then the text alone; shallower first.
    assert sale_page_links(home, shop(), limit=10) == [*FOUND, f"{SHOP}/c/123"]


def test_sale_pages_found_on_the_home_page_are_read_before_the_sitemap() -> None:
    source = shop()
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    home, index = spider.start_requests()
    assert (home.url, home.meta["kind"], index.meta["kind"]) == (f"{SHOP}/", "home", "sitemap")
    assert list(spider.parse_sitemap(sitemap(index, LISTED), source)) == []  # waits
    sales = list(spider.parse_home(page(home, HOME_LINKS), source))
    assert [(request.url, request.meta["kind"]) for request in sales] == [
        (url, "sale") for url in FOUND
    ]
    assert state.sale_pages["shop"] == FOUND  # for the run report
    pages = {FOUND[0]: [(url, "x") for url in ON_SALE_HERE] + [("/kosar", "Kosár")]}
    fetched = answer_all(spider, sales, pages)
    assert fetched == [*ON_SALE_HERE, LISTED[0]]


def test_links_robots_txt_disallows_are_not_picked() -> None:
    from scrapy.robotstxt import ProtegoRobotParser

    source = shop()
    spider = ProductSpider([source], CrawlState(), 3)
    home, index = spider.start_requests()
    rules = b"User-agent: FashionFinderBot\nDisallow: /akcios\nDisallow: /termek/rejtett\n"
    spider._robots_parsed(robotparser=ProtegoRobotParser(rules, None), request=home)
    assert list(spider.parse_sitemap(sitemap(index, LISTED), source)) == []
    sales = list(spider.parse_home(page(home, HOME_LINKS), source))
    assert [request.url for request in sales] == [*FOUND[1:], f"{SHOP}/c/123"]
    # Nor are the sale page's own links that robots.txt disallows.
    hidden = [(f"{SHOP}/termek/rejtett-1", "x"), (ON_SALE_HERE[0], "x")]
    fetched = answer_all(spider, sales, {FOUND[1]: hidden})
    assert fetched == [ON_SALE_HERE[0], *LISTED[:2]]


def test_configured_sale_pages_win_and_a_shop_can_opt_out(tmp_path) -> None:
    import pytest

    from fashion_finder_data.sources import load_definitions

    configured = shop(sale_urls=(f"{SHOP}/sale",))
    requests = ProductSpider([configured], CrawlState(), 3).start_requests()
    assert [(request.url, request.meta["kind"]) for request in requests] == [
        (f"{SHOP}/sale", "sale"),
        (f"{SHOP}/sitemap.xml", "sitemap"),
    ]
    path = tmp_path / "sources.toml"
    shop_toml = '[sources.shop]\nhost = "shop.hu"\nstatus = "auto"\nmarket_paths = ["/"]\n'
    path.write_text(shop_toml + "sale_discovery = false\n", encoding="utf-8")
    opted_out = load_definitions(path)["shop"]
    kinds = [
        request.meta["kind"]
        for request in ProductSpider([opted_out], CrawlState(), 3).start_requests()
    ]
    assert kinds == ["robots-sitemaps"]
    path.write_text(shop_toml + 'sale_discovery = "no"\n', encoding="utf-8")
    with pytest.raises(TypeError, match="sale_discovery"):
        load_definitions(path)
    refresh = ProductSpider([shop()], CrawlState(), 3, mode="refresh")
    assert all(request.meta["kind"] != "home" for request in refresh.start_requests())


def test_a_home_page_that_fails_or_links_no_sale_page_does_not_hold_up_discovery() -> None:
    from scrapy.http import Response

    def failed(spider, home):
        failure = Failure(ConnectionRefusedError("refused"))
        failure.request = home
        return spider.failed(failure)

    answers = {
        "unreachable": failed,
        "HTTP 404": lambda spider, home: spider.parse_home(page(home, [], 404), shop()),
        "no sale link": lambda spider, home: spider.parse_home(
            page(home, HOME_LINKS[-2:-1]), shop()
        ),
        "not a web page": lambda spider, home: spider.parse_home(
            Response(home.url, body=b"\x89PNG", request=home), shop()
        ),
    }
    for case, answer in answers.items():
        state = CrawlState()
        spider = ProductSpider([shop()], state, 3)
        home, index = spider.start_requests()
        assert list(spider.parse_sitemap(sitemap(index, LISTED), shop())) == []
        probes = list(answer(spider, home))
        assert [request.url for request in probes] == LISTED[:3], case  # the sitemap's order
        assert state.sale_pages.get("shop", []) == [], case
