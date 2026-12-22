"""A best-effort shop's products are found without per-shop configuration.

Two gaps made most best-effort shops fail in the 2026-12-19 survey: multi-country
brands list every country's sitemap (or only other countries'), and a sitemap
without a product filter mixes products with category and help pages.
"""

from __future__ import annotations

import json
from dataclasses import replace
from urllib.parse import urlsplit

import pytest
import scrapy
from scrapy.http import HtmlResponse, Request, TextResponse, XmlResponse

from fashion_finder_data.collectors import CrawlState, ProductSpider, site_links
from fashion_finder_data.discovery import SitemapEntry, choose_child_sitemaps, market_sitemaps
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
    spider.pending_sitemaps["deich"] = 1  # the index itself is in flight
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
    categories = [f"https://shop.hu/hu/noi/{name}/" for name in "abcdefghijklmnoqrstu"]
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


def test_an_index_of_other_countries_only_leads_to_a_walk_from_the_home_page() -> None:
    source = shop("calz", "calzedonia.com", "/hu/")
    state = CrawlState()
    spider = ProductSpider([source], state, 5)
    spider.pending_sitemaps["calz"] = 1  # the index itself is in flight
    root = sitemap(
        "https://www.calzedonia.com/sitemap_index.xml",
        ["https://www.calzedonia.com/it/sitemap_0-product.xml"],
        index=True,
    )
    walk = [request.url for request in spider.parse_sitemap(root, source)]
    assert walk == ["https://www.calzedonia.com/hu/"]
    assert state.errors.get("calz") is None
    assert state.skipped["calz"]["sitemap index lists only other countries"] == 1


def page(url: str, links: list[str]) -> HtmlResponse:
    body = "<html><body>" + "".join(f'<a href="{link}">x</a>' for link in links)
    return HtmlResponse(url, body=(body + "</body></html>").encode(), encoding="utf-8")


def test_site_links_keep_shop_pages_and_drop_the_rest() -> None:
    source = SOURCES["dorko"]  # dorko.hu; its links use both dorko.hu and www.dorko.hu
    links = site_links(
        page(
            "https://www.dorko.hu/",
            [
                "/noi-cipo",
                "/noi-cipo?sort=price",  # a sorted copy of the same category
                "https://dorko.hu/termek/dorko-sneaker-2001",
                "/termek.php?id=5",
                "/kosar",
                "/fiokom/belepes",
                "/aszf.html",
                "/en/shoes",  # another language
                "/media/banner.jpg",
                "https://www.facebook.com/dorko",
            ],
        ),
        source,
    )
    assert links == [
        "https://www.dorko.hu/noi-cipo",
        "https://dorko.hu/termek/dorko-sneaker-2001",
        "https://www.dorko.hu/termek.php?id=5",
    ]


def test_shop_without_product_sitemaps_is_walked_from_its_home_page() -> None:
    # Dorko (2026-12-19): no sitemap at /sitemap.xml and the other usual addresses.
    source = SOURCES["dorko"]
    state = CrawlState()
    spider = ProductSpider([source], state, 4)
    base = "https://www.dorko.hu"
    nav = ["/noi-cipo", "/ferfi-cipo", "/gyerek-cipo", "/kiegeszito", "/kosar", "/en/shoes"]
    queue = list(spider.parse_robots_sitemaps(robots(f"{base}/robots.txt", "", status=404), source))
    fetched = []
    while queue:
        request = queue.pop(0)
        fetched.append(request.url)
        path = urlsplit(request.url).path
        if request.meta["kind"] == "sitemap":
            answer = sitemap(request.url, [], status=404)
            answer = answer.replace(request=request)
            queue += list(spider.parse_sitemap(answer, source))
            continue
        if path.startswith("/termek/meret"):  # a size guide under the product path
            body = "<html><body>Mérettáblázat</body></html>"
        elif path.startswith("/termek/"):
            body = product_page(request.url, path[-4:])
        else:  # each category page shows one product of its own
            number = 1000 + len(fetched)
            links = [*nav, f"https://dorko.hu/termek/dorko-sneaker-{number}"]
            if path == "/gyerek-cipo":
                links.insert(-1, "/termek/meretek-9999")
            body = "".join(f'<a href="{link}">x</a>' for link in links)
        answer = HtmlResponse(request.url, body=body.encode(), encoding="utf-8", request=request)
        queue += list(spider.parse_page(answer, source))
    assert len(state.records["dorko"]) == 4
    assert state.errors.get("dorko") is None
    assert not [url for url in fetched if "/kosar" in url or "/en/" in url]
    assert "https://www.dorko.hu/termek/meretek-9999" in fetched
    assert state.errors.get("dorko") is None  # a size guide on a walk is no failure
    assert state.product_shapes["dorko"]["/termek/{s#}"] == [4, 1]
    assert state.skipped["dorko"]["no product sitemap: walking the shop from its home page"] == 1


