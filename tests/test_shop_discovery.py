"""A best-effort shop's products are found without per-shop configuration.

Two gaps made most best-effort shops fail in the 2026-12-19 survey: multi-country
brands list every country's sitemap (or only other countries'), and a sitemap
without a product filter mixes products with category and help pages.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from scrapy.http import HtmlResponse, Request, TextResponse, XmlResponse

from fashion_finder_data.collectors import CrawlState, ProductSpider
from fashion_finder_data.discovery import market_sitemaps
from fashion_finder_data.shape_learning import common_segments, url_shape
from fashion_finder_data.sources import SOURCES, _source


def shop(key: str, host: str, market: str = "/") -> object:
    return _source(
        key,
        {
            "name": key,
            "host": host,
            "hosts": [f"www.{host}"],
            "status": "auto",
            "market_paths": [market],
        },
    )


def robots(url: str, body: str, status: int = 200) -> TextResponse:
    return TextResponse(
        url,
        body=body.encode(),
        status=status,
        encoding="utf-8",
        request=Request(url, meta={"kind": "robots-sitemaps"}),
    )


def sitemap(url: str, locs: list[str], index: bool = False, status: int = 200) -> XmlResponse:
    tag, item = ("sitemapindex", "sitemap") if index else ("urlset", "url")
    body = (
        f'<?xml version="1.0"?><{tag} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<{item}><loc>{loc}</loc></{item}>" for loc in locs)
        + f"</{tag}>"
    )
    return XmlResponse(
        url,
        body=body.encode() if status == 200 else b"",
        status=status,
        request=Request(url, meta={"kind": "sitemap"}),
    )


def test_multi_country_shop_derives_its_hungarian_sitemap(tmp_path) -> None:
    # Calzedonia's robots.txt (2026-12-19) lists 14 countries, never Hungary;
    # /hu/sitemap_index.xml exists all the same.
    source = shop("calz", "calzedonia.com", "/hu/")
    state = CrawlState()
    spider = ProductSpider([source], state, 5)
    listed = "".join(
        f"Sitemap: https://www.calzedonia.com/{path}sitemap_index.xml\n"
        for path in ("", "it/", "cy/", "ee/")
    )
    requested = list(
        spider.parse_robots_sitemaps(
            robots("https://www.calzedonia.com/robots.txt", listed), source
        )
    )
    assert [request.url for request in requested] == [
        "https://www.calzedonia.com/sitemap_index.xml",  # no country named: kept
        "https://www.calzedonia.com/hu/sitemap_index.xml",  # derived from /it/
    ]
    # A derived address that does not exist is an answer, not a collection error.
    gone = sitemap("https://www.calzedonia.com/hu/sitemap_index.xml", [], status=404)
    list(spider.parse_sitemap(gone, source))
    assert state.errors.get("calz") is None
    assert state.skipped["calz"]["guessed sitemap address does not exist"] == 1


def test_sitemap_index_keeps_only_the_hungarian_country_file() -> None:
    # Deichmann's sitemap.xml indexes 21 countries (2026-12-19).
    source = shop("deich", "deichmann.com", "/hu-hu/")
    spider = ProductSpider([source], CrawlState(), 5)
    index = sitemap(
        "https://www.deichmann.com/sitemap.xml",
        [
            f"https://www.deichmann.com/{code}/{code}-sitemap-index.xml"
            for code in ("de-de", "de-at", "hu-hu", "cs-cz")
        ],
        index=True,
    )
    assert [request.url for request in spider.parse_sitemap(index, source)] == [
        "https://www.deichmann.com/hu-hu/hu-hu-sitemap-index.xml"
    ]


def test_shop_without_a_sitemap_line_tries_the_usual_addresses() -> None:
    source = shop("newbal", "newbalance.hu")
    for answer in (
        robots("https://www.newbalance.hu/robots.txt", "User-agent: *\n"),
        robots("https://www.newbalance.hu/robots.txt", "", status=404),
    ):
        spider = ProductSpider([source], CrawlState(), 5)
        assert [request.url for request in spider.parse_robots_sitemaps(answer, source)] == [
            "https://www.newbalance.hu/sitemap.xml",
            "https://www.newbalance.hu/sitemap_index.xml",
            "https://www.newbalance.hu/sitemap/sitemap.xml",
        ]


def test_single_market_shop_keeps_every_sitemap() -> None:
    urls = ["https://vinted.hu/sitemap-en.xml", "https://vinted.hu/sitemap-items.xml"]
    assert market_sitemaps(urls, ["/"]) == (urls, [])


def test_url_shapes_separate_products_from_other_pages() -> None:
    urls = [
        "https://www.deichmann.com/hu-hu/p/vty-sneaker-feher-52",
        "https://www.deichmann.com/hu-hu/p/graceland-balerina-1231",
        "https://www.deichmann.com/hu-hu/p/bobbi-shoes-csizma-77",
        "https://www.deichmann.com/hu-hu/noi/cipok",
    ]
    common = common_segments(urls)
    assert url_shape(urls[0], common) == "/hu-hu/p/{s#}"
    assert url_shape(urls[3], common) == "/hu-hu/{s}/{s}"
    assert url_shape("https://hu.triumph.com/stellina/10004741.html", set()) == "/{s}/{n}.html"


PRODUCT = '<html><head><script type="application/ld+json">{}</script></head><body></body></html>'
CATEGORY = '<html><body><a href="/termek/kabat-1001">Kabát</a></body></html>'


def product_page(url: str, sku: str) -> str:
    return PRODUCT.format(
        json.dumps(
            {
                "@context": "https://schema.org",
                "@type": "Product",
                "name": f"Gyapjú kabát {sku}",
                "sku": sku,
                "offers": {
                    "@type": "Offer",
                    "url": url,
                    "price": "19990",
                    "priceCurrency": "HUF",
                    "availability": "https://schema.org/InStock",
                },
            }
        )
    )


def test_learner_spends_the_run_on_product_pages_and_drops_other_shapes() -> None:
    # Mountex's sitemap (2026-12-19) mixes category pages with products, unfiltered.
    source = replace(SOURCES["mountex"], product_pattern=None)
    state = CrawlState()
    spider = ProductSpider([source], state, 4)
    base = f"https://{source.hosts[0] if source.hosts else source.host}"
    names = ("noi-kabatok", "ferfi-ingek", "cipok", "taskak", "sapkak", "salak", "ovek")
    categories = [f"{base}/kategoria/{name}" for name in names]
    products = [f"{base}/termek/gyapju-kabat-100{n}" for n in range(6)]
    first = spider.parse_sitemap(sitemap(f"{base}/sitemap.xml", categories + products), source)
    queue, fetched = list(first), []
    while queue:
        request = queue.pop(0)
        fetched.append(request.url)
        page = "/termek/" in request.url
        body = product_page(request.url, request.url[-4:]) if page else CATEGORY
        answer = HtmlResponse(request.url, body=body.encode(), encoding="utf-8", request=request)
        queue += list(spider.parse_page(answer, source))
    assert len([url for url in fetched if "/kategoria/" in url]) == 2  # two probes, then dropped
    # Probes that found no product do not use up the limit of 4 offers.
    assert len(state.records["mountex"]) == 4
    assert state.errors.get("mountex") is None  # a probe answer is not a failure
    assert state.product_shapes["mountex"] == {
        "/kategoria/{s}": [0, 2],
        "/termek/{s#}": [4, 0],
    }


def test_shop_with_only_a_category_list_starts_from_it() -> None:
    source = SOURCES["modivo"]  # no sitemap; category pages configured
    starts = [request.url for request in ProductSpider([source], CrawlState(), 5).start_requests()]
    assert starts == list(source.category_urls)


def test_probing_goes_four_families_at_a_time_and_waits_for_answers() -> None:
    from fashion_finder_data.shape_learning import ShapeLearner

    paths = {
        "/{s}": ["/rolunk", "/kapcsolat", "/szallitas", "/aszf"],
        "/{s#}": ["/akcio-1", "/akcio-2", "/akcio-3", "/akcio-4"],  # same family as /{s}
        "/{n}": ["/101", "/102", "/103", "/104"],
        "/{s}/{s}": ["/noi/kabat", "/ferfi/ing", "/gyerek/sapka", "/sport/cipo"],
        "/{s}/{s}/": ["/blog/tavasz/", "/blog/nyar/", "/hirek/osz/", "/hirek/tel/"],
        "/{s}/{n}.html": ["/cikk/100.html", "/cikk/200.html", "/cikk/300.html"],
    }
    learner = ShapeLearner.from_urls(
        [f"https://shop.hu{path}" for group in paths.values() for path in group]
    )
    # Shapes with an ID come first, then the larger groups.
    assert list(learner.queues) == [
        "/{s#}",
        "/{n}",
        "/{s}/{n}.html",
        "/{s}",
        "/{s}/{s}",
        "/{s}/{s}/",
    ]
    first = learner.next_urls(50)
    # 4 families, one probe each before the second; /{s} waits for its sibling /{s#}.
    assert [learner.shape_of[url] for url in first] == [
        "/{s#}",
        "/{n}",
        "/{s}/{n}.html",
        "/{s}/{s}",
    ] * 2
    assert learner.next_urls(50) == []  # no new round while probes are out
    for url in first:
        learner.record(url, found_product=False)
    second = learner.next_urls(50)
    assert [learner.shape_of[url] for url in second] == ["/{s}/{s}/"] * 2  # a new family
    for url in second:
        learner.record(url, found_product=True)
    # The rest of the product shape, then the sibling of a failed family, last.
    assert learner.next_urls(50) == [
        "https://shop.hu/hirek/osz/",
        "https://shop.hu/hirek/tel/",
        "https://shop.hu/rolunk",
        "https://shop.hu/kapcsolat",
    ]


@pytest.mark.parametrize("signal", ["none", "product word", "sitemap photo", "product sitemap"])
def test_groups_that_look_like_products_are_probed_before_larger_ones(signal: str) -> None:
    from fashion_finder_data.shape_learning import ShapeLearner

    # Calzedonia: 2000 category pages outnumber 441 products in its sitemaps.
    categories = [f"https://shop.hu/hu/noi/{name}/" for name in "abcdefghijklmnopqrst"]
    folder = "product/" if signal == "product word" else ""
    products = [f"https://shop.hu/hu/{folder}{name}.html" for name in ("kabat", "sapka", "sal")]
    learner = ShapeLearner.from_urls(
        categories + products,
        with_images=set(products) if signal == "sitemap photo" else None,
        from_product_lists=set(products) if signal == "product sitemap" else None,
    )
    first = learner.next_urls(1)
    assert first == (categories[:1] if signal == "none" else products[:1])


def test_a_sitemap_listed_twice_is_fetched_once_and_products_are_probed_first() -> None:
    # Calzedonia (2026-12-19): /hu/ and /hu/en/ index the same files. Scrapy drops a
    # repeated request silently, so the shop used to wait for it and fetch no product.
    # Product URLs are bare names here, so only the sitemap's name marks them.
    source = shop("calz", "calzedonia.com", "/hu/")
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    base = "https://www.calzedonia.com/hu"
    listed = f"Sitemap: {base}/sitemap_index.xml\nSitemap: {base}/en/sitemap_index.xml\n"
    list(
        spider.parse_robots_sitemaps(
            robots("https://www.calzedonia.com/robots.txt", listed), source
        )
    )
    children = [f"{base}/sitemap_0-product.xml", f"{base}/sitemap_2-category.xml"]
    first = spider.parse_sitemap(sitemap(f"{base}/sitemap_index.xml", children, index=True), source)
    assert [request.url for request in first] == children
    again = spider.parse_sitemap(
        sitemap(f"{base}/en/sitemap_index.xml", children, index=True), source
    )
    assert list(again) == []
    assert state.skipped["calz"]["sitemap index repeats sitemaps already requested"] == 1
    products = [f"{base}/{name}.html" for name in ("kabat", "sapka", "sal")]
    categories = [f"{base}/noi/{name}/" for name in "abcdefghij"]
    assert list(spider.parse_sitemap(sitemap(children[0], products), source)) == []
    probes = list(spider.parse_sitemap(sitemap(children[1], categories), source))
    assert probes[0].url == products[0]  # the 10 category pages wait


def test_one_product_page_vouches_for_its_sibling_shapes() -> None:
    from fashion_finder_data.shape_learning import ShapeLearner

    numbered = [f"https://shop.hu/p/kabat-{n}" for n in range(5)]
    plain = [f"https://shop.hu/p/{name}" for name in ("sapka", "sal", "ov", "kesztyu")]
    learner = ShapeLearner.from_urls(numbered + plain)
    probes = learner.next_urls(50)
    assert probes == numbered[:2]  # only /p/{s#} is probed; /p/{s} is its sibling
    for url in probes:
        learner.record(url, found_product=True)
    # All of /p/{s} is fetched as products at once, not two probes first.
    assert learner.next_urls(50) == numbered[2:] + plain


def test_dotted_slugs_are_not_file_types() -> None:
    # Sportisimo (2026-12-19): "salomon-x-ultra-4.0-w" split one shop into ~120 shapes.
    shapes = {
        url_shape(f"https://www.sportisimo.hu/obuv/{slug}/{n}/", set())
        for slug, n in (("salomon-x-ultra-4.0-w", 1), ("speedcross-6.0-gtx", 2), ("bota", 3))
    }
    assert shapes == {"/{s}/{s}/{n}/"}  # one shape, not one per dotted slug


def test_a_probe_the_shop_never_answered_is_not_counted_as_a_miss() -> None:
    from scrapy.exceptions import IgnoreRequest
    from twisted.python.failure import Failure

    source = replace(SOURCES["mountex"], product_pattern=None)
    state = CrawlState()
    spider = ProductSpider([source], state, 4)
    urls = [f"https://mountex.hu/kategoria/{n}" for n in "abcdefg"] + [
        f"https://mountex.hu/termek/kabat-100{n}" for n in range(6)
    ]
    probes = list(spider.parse_sitemap(sitemap("https://mountex.hu/sitemap.xml", urls), source))
    failure = Failure(IgnoreRequest("request budget reached"))
    failure.request = probes[0]
    assert spider.failed(failure) == []  # nothing more is asked of a spent budget
    learner = spider.learners["mountex"]
    assert learner.misses[learner.shape_of[probes[0].url]] == 0
    assert probes[0].url not in spider.scheduled_products["mountex"]


def test_an_index_of_other_countries_only_is_skipped_quietly() -> None:
    source = shop("calz", "calzedonia.com", "/hu/")
    state = CrawlState()
    spider = ProductSpider([source], state, 5)
    root = sitemap(
        "https://www.calzedonia.com/sitemap_index.xml",
        ["https://www.calzedonia.com/it/sitemap_0-product.xml"],
        index=True,
    )
    assert list(spider.parse_sitemap(root, source)) == []
    assert state.errors.get("calz") is None
