"""Shops the 2026-12-19 browser round fixed: what each one needed from the collector.

ABOUT YOU keeps plain-text product sitemaps in a storage bucket and renders its
Product JSON-LD in the browser; Sportfactory writes links relative to a <base> tag;
Tisza Cipő's sitemap lists hundreds of removed pages beside its live ones.
"""

from __future__ import annotations

import pytest
from scrapy.http import HtmlResponse, Request, TextResponse, XmlResponse
from test_shop_discovery import product_page

from fashion_finder_data.collectors import CrawlState, ProductSpider, product_links, site_links
from fashion_finder_data.discovery import SitemapEntry, choose_child_sitemaps, parse_sitemap
from fashion_finder_data.shape_learning import ShapeLearner, url_shape
from fashion_finder_data.sources import SOURCES, _source, allowed_url

BUCKET = "https://storage.googleapis.com/ay-mit-mct-atmo-p_about_you_sitemaps/hu"


# ------------------------------------------------------------ plain-text sitemaps
def test_a_plain_text_sitemap_lists_its_pages() -> None:
    body = (
        b"https://www.aboutyou.hu/p/puma/rovid-szaru-sportcipok-suede-bloom-32191359\n"
        b"\n"
        b"https://www.aboutyou.hu/p/10days/farmer-32318783\r\n"
    )
    entries = parse_sitemap(body, f"{BUCKET}/sitemap-product-1.txt")
    assert [entry.url for entry in entries] == [
        "https://www.aboutyou.hu/p/puma/rovid-szaru-sportcipok-suede-bloom-32191359",
        "https://www.aboutyou.hu/p/10days/farmer-32318783",
    ]
    assert not any(entry.is_sitemap for entry in entries)


def test_an_xml_sitemap_after_a_byte_order_mark_is_still_xml() -> None:
    body = (
        b'\xef\xbb\xbf<?xml version="1.0"?><urlset '
        b'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b"<url><loc>https://www.jdsports.hu/tornacipok/7871-nike-air-max-95</loc></url></urlset>"
    )
    assert [entry.url for entry in parse_sitemap(body, "https://www.jdsports.hu/s.xml")] == [
        "https://www.jdsports.hu/tornacipok/7871-nike-air-max-95"
    ]


@pytest.mark.parametrize(
    "body",
    [
        b"<html><body>Az oldal nem tal\xc3\xa1lhat\xc3\xb3</body></html>",  # a soft 404
        b"Not found",
        b"https://shop.hu/a\nnot a url\n",
        b"",
    ],
)
def test_a_page_that_is_no_sitemap_is_refused(body: bytes) -> None:
    with pytest.raises(ValueError):
        parse_sitemap(body, "https://shop.hu/sitemap.xml")


# ------------------------------------------------------------ sitemap hosts
def bucket_shop(**extra) -> object:
    return _source(
        "ay",
        {
            "host": "aboutyou.hu",
            "hosts": ["www.aboutyou.hu"],
            "status": "auto",
            "market_paths": ["/p/"],
            "sitemaps": [f"{BUCKET}/sitemap-index.xml"],
            **extra,
        },
    )


def test_a_sitemap_in_a_storage_bucket_needs_its_host_listed() -> None:
    with pytest.raises(ValueError, match="not on the shop's own domain"):
        bucket_shop()
    with pytest.raises(ValueError, match="bare hostname"):
        bucket_shop(sitemap_hosts=["https://storage.googleapis.com/"])
    source = bucket_shop(sitemap_hosts=["storage.googleapis.com"])
    # The bucket serves sitemaps only: a product page there is never the shop's.
    assert not allowed_url(source, f"{BUCKET}/p/puma/sapka-32191359")
    spider = ProductSpider([source], CrawlState(), 3)
    assert "storage.googleapis.com" in spider.allowed_domains  # redirects there are followed


def test_browser_shop_reads_sitemaps_over_http_and_product_pages_in_chromium() -> None:
    # ABOUT YOU (2026-12-19): the index redirects to a bucket and lists .txt files;
    # Chromium would wrap them in its XML viewer, and only pages need rendering.
    source = SOURCES["aboutyou"]
    spider = ProductSpider([source], CrawlState(), 2, browser=True)
    start = list(spider.start_requests())
    assert [request.meta.get("playwright") for request in start] == [None]
    assert start[0].meta["conditional"] is True  # a sitemap may answer 304 in browser runs
    index_body = (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://www.aboutyou.hu/sitemap/hu/sitemap-brand-1.txt</loc></sitemap>"
        "<sitemap><loc>https://www.aboutyou.hu/sitemap/hu/sitemap-product-1.txt</loc></sitemap>"
        "</sitemapindex>"
    )
    index = XmlResponse(f"{BUCKET}/sitemap-index.xml", body=index_body.encode(), request=start[0])
    children = list(spider.parse_sitemap(index, source))
    assert children[0].url.endswith("sitemap-product-1.txt")  # product lists first
    assert all(request.meta.get("playwright") is None for request in children)
    products = [f"https://www.aboutyou.hu/p/puma/sapka-3219135{n}" for n in range(4)]
    listing = TextResponse(
        f"{BUCKET}/sitemap-product-1.txt",
        body="\n".join(products).encode(),
        encoding="utf-8",
        request=children[0],
    )
    pages = list(spider.parse_sitemap(listing, source))
    assert pages and {request.url for request in pages} <= set(products)
    assert all(request.meta["playwright"] is True for request in pages)


# ------------------------------------------------------------ links and <base>
BASE_PAGE = """<html><head><base href="https://sportfactory.hu/"></head><body>
<a href="ferfi/uj-termekek">Új</a>
<a href="noi-ruhazat/kabat/valencia-25fwa0001-0001-m.html">Valencia</a>
<a href="adserver.php?id=11884">banner</a>
</body></html>"""