def test_walk_reads_the_category_pages_that_give_the_most_new_links() -> None:
    from fashion_finder_data.shape_learning import ShapeLearner

    learner = ShapeLearner.for_walk(["https://shop.hu/"])
    [home] = learner.next_urls(5)
    learner.record(home, found_product=False)
    categories = [f"https://shop.hu/{name}" for name in ("noi", "ferfi", "gyerek")]
    learner.read(home, learner.add(categories))
    learner.add([f"https://shop.hu/a/{name}" for name in ("x", "y", "z")])
    probes = learner.next_urls(5)  # two pages of each shape
    for url in probes:
        learner.record(url, found_product=False)
    new_links = {"/noi": 6, "/ferfi": 0, "/a/x": 0, "/a/y": 0}
    for url in probes:
        learner.read(url, new_links[urlsplit(url).path])
    assert learner.next_urls(5) == []  # no product shape, nothing left to probe
    # /{s} pages gave 3 new links each, /a/{s} pages none: read the last /{s} page.
    assert learner.next_hub() == "https://shop.hu/gyerek"
    learner.record("https://shop.hu/gyerek", found_product=False)
    learner.read("https://shop.hu/gyerek", 0)
    # /a/z is left, but /a/{s} pages never gave a new link: the walk is over.
    assert learner.next_hub() is None


def test_walk_learns_the_fixed_path_segments_from_its_first_page() -> None:
    from fashion_finder_data.shape_learning import ShapeLearner

    learner = ShapeLearner.for_walk(["https://shop.hu/"])
    first = [
        f"https://shop.hu/{kind}/{name}" for kind in ("ruha", "kategoria") for name in "abcdef"
    ]
    learner.add(first)
    # Products and categories differ only by their first segment, so it is kept.
    assert learner.shape_of[first[0]] == "/ruha/{s}"
    assert learner.shape_of[first[6]] == "/kategoria/{s}"
    learner.add([f"https://shop.hu/ujdonsag/{name}" for name in "abcdefghijkl"])
    assert learner.shape_of["https://shop.hu/ujdonsag/a"] == "/{s}/{s}"  # learned once


def test_shop_whose_sitemap_holds_no_product_page_is_walked_next() -> None:
    # Jésuis Belle (2026-12-19): no page of its sitemap held a product.
    source = SOURCES["jesuisbelle"]
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    base = f"https://{source.hosts[0] if source.hosts else source.host}"
    urls = [f"{base}/{name}/" for name in ("akciok", "markak")] + [
        f"{base}/ruhak/{name}/" for name in ("nyari", "teli")
    ]
    spider.pending_sitemaps[source.key] = 1
    queue = list(spider.parse_sitemap(sitemap(f"{base}/sitemap.xml", urls), source))
    requested = []
    while queue:
        request = queue.pop(0)
        requested.append(request.url)
        if request.url == f"{base}/":
            break
        answer = HtmlResponse(
            request.url, body=CATEGORY.encode(), encoding="utf-8", request=request
        )
        queue += list(spider.parse_page(answer, source))
    assert requested[-1] == f"{base}/"  # every sitemap shape missed: walk from the home page
    assert len(requested) == 4  # the limit of 3 allows three probes
    assert state.errors.get(source.key) is None


def walk_home(spider: ProductSpider, source) -> scrapy.Request:
    """Answer robots.txt and the usual sitemap addresses with 404; return the walk's start."""
    base = f"https://{source.hosts[0]}"
    guesses = spider.parse_robots_sitemaps(robots(f"{base}/robots.txt", "", status=404), source)
    requests = []
    for request in guesses:
        answer = sitemap(request.url, [], status=404).replace(request=request)
        requests += spider.parse_sitemap(answer, source)
    [home] = requests
    return home


def test_a_redirected_page_answers_for_the_url_first_requested() -> None:
    # Dorko (2026-12-19): www.dorko.hu/ redirects to dorko.hu/.
    source = SOURCES["dorko"]
    spider = ProductSpider([source], CrawlState(), 3)
    home = walk_home(spider, source)
    assert home.url == "https://www.dorko.hu/"
    moved = home.replace(url="https://dorko.hu/", meta=home.meta | {"redirect_urls": [home.url]})
    body = '<a href="/termek/dorko-sneaker-1001">x</a><a href="/noi-cipo">y</a>'
    answer = HtmlResponse(moved.url, body=body.encode(), encoding="utf-8", request=moved)
    probes = [request.url for request in spider.parse_page(answer, source)]
    assert probes == ["https://dorko.hu/termek/dorko-sneaker-1001", "https://dorko.hu/noi-cipo"]
    assert spider.awaiting["dorko"] == set(probes)  # the home page has its answer


def test_requests_scrapy_drops_without_an_answer_do_not_stall_the_shop() -> None:
    # Astratex (2026-12-19): its sitemap redirects to xml.astratex.com, off the shop's
    # site; Scrapy drops that request and calls neither callback nor errback.
    source = SOURCES["astratex"]
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    kinds = [request.meta["kind"] for request in spider.start_requests()]
    assert kinds == ["home", "sitemap"]  # the home page is read for sale pages first
    resumed = spider._unblocked()
    assert [request.url for request in resumed] == ["https://astratex.hu/"]  # walk instead
    assert state.skipped["astratex"]["sitemap request lost without an answer"] == 1
    assert state.skipped["astratex"]["sale page lost without an answer"] == 1  # the home page
    assert spider.awaiting["astratex"] == {"https://astratex.hu/"}  # just asked: not lost
    assert state.errors.get("astratex") is None
    assert spider._unblocked() == []  # the home page is lost too: nothing left to try
    assert state.skipped["astratex"]["page request lost without an answer"] == 1
    assert state.errors["astratex"] == ["site walk read 0 pages without finding a product"]


def test_a_gift_card_page_teaches_the_product_shape_but_is_not_stored() -> None:
    # Dorko (2026-12-19): the first /{s#}.html pages a walk meets are gift cards.
    source = SOURCES["dorko"]
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    home = walk_home(spider, source)
    links = [f"/dorko-ajandekkartya-{value}.html" for value in (5000, 10000)] + [
        "/dorko-sneaker-fekete-1001.html"
    ]
    body = "".join(f'<a href="{link}">x</a>' for link in links)
    answer = HtmlResponse(home.url, body=body.encode(), encoding="utf-8", request=home)
    queue = list(spider.parse_page(answer, source))
    while queue:
        request = queue.pop(0)
        name = "Dorko ajándékkártya" if "ajandekkartya" in request.url else "Sneaker"
        body = product_page(request.url, request.url[-9:-5]).replace("Gyapjú kabát", name)
        answer = HtmlResponse(request.url, body=body.encode(), encoding="utf-8", request=request)
        queue += list(spider.parse_page(answer, source))
    [record] = state.records["dorko"]
    assert record.product["url"] == "https://www.dorko.hu/dorko-sneaker-fekete-1001.html"
    assert state.skipped["dorko"]["gift card"] == 2
    assert state.product_shapes["dorko"]["/{s#}.html"] == [3, 0]


def test_store_and_content_sitemaps_are_left_out_when_learning() -> None:
    # Tezenis's /hu/sitemap_index.xml (2026-12-19) lists no product file.
    base = "https://www.tezenis.com/hu"
    names = ["sitemap_0-category", "sitemap_1-content", "sitemap_2", "sitemap-tezenis-hu_stores_0"]
    entries = [SitemapEntry(f"{base}/{name}.xml", None, True) for name in names]
    chosen = choose_child_sitemaps(entries, None, {}, 3)
    assert [entry.url for entry in chosen] == [
        f"{base}/sitemap_0-category.xml",
        f"{base}/sitemap_2.xml",
    ]
    # A product list whose name also says "page" stays; with a filter set, it decides.
    paged = [SitemapEntry(f"{base}/product-pages.xml", None, True), *entries[1:2]]
    assert [entry.url for entry in choose_child_sitemaps(paged, None, {}, 3)] == [paged[0].url]
    assert len(choose_child_sitemaps(entries, "sitemap", {}, 5)) == 4
    # Nothing but such files: keep them rather than read nothing.
    assert len(choose_child_sitemaps(entries[1:2], None, {}, 3)) == 1


def test_help_and_account_pages_in_a_sitemap_are_never_probed() -> None:
    # Vinted's sitemap (2026-12-19) lists /help/52 beside its items.
    source = SOURCES["vinted"]
    spider = ProductSpider([source], CrawlState(), 3)
    spider.pending_sitemaps["vinted"] = 2  # another sitemap is still in flight
    base = "https://www.vinted.hu"
    urls = [f"{base}/help/52", f"{base}/member/login", f"{base}/items/11242453630-skirt"]
    assert list(spider.parse_sitemap(sitemap(f"{base}/sitemap.xml", urls), source)) == []
    assert list(spider.sitemap_candidates["vinted"]) == [f"{base}/items/11242453630-skirt"]


def test_a_sitemap_of_one_page_kind_is_tested_before_it_is_trusted() -> None:
    # One URL shape and no product among its pages: walk instead of failing.
    source = SOURCES["jesuisbelle"]
    state = CrawlState()
    spider = ProductSpider([source], state, 5)
    base = f"https://{source.hosts[0] if source.hosts else source.host}"
    urls = [f"{base}/ruhak/{name}/" for name in ("nyari", "teli", "oszi", "tavaszi")]
    spider.pending_sitemaps[source.key] = 1
    queue = list(spider.parse_sitemap(sitemap(f"{base}/sitemap.xml", urls), source))
    assert [request.url for request in queue] == urls[:2]  # two probes, not all four
    walk = []
    for request in queue:
        answer = HtmlResponse(
            request.url, body=CATEGORY.encode(), encoding="utf-8", request=request
        )
        walk += spider.parse_page(answer, source)
    assert [request.url for request in walk] == [f"{base}/"]
    assert state.errors.get(source.key) is None