def test_relative_links_resolve_against_the_pages_base_tag() -> None:
    # Sportfactory (2026-12-19) writes every link relative to <base href="/">; resolved
    # against the page address they became /noi/akcios-termekek/ferfi/... and 404ed.
    response = HtmlResponse(
        "https://sportfactory.hu/noi/akcios-termekek", body=BASE_PAGE.encode(), encoding="utf-8"
    )
    source = SOURCES["sportfactory"]
    assert site_links(response, source) == [
        "https://sportfactory.hu/ferfi/uj-termekek",
        "https://sportfactory.hu/noi-ruhazat/kabat/valencia-25fwa0001-0001-m.html",
    ]  # the banner counter only redirects
    configured = _source(
        "sf",
        {
            "host": "sportfactory.hu",
            "status": "auto",
            "market_paths": ["/"],
            "product_pattern": r"\.html$",
        },
    )
    assert product_links(response, configured, 5) == [
        "https://sportfactory.hu/noi-ruhazat/kabat/valencia-25fwa0001-0001-m.html"
    ]


# ------------------------------------------------------------ stale sitemaps
def test_capitalised_slugs_are_their_own_shape_in_the_same_family() -> None:
    assert url_shape("https://www.tiszacipo.hu/Compakt-Erdo", set()) == "/{S}"
    assert url_shape("https://www.tiszacipo.hu/feher-s", set()) == "/{s}"
    assert url_shape("https://x.hu/Sapka-12345.html", set()) == "/{S#}.html"
    assert url_shape("https://x.hu/2024", set()) == "/{n}"
    learner = ShapeLearner({}, {})
    assert learner.family("/{S#}.html +image") == learner.family("/{s}.html")


def test_a_stale_sitemap_does_not_hide_the_live_product_pages() -> None:
    # Tisza Cipő (2026-12-19): 1,320 sitemap URLs; the lowercase ones and some
    # capitalised ones answer 404, while /Compakt-Erdo-style pages hold the products.
    source = _source(
        "tiszacipo",  # records accept only real shop keys
        {
            "host": "tiszacipo.hu",
            "hosts": ["www.tiszacipo.hu"],
            "status": "auto",
            "market_paths": ["/"],
        },
    )
    base = "https://www.tiszacipo.hu"
    dead = [f"{base}/sinka-{size}" for size in range(36, 46)]
    removed = [f"{base}/Pulover-Zold", f"{base}/Farkas"]  # capitalised, yet gone
    live = [f"{base}/Compakt-{name}" for name in ("Erdo", "Mozi", "Tukor", "Azta", "Pince")]
    state = CrawlState()
    spider = ProductSpider([source], state, 3)
    queue = list(
        spider.parse_sitemap(_urlset(f"{base}/sitemap.xml", dead + removed + live), source)
    )
    fetched = []
    while queue:
        request = queue.pop(0)
        fetched.append(request.url)
        if request.url in live:
            body, status = product_page(request.url, request.url[-4:]), 200
        else:
            body, status = "<html><body>404</body></html>", 404
        answer = HtmlResponse(
            request.url, body=body.encode(), status=status, encoding="utf-8", request=request
        )
        queue += list(spider.parse_product(answer, source))
    assert len(state.records["tiszacipo"]) == 3
    assert state.product_shapes["tiszacipo"]["/{S}"][0] == 3
    assert state.errors.get("tiszacipo") is None
    assert len([url for url in fetched if url in dead]) <= 3  # three gone samples, then dropped


def _urlset(url: str, locs: list[str]) -> XmlResponse:
    body = (
        '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{loc}</loc></url>" for loc in locs)
        + "</urlset>"
    )
    return XmlResponse(url, body=body.encode(), request=Request(url, meta={"kind": "sitemap"}))


# ------------------------------------------------------------ new shops
def test_jd_sports_follows_only_its_product_sitemap() -> None:
    # The index of https://www.jdsports.hu/files/sitemap/HUN_hu/sitemap.xml, 2026-12-19.
    names = ("product_group", "product", "news_category", "news", "page", "store")
    entries = [
        SitemapEntry(f"https://www.jdsports.hu/files/sitemap/HUN_hu/{name}.xml", None, True)
        for name in names
    ]
    chosen = choose_child_sitemaps(entries, SOURCES["jdsports"].sitemap_follow, {}, 3)
    assert [entry.url.rsplit("/", 1)[-1] for entry in chosen] == ["product.xml"]


def test_a_family_whose_pages_were_all_gone_is_still_fresh_for_its_siblings() -> None:
    # Only pages that answered show what a family holds; removed pages show nothing, so
    # a sibling shape joins the next round instead of waiting behind every other family.
    base = "https://www.tiszacipo.hu"
    urls = (
        [f"{base}/sinka-{size}" for size in range(36, 42)]  # /{s#}: tried first, all gone
        + [f"{base}/Compakt-{name}" for name in ("Erdo", "Mozi")]  # /{S}: same family
        + [f"{base}/{a}/{b}" for a, b in (("x", "y"), ("u", "v"), ("q", "r"))]
        + [f"{base}/{a}/{b}/{c}" for a, b, c in (("x", "y", "z"), ("u", "v", "w"))]
        + [f"{base}/{a}/{b}/{c}/{d}" for a, b, c, d in (("x", "y", "z", "o"),)]
        + [f"{base}/{a}.php" for a in ("lista",)]
    )
    learner = ShapeLearner.from_urls(urls)
    first = learner.next_urls(20)
    assert not any("/Compakt-" in url for url in first)  # one shape per family per round
    for url in first:
        learner.record(url, False, gone="/sinka-" in url)
    second = learner.next_urls(20)
    assert any("/Compakt-" in url for url in second)
