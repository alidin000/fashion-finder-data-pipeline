"""Polite, robots-aware HTTP collection for Hungarian storefronts.

Discovery comes from category listings (with pagination), sitemaps or a refresh
plan; extraction from the LPP embedded listing, H&M category cards, a Shopify or
WooCommerce JSON product list, or the generic schema.org extractor in
``structured_data``. Politeness and access control live in
``politeness``; resumable state in ``crawl_state``.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

import scrapy
from scrapy import signals
from scrapy.crawler import Crawler, CrawlerProcess
from scrapy.exceptions import DontCloseSpider, IgnoreRequest
from scrapy.http import Response, TextResponse
from scrapy.utils.reactor import is_reactor_installed
from scrapy_playwright.page import PageMethod

from .category_mapping import category_from_slug_extended, map_category
from .crawl_state import CrawlStore, instant, product_key
from .discovery import (
    FALLBACK_SITEMAPS,
    PRIORITY_NEW,
    PRODUCT_SITEMAP,
    RefreshCandidate,
    choose_child_sitemaps,
    is_other_market,
    market_sitemaps,
    next_listing_page,
    page_number,
    parse_sitemap,
    prioritise,
    sitemaps_from_robots,
    with_page,
    without_page,
)
from .image_selection import rank_images
from .normalisation import clean_text
from .politeness import (
    Telemetry,
    default_delay_seconds,
    min_delay_seconds,
    polite_settings,
    politeness_off,
)
from .schema import RawProductRecord, parse_money, utc_now
from .shape_learning import ShapeLearner
from .sources import (
    CRAWL_SOURCES,
    JSON_LISTINGS,
    ROBOTS_TOKEN,
    SOURCES,  # noqa: F401 - compatibility for existing callers
    USER_AGENT,  # noqa: F401 - compatibility for existing callers
    Source,
    allowed_url,
    user_agent,
)
from .structured_data import MISSING, extract, same_page
from .taxonomy import fold

MAX_LIMIT = 60_000
MAX_REQUESTS = 5_000
# Requests open at once over all shops of a run. Scrapy's default of 16 held 40 shops at
# 16 pages a second together (0.8 s a page); with 64 they read 32, each at its own pace.
MAX_OPEN_REQUESTS = 64
MODES = ("auto", "listing", "sitemap", "refresh")
ASYNCIO_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"
NOTHING_PLANNED = "plan has nothing to fetch"
LISTING_TIMEOUT_SECONDS = 90  # cumulative LPP pages can be tens of megabytes

LPP_CATALOGUE = "window.getCatalogData"
LPP_PRODUCTS = re.compile(r"\n\s*products\s*:\s*(?=\[)")
LPP_PAGING_KEYS = ("page", "maxPage", "pageSize", "startSize", "currentSize", "productsQuantity")

# Option and attribute names that hold sizes or colours in shop JSON (lower case).
SIZE_OPTIONS = frozenset({"méret", "meret", "size", "cipőméret", "ruhaméret"})
COLOUR_OPTIONS = frozenset({"szín", "szin", "color", "colour", "színek"})
GIFT_CARD = re.compile(
    r"gift[\s-]*card|aj[aá]nd[eé]k[\s-]*k[aá]rtya|aj[aá]nd[eé]k[\s-]*utalv[aá]ny", re.IGNORECASE
)
# cdn.shopify.com/s/files/1/0917/1848/4349/files/x.jpg is served on the shop's own
# domain as /cdn/shop/files/x.jpg; the photo index only keeps shop-domain photos.
SHOPIFY_CDN = re.compile(r"^https://cdn\.shopify\.com/s/files/(?:\d+/)+(files|products)/(.+)$")


def listing_category(source: Source, url: str) -> str | None:
    """Category key of a listing page from configured paths or its URL slug."""
    if re.search(source.product_pattern or r"(?!)", url, re.IGNORECASE):
        return None
    path = urlsplit(url).path.rstrip("/")
    for prefix, category in source.category_paths.items():
        if path == prefix or path.startswith(prefix + "/"):
            return category or None
    return category_from_slug_extended(path.rsplit("/", 1)[-1], source.slug_categories)


def source_for_page(source: Source, url: str) -> Source:
    if source.listing != "lpp":
        return source
    return replace(source, category=listing_category(source, url))


def product_links(
    response: Response, source: Source, limit: int, excluded: set[str] | None = None
) -> list[str]:
    if source.product_pattern is None:
        raise ValueError("feed-only sources have no page parser")
    if source.card_selector:
        candidates = response.css(source.card_selector).getall()
    else:
        candidates = response.css("a::attr(href)").getall()
    links: list[str] = []
    seen: set[str] = set()
    for href in candidates:
        url = response.urljoin(href)  # honours <base href>, as a browser does
        if not allowed_url(source, url) or not re.search(
            source.product_pattern, url, re.IGNORECASE
        ):
            continue
        if url not in seen and (excluded is None or url not in excluded):
            seen.add(url)
            links.append(url)
        if len(links) >= limit:
            break
    return links


# Path segments of pages that never list products: account, cart, help and legal pages.
NOT_SHOP_PAGES = frozenset(
    {
        "adserver",  # Sportfactory's banner click counter: redirects, never a page
        "kosar",
        "cart",
        "checkout",
        "penztar",
        "login",
        "belepes",
        "bejelentkezes",
        "regisztracio",
        "register",
        "account",
        "customer",
        "fiok",
        "fiokom",
        "profil",
        "wishlist",
        "kivansaglista",
        "kedvencek",
        "kapcsolat",
        "contact",
        "aszf",
        "adatvedelem",
        "adatkezeles",
        "privacy",
        "cookie",
        "cookies",
        "blog",
        "hirek",
        "news",
        "karrier",
        "career",
        "careers",
        "gyik",
        "faq",
        "szallitas",
        "shipping",
        "visszakuldes",
        "returns",
        "impresszum",
        "rolunk",
        "about",
        "help",
        "segitseg",
        "uzletek",
        "uzletkereso",
        "stores",
        "store-locator",
        "kereses",
        "search",
        "hirlevel",
        "newsletter",
        "oldalterkep",
        "sitemap",
        "logout",
        "kijelentkezes",
        "compare",
        "osszehasonlitas",
        "wp-admin",
        "wp-content",
        "wp-json",
        "feed",
        "author",
        "leiras",
    }
)
ASSET_PATH = re.compile(
    r"\.(jpe?g|png|gif|webp|avif|svg|ico|css|js|pdf|zip|xml|json|txt|mp4|woff2?)$", re.IGNORECASE
)
DYNAMIC_PATH = re.compile(r"\.(php|aspx?|jsp)$", re.IGNORECASE)


def site_links(response: Response, source: Source) -> list[str]:
    """Links on a page to other storefront pages that may list or be products.

    Query strings are dropped (filters and sort orders repeat a category), except on
    script URLs such as product.php?id=5; other countries' pages and account, cart,
    help and legal pages are left out.
    """
    links: list[str] = []
    for href in response.css("a::attr(href)").getall():
        try:
            # Sportfactory's links are relative to <base href="https://sportfactory.hu/">.
            parts = urlsplit(response.urljoin(href.strip()))
        except ValueError:
            continue
        query = parts.query if DYNAMIC_PATH.search(parts.path) else ""
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
        if not allowed_url(source, url) or ASSET_PATH.search(parts.path):
            continue
        if not_shop_page(url) or is_other_market(url):
            continue
        links.append(url)
    return list(dict.fromkeys(links))


def not_shop_page(url: str) -> bool:
    """An account, cart, help, legal or blog page: never a product, never a category."""
    path = urlsplit(url).path
    return bool(
        {segment.lower().rsplit(".", 1)[0] for segment in path.split("/") if segment}
        & NOT_SHOP_PAGES
    )


# Words (accents folded) that name a sale or offers page, matched as whole words of a
# link's text or URL: akció/akciós/akciók, leárazás, leértékelt, kiárusítás,
# árzuhanás, árcsökkentés, outlet, ajánlatok, kedvezmények and English sale words.
# Single words that also name other pages are left out: "ajánlat" (a quote request),
# "kedvezmény" (loyalty and bulk-buying pages).
SALE_WORD = re.compile(
    r"(?:akcio|learaz|leertekel|kiarusit|arzuhan|arcsokkent|outlet)[a-z]*"
    r"|ajanlatok|ajanlataink|kedvezmenyek|kedvezmenyes|sale|offers?|deals?"
)
# Discovery reads this many sale pages found on a home page, at most.
MAX_FOUND_SALE_PAGES = 3
# A link whose text names a price ("Akciós póló 4 990 Ft") is a product card.
PRICE_TEXT = re.compile(r"\d\s*(?:ft|huf)\b")


def says_sale(text: str) -> bool:
    """Whether the text holds a sale word (accents and case folded)."""
    return any(SALE_WORD.fullmatch(word) for word in re.findall(r"[a-z0-9]+", fold(text)))


def sale_page_links(
    response: Response,
    source: Source,
    allowed: Callable[[str], bool] | None = None,
    limit: int = MAX_FOUND_SALE_PAGES,
) -> list[str]:
    """The shop's own sale pages a home page links, best first.

    A link counts when its URL or its text says sale (``says_sale``). One whose URL
    says so ranks above one whose text alone does, then the shallower path, then
    the first on the page. Links must be the shop's own storefront pages
    (``allowed_url``), allowed by ``allowed(url)`` (robots.txt), and not a product
    (``product_pattern``, or a card that names a price), asset, other-market,
    account, cart, help or blog page. The query is kept only when it says sale
    (``?filter=sale``) or the path is a script (``list.php?id=5``).
    """
    if not isinstance(response, TextResponse):
        return []
    found: dict[str, tuple[int, int, int]] = {}
    for position, anchor in enumerate(response.css("a[href]")):
        try:
            parts = urlsplit(response.urljoin(anchor.attrib["href"].strip()))
        except ValueError:
            continue
        query = parts.query if says_sale(parts.query) or DYNAMIC_PATH.search(parts.path) else ""
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
        if (
            not allowed_url(source, url)
            or ASSET_PATH.search(parts.path)
            or not_shop_page(url)
            or is_other_market(url)
            or (source.product_pattern and re.search(source.product_pattern, url, re.IGNORECASE))
        ):
            continue
        text = " ".join(
            [
                *anchor.xpath(".//text()").getall(),
                anchor.attrib.get("title", ""),
                anchor.attrib.get("aria-label", ""),
                *anchor.css("img::attr(alt)").getall(),
            ]
        )
        if PRICE_TEXT.search(fold(text)):
            continue
        in_url, in_text = says_sale(f"{parts.path} {query}"), says_sale(text)
        if not in_url and not in_text:
            continue
        rank = (-(2 * in_url + in_text), parts.path.count("/"), position)
        if url not in found or rank < found[url]:
            found[url] = rank
    ranked = sorted(found, key=found.__getitem__)
    return [url for url in ranked if allowed is None or allowed(url)][:limit]


def extract_hm_cards(
    response: Response, source: Source, limit: int, excluded: set[str] | None = None
) -> list[RawProductRecord]:
    """Read complete H&M offers from public category cards without product requests."""
    records: list[RawProductRecord] = []
    seen: set[str] = set()
    for card in response.css("article[data-articlecode]"):
        url = urljoin(response.url, card.css('a[href*="productpage."]::attr(href)').get() or "")
        sku = card.attrib.get("data-articlecode")
        name = card.css('a[href*="productpage."]::attr(title)').get()
        prices = card.xpath('.//span[contains(normalize-space(text()), "Ft")]/text()').getall()
        prices = [price.strip() for price in prices if price.strip()]
        if (
            not allowed_url(source, url)
            or not re.search(source.product_pattern, url, re.IGNORECASE)
            or not sku
            or not name
            or len(prices) != 1
            or url in seen
            or (excluded is not None and url in excluded)
        ):
            continue
        image = card.css("img::attr(data-src)").get() or card.css("img::attr(src)").get()
        seen.add(url)
        records.append(
            RawProductRecord(
                source_key="hm",
                market_code="HU",
                source_url=response.url,
                fetched_at=utc_now(),
                adapter_version="hm-category-v1",
                product={
                    "url": url,
                    "sku": sku,
                    "name": name,
                    "category": source.category,
                    "price": prices[0],
                    "currency": "HUF",
                    "images": [image] if image and image.startswith("https://") else [],
                },
            )
        )
        if len(records) >= limit:
            break
    return records


def lpp_catalogue(response: Response) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Read the product list and paging numbers an LPP category page embeds."""
    text = response.text
    start = text.find(LPP_CATALOGUE)
    match = LPP_PRODUCTS.search(text, start) if start >= 0 else None
    if match is None:
        raise ValueError("no embedded storefront catalogue")
    try:
        products, _ = json.JSONDecoder(parse_float=Decimal).raw_decode(text, match.end())
    except json.JSONDecodeError as exc:
        raise ValueError("malformed embedded storefront catalogue") from exc
    products = products if isinstance(products, list) else []
    paging = {}
    for key in LPP_PAGING_KEYS:
        found = re.compile(rf"\n\s*{key}\s*:\s*(\d+)\s*,").search(text, start)
        if found:
            paging[key] = int(found[1])
    return [item for item in products if isinstance(item, dict)], paging


def lpp_record(item: dict[str, Any], source: Source, page_url: str) -> RawProductRecord:
    url = urljoin(page_url, str(item.get("url") or ""))
    if not allowed_url(source, url) or not re.search(
        source.product_pattern or "", url, re.IGNORECASE
    ):
        raise ValueError("product URL is outside the Hungarian storefront")
    currency = item.get("currency")

    def first(*keys: str) -> Any:
        # An explicit null must fall back to the next field, not end the lookup.
        return next((item[key] for key in keys if item.get(key) is not None), None)

    price = first("minQtyFinalPrice", "final_price")
    regular = first("minQtyRegularPrice", "price")
    try:
        discounted = parse_money(regular, currency) > parse_money(price, currency)
    except (TypeError, ValueError):
        discounted = False
    images = []
    for photo in item.get("gallery") or []:
        if not isinstance(photo, dict) or photo.get("type") != "photo":
            continue
        original = (photo.get("sizes") or {}).get("original")
        if isinstance(original, str) and original.startswith("https://"):
            images.append(original)
    sizes = [size for size in item.get("sizes") or [] if isinstance(size, dict)]
    stock = [size.get("stock") for size in sizes]
    availability = (
        "in_stock"
        if any(flag is True for flag in stock)  # `True in [1]` is also true
        else "out_of_stock"
        if stock and all(flag is False for flag in stock)
        else "unknown"
    )
    options = [option for option in item.get("colorOptions") or [] if isinstance(option, dict)]
    colours = [
        option["color"]["name"]
        for option in options
        if option.get("sku") == item.get("sku")
        and isinstance(option.get("color"), dict)
        and option["color"].get("name")
    ]
    # Every colour of one model lists the same colour options, so the smallest SKU
    # among them is a stable group key without assuming how LPP builds SKUs.
    group_skus = sorted({str(option["sku"]) for option in options if option.get("sku")})
    merchant = item.get("merchant")
    return RawProductRecord(
        source_key=source.key,
        market_code="HU",
        source_url=page_url,
        fetched_at=utc_now(),
        adapter_version="lpp-catalogue-v2",
        product={
            "url": url,
            "sku": item.get("sku"),
            "item_group_id": f"colours:{group_skus[0]}" if len(group_skus) > 1 else None,
            "name": item.get("name"),
            "brand": merchant.get("name") if isinstance(merchant, dict) else None,
            "category": source.category,
            "price": price,
            "currency": currency,
            "original_price": regular if discounted else None,
            "images": rank_images(images),
            "colours": colours,
            "sizes": [size["sizeName"] for size in sizes if size.get("sizeName")],
            "availability": availability,
            "_source_payload": {
                key: item[key]
                for key in ("id", "sku", "name", "url", "currency", "final_price", "price", "sizes")
                if key in item
            },
        },
    )


def _named(groups: list[dict[str, Any]], names: frozenset[str], values_key: str) -> list[str]:
    """Values of the first option/attribute whose name is one of ``names``."""
    for group in groups:
        if str(group.get("name") or "").strip().casefold() in names:
            values = group.get(values_key) or []
            return [
                str(value.get("name") if isinstance(value, dict) else value)
                for value in values
                if value not in (None, "")
            ]
    return []


def shopify_image(url: Any, origin: str) -> str | None:
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    match = SHOPIFY_CDN.match(url)
    return f"{origin}/cdn/shop/{match[1]}/{match[2]}" if match else url


def shopify_record(item: dict[str, Any], source: Source, page_url: str) -> RawProductRecord:
    """One offer from a ``/products.json`` entry: one record per product, not per size."""
    parts = urlsplit(page_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    handle = str(item.get("handle") or "").strip()
    if not handle:
        raise ValueError("product has no handle")
    url = f"{origin}/products/{handle}"
    if not allowed_url(source, url):
        raise ValueError("product URL is outside the Hungarian storefront")
    if GIFT_CARD.search(f"{item.get('product_type') or ''} {item.get('title') or ''}"):
        raise ValueError("gift card, not a product")
    currency = source.extraction["currency"]
    variants = [variant for variant in item.get("variants") or [] if isinstance(variant, dict)]
    priced = []
    for variant in variants:
        amount = parse_money(variant.get("price"), currency)
        if amount is not None:
            priced.append((not variant.get("available"), amount, variant))
    if not priced:
        raise ValueError("product has no priced variant")
    # The cheapest variant that can be bought; the cheapest overall when none can.
    _, price, chosen = min(priced, key=lambda entry: (entry[0], entry[1]))
    try:
        regular = parse_money(chosen.get("compare_at_price"), currency)
    except (TypeError, ValueError):
        regular = None
    available = [bool(variant.get("available")) for variant in variants]
    options = [option for option in item.get("options") or [] if isinstance(option, dict)]
    product_type = clean_text(item.get("product_type"))
    label, category_key = map_category(
        product_category=product_type,
        listing_category=source.category,
        product_name=clean_text(item.get("title")),
    )
    images = [shopify_image(photo.get("src"), origin) for photo in item.get("images") or []]
    return RawProductRecord(
        source_key=source.key,
        market_code="HU",
        source_url=page_url,
        fetched_at=utc_now(),
        adapter_version="shopify-products-json-v1",
        product={
            "url": url,
            "sku": str(item["id"]) if item.get("id") is not None else None,
            "name": item.get("title"),
            "brand": item.get("vendor") or source.extraction.get("brand"),
            "category": label or product_type,
            "category_key": category_key,
            "description": clean_text(item.get("body_html")),
            "price": str(price),
            "currency": currency,
            "original_price": str(regular) if regular is not None and regular > price else None,
            "images": [image for image in images if image],
            "colours": _named(options, COLOUR_OPTIONS, "values"),
            "sizes": _named(options, SIZE_OPTIONS, "values"),
            "availability": "in_stock"
            if any(available)
            else "out_of_stock"
            if available
            else "unknown",
        },
    )


def woo_record(item: dict[str, Any], source: Source, page_url: str) -> RawProductRecord:
    """One offer from a WooCommerce Store API product (``/wp-json/wc/store/v1/products``)."""
    url = str(item.get("permalink") or "")
    if not allowed_url(source, url) or (
        source.product_pattern and not re.search(source.product_pattern, url, re.IGNORECASE)
    ):
        raise ValueError("product URL is outside the Hungarian storefront")
    prices = item.get("prices") if isinstance(item.get("prices"), dict) else {}
    currency = prices.get("currency_code") or source.extraction.get("currency")
    minor = int(prices.get("currency_minor_unit") or 0)

    def amount(key: str) -> Decimal | None:
        raw = prices.get(key)
        if raw in (None, ""):
            return None
        return Decimal(str(raw)).scaleb(-minor)  # "19990" with minor unit 2 is 199.90

    price, regular = amount("price"), amount("regular_price")
    if price is None:
        raise ValueError("product has no price")
    attributes = [entry for entry in item.get("attributes") or [] if isinstance(entry, dict)]
    categories = [
        clean_text(entry.get("name"))
        for entry in item.get("categories") or []
        if isinstance(entry, dict) and entry.get("name")
    ]
    brands = [entry.get("name") for entry in item.get("brands") or [] if isinstance(entry, dict)]
    name = clean_text(item.get("name"))
    if GIFT_CARD.search(" ".join([name or "", *[category or "" for category in categories]])):
        raise ValueError("gift card, not a product")
    label, category_key = map_category(
        breadcrumbs=[category for category in categories if category],
        listing_category=source.category,
        product_name=name,
    )
    in_stock = item.get("is_in_stock")
    return RawProductRecord(
        source_key=source.key,
        market_code="HU",
        source_url=page_url,
        fetched_at=utc_now(),
        adapter_version="woocommerce-store-api-v1",
        product={
            "url": url,
            "sku": item.get("sku") or (str(item["id"]) if item.get("id") is not None else None),
            "name": name,
            "brand": next((brand for brand in brands if brand), None)
            or source.extraction.get("brand"),
            "category": label,
            "category_key": category_key,
            "description": clean_text(item.get("short_description") or item.get("description")),
            "price": str(price),
            "currency": currency,
            "original_price": str(regular) if regular is not None and regular > price else None,
            "images": [
                photo["src"]
                for photo in item.get("images") or []
                if isinstance(photo, dict) and str(photo.get("src") or "").startswith("https://")
            ],
            "colours": _named(attributes, COLOUR_OPTIONS, "terms"),
            "sizes": _named(attributes, SIZE_OPTIONS, "terms"),
            "availability": "in_stock"
            if in_stock is True
            else "out_of_stock"
            if in_stock is False
            else "unknown",
        },
    )


def json_page_items(response: Response, listing: str) -> list[dict[str, Any]]:
    """Product entries from one Shopify or WooCommerce JSON page."""
    try:
        data = json.loads(response.body)
    except ValueError as exc:
        raise ValueError(f"{listing} product list is not JSON") from exc
    items = data.get("products") if listing == "shopify" and isinstance(data, dict) else data
    if not isinstance(items, list):
        raise TypeError(f"{listing} product list has an unexpected shape")
    return [item for item in items if isinstance(item, dict)]


def json_has_more(response: Response, listing: str, count: int) -> bool:
    """Whether another page follows: WooCommerce says so in a header, Shopify by a full page."""
    page = page_number(response.url)
    if listing == "woocommerce":
        total = response.headers.get(b"X-WP-TotalPages")
        if total is not None and total.decode().isdigit():
            return page < int(total.decode())
    size = dict(parse_qsl(urlsplit(response.url).query)).get(
        "limit" if listing == "shopify" else "per_page", ""
    )
    return count > 0 and (not size.isdigit() or count >= int(size))


def unique_by_sku(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Storefronts list one product under alias URLs (``coat-2-…``); keep the shortest URL."""
    chosen: dict[Any, dict[str, Any]] = {}
    for item in items:
        key = item.get("sku") or item.get("url")
        current = chosen.get(key)
        if current is None or len(str(item.get("url"))) < len(str(current.get("url"))):
            chosen[key] = item  # an existing key keeps its first listing position
    return list(chosen.values())


def lpp_next_page(paging: dict[str, int], wanted: int) -> int | None:
    """Pick the listing page that holds ``wanted`` products, or None when done.

    LPP listings are cumulative: page N repeats pages 1..N-1 and appends
    ``pageSize`` more products, so a single request can reach deep into a category.
    """
    page, last = paging.get("page", 1), paging.get("maxPage", 1)
    shown, total = paging.get("currentSize"), paging.get("productsQuantity")
    if page >= last or (shown is not None and total is not None and shown >= total):
        return None
    start, size = paging.get("startSize", paging.get("pageSize")), paging.get("pageSize")
    if not start or not size:
        return page + 1
    needed = 1 + -(-max(0, wanted - start) // size)
    return min(last, max(page + 1, needed))


def _record(
    source: Source, page_url: str, product: dict[str, Any], method: str
) -> RawProductRecord:
    return RawProductRecord(
        source_key=source.key,
        market_code="HU",
        source_url=page_url,
        fetched_at=utc_now(),
        adapter_version=f"structured-{method}-v1",
        product=product,
    )


def extract_records(
    response: Response,
    source: Source,
    *,
    listing: bool = False,
    category: str | None = None,
) -> tuple[list[RawProductRecord], list[str], set[str]]:
    """Records, rejection reasons and robots directives from one page."""
    if not allowed_url(source, response.url):
        raise ValueError("fetched page is outside the Hungarian storefront")
    header = response.headers.get(b"X-Robots-Tag")
    result = extract(
        response.text,
        response.url,
        source,
        listing_category=category if category is not None else source.category,
        listing=listing,
        robots_header=header.decode("latin-1") if header else None,
    )
    records = [
        _record(source, response.url, product, result.method or "unknown")
        for product in result.products
    ]
    return records, result.rejected, result.robots


def extract_product(response: Response, source: Source) -> RawProductRecord:
    """The page's own product (the one at the page URL, else the first one found)."""
    records, rejected, _ = extract_records(response, source)
    if not records:
        raise ValueError(rejected[0] if rejected else MISSING)
    page = product_key(response.url)
    return next(
        (record for record in records if product_key(str(record.product["url"])) == page),
        records[0],
    )


@dataclass
class CrawlState:
    records: dict[str, list[RawProductRecord]] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    discovered: dict[str, int] = field(default_factory=dict)
    telemetry: Telemetry | None = None
    # Listing root URL -> product URLs it showed, and roots read to their last page.
    listing_seen: dict[str, dict[str, set[str]]] = field(default_factory=dict)
    complete_listings: dict[str, set[str]] = field(default_factory=dict)
    gone: dict[str, list[tuple[str, int]]] = field(default_factory=dict)
    skipped: dict[str, Counter] = field(default_factory=dict)
    # Planned URL -> what happened to it (refresh and benchmark runs).
    outcomes: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    # The same (source, URL) pairs in the order they finished. Only ever appended to, so
    # another thread can follow a running crawl (``runner.LiveSaver``).
    finished: list[tuple[str, str]] = field(default_factory=list)
    # One entry per fetched page, for the extraction benchmark.
    pages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    listing_totals: dict[str, int] = field(default_factory=dict)
    # URL shape -> [pages with a product, pages without], for shops learned this run.
    product_shapes: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    # Sale pages found on each shop's home page this run (none configured).
    sale_pages: dict[str, list[str]] = field(default_factory=dict)

    def error(self, source: str, message: str) -> None:
        self.errors.setdefault(source, []).append(message)

    def skip(self, source: str, reason: str, count: int = 1) -> None:
        self.skipped.setdefault(source, Counter())[reason] += count

    def outcome(self, source: str, url: str, outcome: str, **details: Any) -> None:
        self.outcomes.setdefault(source, {})[url] = {"outcome": outcome, **details}
        self.finished.append((source, url))


@dataclass(frozen=True)
class PlanEntry:
    url: str
    kind: str  # listing | product | sitemap | robots-sitemaps
    priority: int = 0
    reason: str = ""


# Request kinds a browser-rendered shop loads in Chromium; the rest stay plain HTTP.
BROWSER_KINDS = frozenset({"product", "listing"})
# Requests discovery waits for before ordering products: a sale page, or the home
# page read to find sale pages.
SALE_KINDS = frozenset({"sale", "home"})

JS_MARKERS = re.compile(
    rb'id="__next"|id="root"\s*>\s*</div>|ng-version=|data-reactroot|"serverRenderingMode"\s*:\s*"csr"'
    rb"|<noscript>[^<]{0,200}(?:JavaScript|javascript)",
)


def js_markers(response: Response) -> bool:
    """A client-rendered shell: SPA markers and little server-rendered text."""
    body = response.body[:500_000] if response.body else b""
    if not JS_MARKERS.search(body):
        return False
    text = re.sub(rb"<script.*?</script>|<style.*?</style>|<[^>]+>", b" ", body, flags=re.DOTALL)
    return len(re.sub(rb"\s+", b" ", text).strip()) < 3000


def requested_url(request: scrapy.Request) -> str:
    return (request.meta.get("redirect_urls") or [request.url])[0]


class ProductSpider(scrapy.Spider):
    name = "fashion_finder_products"

    def __init__(
        self,
        sources: list[Source],
        state: CrawlState,
        limit: int,
        overrides: dict[str, list[str]] | None = None,
        browser: bool = False,
        browser_wait_ms: int = 1500,
        *,
        mode: str = "auto",
        plans: dict[str, list[PlanEntry]] | None = None,
        store: CrawlStore | None = None,
        run_ids: dict[str, str] | None = None,
        telemetry: Telemetry | None = None,
        all_categories: bool = False,
        max_sitemaps: int = 3,
        known: dict[str, set[str]] | None = None,
        benchmark_pages: int = 0,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.sources = sources
        self.state = state
        self.limit = limit
        self.overrides = overrides or {}
        self.browser = browser
        self.browser_wait_ms = browser_wait_ms
        self.mode = mode
        self.plans = plans or {}
        self.store = store
        self.run_ids = run_ids or {}
        self.telemetry = telemetry or Telemetry(sources, store=store)
        state.telemetry = self.telemetry
        self.all_categories = all_categories
        self.max_sitemaps = max_sitemaps
        self.known = known or {}
        self.benchmark_pages = benchmark_pages
        self.benchmarked: Counter = Counter()
        # Scrapy drops requests and redirects to other hosts; a shop may keep its
        # sitemaps elsewhere (ABOUT YOU on storage.googleapis.com).
        self.allowed_domains = [
            host for source in sources for host in (source.host, *source.sitemap_hosts)
        ]
        self.scheduled_products: dict[str, set[str]] = {source.key: set() for source in sources}
        self.listed_skus: dict[str, set[str]] = {}
        self.pending_sitemaps: Counter = Counter()
        self.sitemap_candidates: dict[str, dict[str, datetime | None]] = {}
        self.sitemap_images: dict[str, set[str]] = {}
        self.product_list_urls: dict[str, set[str]] = {}  # found in a "product" sitemap
        self.guessed_sitemaps: set[str] = set()
        self.requested_sitemaps: dict[str, set[str]] = {}
        self.learners: dict[str, ShapeLearner] = {}
        self.walks: set[str] = set()  # shops walked from their home page
        self.awaiting: dict[str, set[str]] = {}  # learner pages requested, not yet answered
        self.sale_links: dict[str, list[str]] = {}  # links read on the shop's sale pages
        self.pending_sales: Counter = Counter()
        self.waiting_for_sales: set[str] = set()  # sitemaps read, sale pages not yet
        self.own_pages: dict[str, set[str]] = {}  # products stored from their own page
        self.robots: dict[str, Any] = {}  # host:port -> robots.txt rules read this run
        self._restore()

    @classmethod
    def from_crawler(cls, crawler: Crawler, *args: Any, **kwargs: Any) -> ProductSpider:
        spider = super().from_crawler(crawler, *args, **kwargs)
        crawler.signals.connect(spider._idle, signal=signals.spider_idle)
        crawler.signals.connect(spider._robots_parsed, signal=signals.robots_parsed)
        return spider

    def _robots_parsed(self, robotparser: Any, request: scrapy.Request, **kwargs: Any) -> None:
        """Keep each host's robots.txt rules, to pick only links the shop allows."""
        self.robots[urlsplit(request.url).netloc] = robotparser

    def _robots_allow(self, url: str) -> bool:
        """robots.txt allows the URL, as far as this run has read it.

        A host whose rules were not read here (or a robots.txt that allows all) is
        not refused; the robots middleware still checks the request when it is sent.
        """
        rules = self.robots.get(urlsplit(url).netloc)
        return rules is None or bool(rules.allowed(url, ROBOTS_TOKEN))

    def _idle(self) -> None:
        """Move on from answers that will never come, before the crawl closes.

        Scrapy drops some requests without calling back: a redirect off the shop's
        site (Astratex's sitemap moves to xml.astratex.com) or a URL already fetched.
        A shop still waiting for one when nothing is in flight would stop there.
        """
        requests = []
        for request in self._unblocked():
            self.crawler.engine.crawl(request)
            requests.append(request)
        if requests:
            raise DontCloseSpider

    def _unblocked(self) -> list[scrapy.Request]:
        requests: list[scrapy.Request] = []
        for source in self.sources:
            # Only pages already waited for are lost, not those the steps below request.
            waiting = set(self.awaiting.get(source.key, ()))
            lost = self.pending_sitemaps[source.key]
            if lost > 0:
                self.state.skip(source.key, "sitemap request lost without an answer", lost)
                self.pending_sitemaps[source.key] = 1  # _sitemap_finished takes the last one
                requests += self._sitemap_finished(source)
            if self.pending_sales[source.key] > 0:
                self.state.skip(
                    source.key, "sale page lost without an answer", self.pending_sales[source.key]
                )
                self.pending_sales[source.key] = 1  # _sale_answered takes the last one
                requests += self._sale_answered(source)
            learner = self.learners.get(source.key)
            if learner is not None and waiting:
                self.state.skip(source.key, "page request lost without an answer", len(waiting))
                for url in waiting:
                    self.awaiting[source.key].discard(url)
                    learner.forget(url)
                    self.scheduled_products[source.key].discard(url)
                requests += self._learner_requests(source)
        return requests

    @property
    def refreshing(self) -> bool:
        return self.mode == "refresh"

    # ---------------------------------------------------------------- bookkeeping
    def _restore(self) -> None:
        """On a resumed run, count products already spooled toward the limit."""
        if self.store is None:
            return
        for source in self.sources:
            run_id = self.run_ids.get(source.key)
            if not run_id:
                continue
            for entry in self.store.frontier(run_id):
                if entry["kind"] == "product" and entry["status"] != "pending":
                    self.scheduled_products[source.key].add(entry["url"])
            for record in self.store.spooled(run_id):
                self.scheduled_products[source.key].add(str(record.product.get("url")))

    def _is_known(self, source_key: str, url: str) -> bool:
        return product_key(url) in self.known.get(source_key, ())

    def _remaining(self, source_key: str) -> int:
        return self.limit - len(self.scheduled_products[source_key])

    def _reserve_product(self, source_key: str, url: str) -> bool:
        scheduled = self.scheduled_products[source_key]
        if url in scheduled or len(scheduled) >= self.limit:
            return False
        scheduled.add(url)
        self.state.discovered[source_key] = self.state.discovered.get(source_key, 0) + 1
        return True

    def _add_records(self, source_key: str, records: list[RawProductRecord]) -> None:
        if not records:
            return
        self.state.records.setdefault(source_key, []).extend(records)
        run_id = self.run_ids.get(source_key)
        if self.store is not None and run_id:
            self.store.spool(run_id, records)

    def _done(self, source_key: str, response: Response, status: str = "done") -> None:
        run_id = self.run_ids.get(source_key)
        if self.store is not None and run_id and response.request is not None:
            self.store.mark(run_id, response.request.url, status, str(response.status))

    def _requested(self, response: Response) -> str:
        """The URL first asked for, before any redirect (www.dorko.hu/ for dorko.hu/)."""
        if response.request is None:
            return response.url
        return requested_url(response.request)

    def _kind(self, response: Response, source: Source) -> str:
        meta_kind = response.request.meta.get("kind") if response.request is not None else None
        if meta_kind:
            return meta_kind
        urls = [self._requested(response), response.url]
        if source.product_pattern is None or any(
            re.search(source.product_pattern, url, re.IGNORECASE) for url in urls
        ):
            return "product"
        return "listing"

    def _log_page(
        self,
        response: Response,
        source: Source,
        kind: str,
        *,
        method: str | None,
        records: list[RawProductRecord],
        error: str | None = None,
    ) -> None:
        products = [record.product for record in records]
        self.state.pages.setdefault(source.key, []).append(
            {
                "url": self._requested(response),
                "kind": kind,
                "status": response.status,
                "latency": (
                    response.request.meta.get("download_latency") if response.request else None
                ),
                "method": method,
                "records": len(records),
                "price": any(product.get("price") is not None for product in products),
                "sizes": any(product.get("sizes") for product in products),
                "js_markers": js_markers(response) if not records else False,
                "browser": bool(response.request and response.request.meta.get("playwright")),
                "error": error,
            }
        )

    def _request_meta(self, source_key: str, kind: str = "product") -> dict[str, Any]:
        meta: dict[str, Any] = {"source_key": source_key}
        # Only pages need the browser. Sitemaps and robots.txt are plain files that
        # Chromium would wrap in its XML viewer; scrapy-playwright downloads requests
        # without the "playwright" key over plain HTTP.
        if self.browser and kind in BROWSER_KINDS:
            meta["playwright"] = True
            meta["playwright_page_goto_kwargs"] = {"wait_until": "domcontentloaded"}
            if self.browser_wait_ms:
                meta["playwright_page_methods"] = [
                    PageMethod("wait_for_timeout", self.browser_wait_ms)
                ]
        return meta

    def _request(
        self,
        source: Source,
        url: str,
        kind: str,
        priority: int = 0,
        reason: str = "",
        *,
        learned: bool = False,
    ) -> scrapy.Request:
        meta = self._request_meta(source.key, kind) | {"kind": kind}
        if kind == "sitemap" or (kind == "product" and self.refreshing and not self.browser):
            meta["conditional"] = True
        if kind == "listing":
            meta["download_timeout"] = LISTING_TIMEOUT_SECONDS
        callback = {
            "sitemap": self.parse_sitemap,
            "robots-sitemaps": self.parse_robots_sitemaps,
            "sale": self.parse_sale,
            "home": self.parse_home,
        }.get(kind, self.parse_page if kind == "listing" else self.parse_product)
        run_id = self.run_ids.get(source.key)
        if self.store is not None and run_id:
            self.store.enqueue(run_id, source.key, url, kind, priority, {"reason": reason})
        if kind == "sitemap":
            self.pending_sitemaps[source.key] += 1
            self.requested_sitemaps.setdefault(source.key, set()).add(url)
        if kind in SALE_KINDS:
            self.pending_sales[source.key] += 1
        return scrapy.Request(
            url,
            callback=callback,
            errback=self.failed,
            cb_kwargs={"source": source},
            meta=meta,
            priority=priority,
            # Scrapy drops a repeated URL, or a redirect to a page already read, without
            # calling back; a learner waiting for that answer would wait forever.
            dont_filter=kind == "robots-sitemaps" or learned,
        )

    # ---------------------------------------------------------------- start
    def _default_entries(self, source: Source) -> list[PlanEntry]:
        urls = self.overrides.get(source.key)
        mode = self.mode
        if urls is None and mode in {"auto", "listing"}:
            urls = [source.category_url] if source.category_url else []
            if not urls or self.all_categories:
                urls += [url for url in source.category_urls if url not in urls]
        if urls:
            entries = []
            for url in urls:
                is_product = source.listing not in JSON_LISTINGS and (
                    source.product_pattern is None
                    or re.search(source.product_pattern, url, re.IGNORECASE)
                )
                entries.append(PlanEntry(url, "product" if is_product else "listing"))
            return entries
        if mode in {"auto", "sitemap"} and source.sitemaps:
            return [PlanEntry(url, "sitemap") for url in source.sitemaps]
        if mode == "sitemap" or (mode == "auto" and source.status == "auto"):
            return [PlanEntry(f"https://{source.robots_host}/robots.txt", "robots-sitemaps")]
        return []

    def start_requests(self):
        for source in self.sources:
            if not source.crawl_enabled:
                raise ValueError("feed-only sources cannot be crawled")
            entries = self.plans.get(source.key)
            if entries is None:
                entries = self._default_entries(source)
                if not entries:
                    self.state.error(
                        source.key,
                        "no start URL configured for this mode; pass --url or a sitemap",
                    )
                    continue
            elif not entries:
                self.state.skip(source.key, NOTHING_PLANNED)
                continue
            if self._reads_sale_pages(source, entries):
                for url in source.sale_urls:
                    yield self._request(source, url, "sale", reason="sale page")
                if not source.sale_urls:  # look for them on the home page
                    yield self._request(source, self._home(source), "home", reason="sale pages")
            for entry in entries:
                if entry.kind in {"listing", "product"} and not allowed_url(source, entry.url):
                    self.state.error(source.key, "input URL is outside the Hungarian storefront")
                    self.state.outcome(source.key, entry.url, "failed", reason="URL not allowed")
                    continue
                if entry.kind == "listing" and self._remaining(source.key) <= 0:
                    break
                if entry.kind == "product" and not self._reserve_product(source.key, entry.url):
                    continue
                yield self._request(source, entry.url, entry.kind, entry.priority, entry.reason)

    async def start(self):
        # Scrapy 2.13+ calls start(); older supported versions use start_requests().
        for request in self.start_requests():
            yield request

    def closed(self, reason: str) -> None:
        for source in self.sources:
            stats = self.telemetry.get(source.key)
            if stats is not None:
                stats.finished = time.monotonic()
        if reason not in {"finished", None}:
            for source in self.sources:
                self.state.skip(source.key, f"crawl closed early: {reason}")

    # ---------------------------------------------------------------- errors
    def failed(self, failure: Any) -> list[scrapy.Request]:
        request = failure.request
        source_key = request.meta["source_key"]
        response = getattr(failure.value, "response", None)
        status = f" HTTP {response.status}" if response is not None else ""
        skipped = False
        if isinstance(failure.value, IgnoreRequest):
            message = f"request skipped: {failure.value}"
            skipped = "robots" not in str(failure.value).lower()
        else:
            lines = str(failure.value).strip().splitlines()
            detail = lines[0][:300] if lines else ""
            fatal = next((line.strip() for line in lines if "FATAL:" in line), "")
            if fatal and fatal != detail:
                detail += f" | {fatal[:200]}"
            suffix = f": {detail}" if detail else ""
            message = f"request failed: {type(failure.value).__name__}{status}{suffix}"
        self.state.error(source_key, message)
        reason = (
            "robots.txt disallows this URL"
            if "robots" in message.lower()
            else f"HTTP {response.status}"
            if response is not None
            else type(failure.value).__name__
        )
        self.state.outcome(
            source_key,
            request.url,
            "skipped" if skipped else "failed",
            reason=reason,
            status=response.status if response is not None else None,
            kind=request.meta.get("kind"),
        )
        run_id = self.run_ids.get(source_key)
        if self.store is not None and run_id:
            self.store.mark(run_id, request.url, "failed", message[:200])
        source = next((item for item in self.sources if item.key == source_key), None)
        if request.meta.get("kind") == "sitemap" and source is not None:
            return list(self._sitemap_finished(source))
        if request.meta.get("kind") in SALE_KINDS and source is not None:
            return list(self._sale_answered(source))
        if request.meta.get("kind") == "product" and source is not None:
            # A skipped request (budget spent, shop stopped) says nothing about its shape.
            url = requested_url(request)
            return list(self._learned(source, url, False, answered=not skipped))
        return []

    # ---------------------------------------------------------------- sitemaps
    def parse_robots_sitemaps(self, response: Response, source: Source):
        listed = []
        if response.status == 200:
            listed = [
                url
                for url in (
                    urljoin(response.url, line) for line in sitemaps_from_robots(response.text)
                )
                if (urlsplit(url).hostname or "").endswith(source.host)
            ]
        urls, guesses = market_sitemaps(listed, source.market_paths)
        if listed and not urls and not guesses:
            self.state.skip(source.key, "robots.txt lists only other countries' sitemaps")
        if not urls and not guesses:
            # Many shops serve a sitemap without naming it in robots.txt.
            origin = "{0.scheme}://{0.netloc}".format(urlsplit(response.url))
            guesses = [origin + path for path in FALLBACK_SITEMAPS]
        self.guessed_sitemaps.update(guesses)
        for url in self._unrequested(source, [*urls, *guesses]):
            yield self._request(source, url, "sitemap")
        self._done(source.key, response)

    def parse_sitemap(self, response: Response, source: Source):
        self._done(source.key, response)
        guessed = self._requested(response) in self.guessed_sitemaps
        if response.status in (404, 410):
            if guessed:
                self.state.skip(source.key, "guessed sitemap address does not exist")
            else:
                self.state.error(source.key, f"sitemap HTTP {response.status}: {response.url}")
            yield from self._sitemap_finished(source)
            return
        if response.status == 304:
            self.state.skip(source.key, "sitemap not modified")
            yield from self._sitemap_finished(source)
            return
        try:
            entries = parse_sitemap(response.body, response.url)
        except ValueError as exc:
            if guessed:
                self.state.skip(source.key, "guessed sitemap address is not a sitemap")
            else:
                self.state.error(source.key, f"sitemap unreadable: {exc}")
            yield from self._sitemap_finished(source)
            return
        if entries and entries[0].is_sitemap:
            ours, _ = market_sitemaps([entry.url for entry in entries], source.market_paths)
            if not ours:
                self.state.skip(source.key, "sitemap index lists only other countries")
                yield from self._sitemap_finished(source)
                return
            new = set(self._unrequested(source, ours))
            if not new:
                self.state.skip(source.key, "sitemap index repeats sitemaps already requested")
                yield from self._sitemap_finished(source)
                return
            entries = [entry for entry in entries if entry.url in new]
            fetched = {}
            if self.store is not None:
                for entry in entries:
                    validators = self.store.validators(entry.url)
                    fetched[entry.url] = instant(validators["fetched_at"]) if validators else None
            chosen = choose_child_sitemaps(
                entries, source.sitemap_follow, fetched, self.max_sitemaps
            )
            if not chosen:
                names = ", ".join(entry.url.rsplit("/", 1)[-1] for entry in entries[:5])
                self.state.error(
                    source.key, f"no child sitemap matches sitemap_follow; saw {names}"
                )
            for entry in chosen:
                yield self._request(source, entry.url, "sitemap")
        else:
            candidates = self.sitemap_candidates.setdefault(source.key, {})
            for entry in entries:
                if not allowed_url(source, entry.url):
                    continue
                if source.product_pattern is None and not_shop_page(entry.url):
                    continue  # Vinted's sitemap lists help pages beside its items
                if source.product_pattern and not re.search(
                    source.product_pattern, entry.url, re.IGNORECASE
                ):
                    continue
                candidates[entry.url] = entry.lastmod
                if entry.has_image:
                    self.sitemap_images.setdefault(source.key, set()).add(entry.url)
                if PRODUCT_SITEMAP.search(urlsplit(response.url).path):
                    self.product_list_urls.setdefault(source.key, set()).add(entry.url)
            self.state.listing_totals[source.key] = self.state.listing_totals.get(
                source.key, 0
            ) + len(entries)
        yield from self._sitemap_finished(source)

    def _unrequested(self, source: Source, urls: list[str]) -> list[str]:
        """Sitemaps not yet requested for the shop, in order, each once.

        Scrapy drops a repeated request without calling back, so the shop would wait
        for that sitemap forever and never fetch a product. Calzedonia's /hu/ and
        /hu/en/ indexes list the same three files.
        """
        seen = self.requested_sitemaps.get(source.key, set())
        return [url for url in dict.fromkeys(urls) if url not in seen]

    def _sitemap_finished(self, source: Source):
        self.pending_sitemaps[source.key] -= 1
        if self.pending_sitemaps[source.key] > 0:
            return
        if self.pending_sales[source.key] > 0:
            self.waiting_for_sales.add(source.key)  # order the candidates once they answer
            return
        yield from self._discover_products(source)

    # ---------------------------------------------------------------- sale pages
    def _reads_sale_pages(self, source: Source, entries: list[PlanEntry]) -> bool:
        """Discovery that learns from sitemaps reads the shop's sale pages first.

        They are the configured ``sale_urls``, else those its home page links
        (unless the source sets ``sale_discovery = false``).
        """
        return (
            (bool(source.sale_urls) or source.sale_discovery)
            and self.mode == "auto"
            and not self.refreshing
            and not self.benchmark_pages
            and source.key not in self.plans
            and all(entry.kind in {"sitemap", "robots-sitemaps"} for entry in entries)
        )

    def parse_home(self, response: Response, source: Source):
        """Follow the sale pages the home page links (at most three), like sale_urls."""
        self._done(source.key, response)
        found: list[str] = []
        if response.status == 200:
            found = sale_page_links(response, source, self._robots_allow)
            if not found:
                self.state.skip(source.key, "home page links no sale page")
        else:
            self.state.skip(source.key, f"home page HTTP {response.status}")
        self.state.sale_pages[source.key] = found
        if found:
            self.logger.info("%s: sale pages from the home page: %s", source.key, found)
        for url in found:  # counted as pending before the home page is let go
            yield self._request(source, url, "sale", reason="sale page on the home page")
        yield from self._sale_answered(source)

    def parse_sale(self, response: Response, source: Source):
        self._done(source.key, response)
        if response.status == 200:
            links = [url for url in site_links(response, source) if self._robots_allow(url)]
            self.sale_links.setdefault(source.key, []).extend(links)
        else:
            self.state.skip(source.key, f"sale page HTTP {response.status}")
        yield from self._sale_answered(source)

    def _sale_answered(self, source: Source):
        self.pending_sales[source.key] = max(self.pending_sales[source.key] - 1, 0)
        if not self.pending_sales[source.key] and source.key in self.waiting_for_sales:
            self.waiting_for_sales.discard(source.key)
            yield from self._discover_products(source)

    def _sale_first(
        self, source: Source, ordered: list[RefreshCandidate]
    ) -> tuple[list[RefreshCandidate], set[str]]:
        """Pages linked from the sale pages first, in the pages' order, then the rest.

        A sale page may link products the chosen sitemaps leave out; those join too.
        Its other links (categories, brands) are only more URLs for the shape learner,
        which fetches the linked pages of each product shape first.
        """
        linked: dict[str, str] = {}
        for url in self.sale_links.pop(source.key, []):
            if source.product_pattern and not re.search(source.product_pattern, url, re.IGNORECASE):
                continue
            if not self._is_known(source.key, url):
                linked.setdefault(product_key(url), url)
        if not linked:
            return ordered, set()
        listed = {product_key(candidate.url): candidate for candidate in ordered}
        first = [
            listed.get(key) or RefreshCandidate(url, PRIORITY_NEW, "on a sale page")
            for key, url in linked.items()
        ]
        rest = [candidate for candidate in ordered if product_key(candidate.url) not in linked]
        return first + rest, {candidate.url for candidate in first}

    def _discover_products(self, source: Source):
        """Every sitemap (and sale page) has answered: request the products found."""
        candidates = self.sitemap_candidates.pop(source.key, {})
        fresh = {
            url: lastmod
            for url, lastmod in candidates.items()
            if not self._is_known(source.key, url)
        }
        self.state.skip(source.key, "already in the catalogue", len(candidates) - len(fresh))
        # Pages linked from the sale pages, then the newest lastmod first.
        ordered, on_sale = self._sale_first(source, prioritise(fresh.items(), {}))
        if not candidates and not ordered:
            yield from self._start_walk(source)
            return
        if self.benchmark_pages:
            ordered = _spread(ordered, self.benchmark_pages)
        elif source.product_pattern is None and not self.refreshing:
            learner = ShapeLearner.from_urls(
                [candidate.url for candidate in ordered],
                self.sitemap_images.get(source.key),
                self.product_list_urls.get(source.key),
                on_sale,
            )
            if learner.queues:  # even one shape: if it holds no product, walk the shop
                self.learners[source.key] = learner
                yield from self._learner_requests(source)
                return
        for candidate in ordered:
            if not self._reserve_product(source.key, candidate.url):
                continue
            yield self._request(
                source, candidate.url, "product", candidate.priority, candidate.reason
            )

    # ---------------------------------------------------------------- pages
    def parse_product(self, response: Response, source: Source):
        yield from self.parse_page(response, source)

    def parse_page(self, response: Response, source: Source):
        kind = self._kind(response, source)
        is_product_url = kind == "product"
        requested = self._requested(response)
        if response.status == 304:
            self.state.outcome(source.key, requested, "not_modified", status=304, kind=kind)
            self._log_page(response, source, kind, method="not modified", records=[])
            self._done(source.key, response)
            return
        if response.status in (404, 410):
            self._done(source.key, response, "gone")
            self.state.outcome(
                source.key,
                requested,
                "gone",
                reason=f"HTTP {response.status}",
                status=response.status,
                kind=kind,
            )
            self._log_page(
                response, source, kind, method=None, records=[], error=f"HTTP {response.status}"
            )
            if is_product_url:
                self.state.gone.setdefault(source.key, []).append((response.url, response.status))
                yield from self._learned(source, requested, False, gone=True)
            else:
                self.state.error(source.key, f"listing page HTTP {response.status}")
            return
        page_source = source_for_page(source, response.url)
        if not is_product_url and self._remaining(source.key) <= 0:
            self._done(source.key, response, "skipped")
            return
        if source.listing == "hm-cards" and not is_product_url:
            records = extract_hm_cards(
                response,
                page_source,
                self._remaining(source.key),
                self.scheduled_products[source.key],
            )
            added = [
                record
                for record in records
                if self._reserve_product(source.key, str(record.product["url"]))
            ]
            self._add_records(source.key, added)
            self._log_page(response, source, kind, method="html-selectors", records=added)
            if not added and self._remaining(source.key) > 0:
                self.state.error(source.key, "no complete HUF product cards on category page")
            self._done(source.key, response)
            return
        if source.listing in JSON_LISTINGS and not is_product_url:
            yield from self.parse_json_listing(response, page_source)
            self._done(source.key, response)
            return
        if source.listing == "lpp" and not is_product_url:
            try:
                items, paging = lpp_catalogue(response)
            except ValueError as exc:
                if self.refreshing:  # a refresh needs the full listing; report, do not guess
                    self.state.error(source.key, f"listing refresh failed: {exc}")
                    self.state.outcome(
                        source.key, requested, "failed", reason=str(exc), kind="listing"
                    )
                    self._done(source.key, response)
                    return
                # discovery: older markup falls back to product links below
            else:
                yield from self.parse_lpp_listing(response, page_source, items, paging)
                self._done(source.key, response)
                return
        if is_product_url:
            stored = self._product_page(response, page_source)
            self._done(source.key, response)
            learner = self.learners.get(source.key)
            if source.key in self.walks and learner is not None:
                learner.read(requested, learner.add(site_links(response, source)))
            yield from self._learned(source, requested, bool(stored), gone=stored is None)
            return
        yield from self._listing_page(response, page_source)
        self._done(source.key, response)

    def _product_page(self, response: Response, source: Source) -> bool | None:
        """Store the page's offers; True when at least one was stored.

        None marks a dead product page: a proven product URL shape that now
        answers 200 with ``noindex`` and no product (Takko, 2026-12-19), the
        shop's soft 404. It counts as gone, like a 404, not as a failure.
        """
        requested = self._requested(response)
        learner = self.learners.get(source.key)
        # A walk reads category pages too: a page without a product is not a failure.
        probing = learner is not None and (
            source.key in self.walks or not learner.confirmed(requested)
        )
        try:
            records, rejected, robots = extract_records(response, source)
        except (ValueError, TypeError) as exc:
            records, rejected, robots = [], [str(exc)], set()
        method = records[0].adapter_version.split("-")[1] if records else None
        dead = not records and not probing and "noindex" in robots
        if politeness_off():
            robots = set()  # page-level opt-out tags are not read in this mode
        if "noai" in robots:
            self.telemetry.stop(source.key, "page opts out of AI use (robots noai)")
            self.state.outcome(source.key, requested, "skipped", reason="robots noai")
            return False
        if "noindex" in robots:
            self.state.skip(source.key, "product page asks not to be indexed (noindex)")
            self.state.outcome(source.key, requested, "failed", reason="robots noindex")
            return False
        if "noimageai" in robots:
            for record in records:
                record.product["images"] = []
            self.state.skip(source.key, "photos withheld (noimageai)", len(records))
        self._log_page(
            response,
            source,
            "product",
            method=method,
            records=records,
            error=None if records else (rejected[0] if rejected else MISSING),
        )
        if not records:
            redirected = product_key(response.url) != product_key(requested)
            reason = rejected[0] if rejected else MISSING
            if probing:  # a test fetch of an unproven URL shape: not a product is an answer
                self.state.skip(source.key, "URL shape probe: not a product page")
                self.state.outcome(source.key, requested, "skipped", reason="shape probe")
                return False
            if dead:
                self.state.skip(source.key, "dead product page (noindex, no product)")
                self.state.outcome(
                    source.key,
                    requested,
                    "gone",
                    reason="noindex page without a product",
                    status=response.status,
                    kind="product",
                )
                return None
            self.state.error(source.key, f"product extraction failed: {reason}")
            self.state.outcome(
                source.key,
                requested,
                "gone" if redirected else "failed",
                reason="redirected to a non-product page"
                if redirected
                else f"extraction: {reason}",
                status=response.status,
                kind="product",
            )
            return False
        for reason in rejected:
            self.state.skip(source.key, f"variant group skipped: {reason}")
        gift_cards = [
            record
            for record in records
            if GIFT_CARD.search(f"{record.product.get('name') or ''} {record.product['url']}")
        ]
        if gift_cards:
            self.state.skip(source.key, "gift card", len(gift_cards))
            records = [record for record in records if record not in gift_cards]
            if not records:
                self.state.outcome(source.key, requested, "skipped", reason="gift card")
                return True  # a product page all the same: its URL shape holds products
        if any(record.product.get("discontinued") for record in records):
            self.state.outcome(source.key, requested, "gone", reason="discontinued", kind="product")
            return True  # a product page, even if this one is no longer sold
        self.state.outcome(
            source.key,
            requested,
            "ok",
            kind="product",
            urls=[product_key(str(record.product["url"])) for record in records],
            skus=[record.product.get("sku") for record in records],
        )
        self._add_records(source.key, self._prefer_own_pages(source, records, response))
        return True

    def _prefer_own_pages(
        self, source: Source, records: list[RawProductRecord], response: Response
    ) -> list[RawProductRecord]:
        """Leave out list entries for products this run has read from their own pages.

        A category page's ItemList names each product's current price but not its
        regular price; stored after the product's own page, it would erase that. An
        entry for a product whose page is only scheduled is kept, so the offer is not
        lost when the run ends first; the page's record wins when it is read (stored
        later through the API, put first by ``pipeline.ingest_records`` locally).
        """
        pages = (self._requested(response), response.url)
        own = self.own_pages.setdefault(source.key, set())
        kept = []
        for record in records:
            url = str(record.product["url"])
            if any(same_page(url, page) for page in pages):
                own.add(product_key(url))
                kept.append(record)
            elif product_key(url) not in own:
                kept.append(record)
        if len(kept) < len(records):
            self.state.skip(
                source.key,
                "list entry for a product read from its own page",
                len(records) - len(kept),
            )
        return kept

    # ---------------------------------------------------------------- shape learning
    def _learner_requests(self, source: Source):
        learner = self.learners.get(source.key)
        if learner is None:
            return
        if self.telemetry.spent(source.key):
            # The budget gate drops every new page without an answer, and the idle
            # check would ask again for the next: Fashion Days (2026-12-19) ran through
            # all 40,000 sitemap URLs that way, each one counted as an error.
            return
        walking = source.key in self.walks
        urls = learner.next_urls(max(self._remaining(source.key), 0))
        if walking and not urls and learner.finished() and self._remaining(source.key) > 0:
            hub = learner.next_hub()  # read another category page for links
            urls = [hub] if hub else []
        for url in urls:
            if self._reserve_product(source.key, url):
                reason = "site walk" if walking else "shape learning"
                self.awaiting.setdefault(source.key, set()).add(url)
                yield self._request(source, url, "product", reason=reason, learned=True)
            else:
                learner.record(url, False)
        if learner.finished():
            self.state.product_shapes[source.key] = (
                self.state.product_shapes.get(source.key, {}) | learner.summary()
            )
            if any(learner.hits.values()):
                return
            if not walking and self._can_walk(source):
                yield from self._start_walk(source)
            elif walking:
                pages = sum(learner.tries(shape) for shape in learner.queues)
                self.state.error(
                    source.key, f"site walk read {pages} pages without finding a product"
                )
            else:
                self.state.error(
                    source.key,
                    f"no product page among {len(learner.summary())} URL shapes tested",
                )

    def _can_walk(self, source: Source) -> bool:
        return (
            self.mode == "auto"
            and source.status == "auto"
            and source.product_pattern is None
            and source.listing is None
            and not self.refreshing
            and not self.benchmark_pages
            and source.key not in self.walks
            and not self.telemetry.stopped(source.key)
            and self._remaining(source.key) > 0
        )

    def _start_walk(self, source: Source):
        """No sitemap lists this shop's products: learn them from its home page."""
        if not self._can_walk(source):
            return
        self.walks.add(source.key)
        self.state.skip(source.key, "no product sitemap: walking the shop from its home page")
        self.learners[source.key] = ShapeLearner.for_walk([self._home(source)])
        yield from self._learner_requests(source)

    @staticmethod
    def _home(source: Source) -> str:
        """The shop's home page for our market: its first market path on its first host."""
        host = source.hosts[0] if source.hosts else source.host
        path = source.market_paths[0] if source.market_paths else "/"
        return f"https://{host}{path}"

    def _learned(
        self, source: Source, url: str, stored: bool, answered: bool = True, *, gone: bool = False
    ):
        """Feed one product-page answer to the shop's learner and request what it picks next."""
        learner = self.learners.get(source.key)
        if learner is None or url not in self.awaiting.get(source.key, ()):
            return
        self.awaiting[source.key].discard(url)
        if not answered or self.telemetry.stopped(source.key):
            learner.forget(url)
            self.scheduled_products[source.key].discard(url)
            self.state.product_shapes[source.key] = learner.summary()
            return  # no point asking a shop that stopped answering
        learner.record(url, stored, gone=gone)
        if not stored:  # a non-product page does not use up the offer limit
            self.scheduled_products[source.key].discard(url)
            self.state.discovered[source.key] = self.state.discovered.get(source.key, 1) - 1
        self.state.product_shapes[source.key] = learner.summary()
        yield from self._learner_requests(source)

    def _listing_page(self, response: Response, source: Source):
        root = without_page(response.url, source.pagination.get("param", "page"))
        seen = self.state.listing_seen.setdefault(source.key, {}).setdefault(root, set())
        stored: list[RawProductRecord] = []
        if source.extraction.get("listing_structured_data"):
            try:
                records, _, _ = extract_records(response, source, listing=True)
            except (ValueError, TypeError):
                records = []
            for record in records:
                url = str(record.product["url"])
                seen.add(product_key(url))
                if self._reserve_product(source.key, url):
                    stored.append(record)
            self._add_records(source.key, stored)
        links = []
        if source.product_pattern is not None:
            links = product_links(
                response,
                source,
                max(self._remaining(source.key), 0) + len(self.scheduled_products[source.key]),
            )
            seen.update(product_key(url) for url in links)
            links = [
                url
                for url in links
                if url not in self.scheduled_products[source.key]
                and (self.benchmark_pages or not self._is_known(source.key, url))
            ]
        self._log_page(
            response, source, "listing", method="listing links" if links else None, records=stored
        )
        if not links and not stored:
            try:
                record = extract_product(response, source)
            except (ValueError, TypeError) as exc:
                self.state.error(
                    source.key, f"no product records or links found on starting page: {exc}"
                )
                return
            if record.product.get("price") is not None and self._reserve_product(
                source.key, str(record.product["url"])
            ):
                self._add_records(source.key, [record])
            return
        self.state.outcome(source.key, self._requested(response), "ok", kind="listing")
        if self.benchmark_pages:
            links = _spread(links, self.benchmark_pages - self.benchmarked[source.key])
            self.benchmarked[source.key] += len(links)
        for url in links:
            if not self._reserve_product(source.key, url):
                continue
            yield self._request(source, url, "product")
        if self.benchmark_pages:
            return
        rel_next = response.css('link[rel="next"]::attr(href), a[rel="next"]::attr(href)').get()
        following = next_listing_page(
            response.url, source.pagination, rel_next=rel_next, found_products=bool(links or stored)
        )
        if following is None:
            if self._remaining(source.key) > 0:
                self.state.complete_listings.setdefault(source.key, set()).add(root)
        elif self._remaining(source.key) > 0:
            yield self._request(source, following, "listing")

    def parse_lpp_listing(
        self,
        response: Response,
        source: Source,
        items: list[dict[str, Any]],
        paging: dict[str, int],
    ):
        """Store listed offers directly; request a deeper page only if the limit needs it.

        A refresh reads the whole category (one jump to the page that holds every
        product), so offers missing from it can be checked on their own pages.
        """
        root = without_page(response.url)
        seen = self.state.listing_seen.setdefault(source.key, {}).setdefault(root, set())
        if "productsQuantity" in paging:
            self.state.listing_totals[source.key] = max(
                self.state.listing_totals.get(source.key, 0), paging["productsQuantity"]
            )
        added: list[RawProductRecord] = []
        seen_skus = self.listed_skus.setdefault(source.key, set())
        truncated = False
        for item in unique_by_sku(items):
            url = urljoin(response.url, str(item.get("url") or ""))
            seen.add(product_key(url))
            if self._remaining(source.key) <= 0:
                truncated = True
                continue
            if item.get("sku") in seen_skus:
                continue
            try:
                record = lpp_record(item, source, response.url)
            except (ValueError, TypeError) as exc:
                self.state.error(source.key, f"catalogue product skipped: {exc}")
                continue
            if self._reserve_product(source.key, str(record.product["url"])):
                added.append(record)
                if record.product["sku"]:
                    seen_skus.add(record.product["sku"])
        self._add_records(source.key, added)
        self._log_page(response, source, "listing", method="embedded-json", records=added)
        self.state.outcome(source.key, self._requested(response), "ok", kind="listing")
        if not items:
            self.state.error(source.key, "embedded storefront catalogue lists no products")
            return
        if self.benchmark_pages:
            sample = _spread(
                [str(record.product["url"]) for record in added],
                self.benchmark_pages - self.benchmarked[source.key],
            )
            self.benchmarked[source.key] += len(sample)
            for url in sample:
                yield self._request(source, url, "product")
            return
        if truncated:
            return
        wanted = (
            paging.get("productsQuantity", 0)
            if self.refreshing
            else paging.get("currentSize", len(items)) + self._remaining(source.key)
        )
        page = lpp_next_page(paging, wanted)
        if page is None:
            if self._remaining(source.key) > 0:
                self.state.complete_listings.setdefault(source.key, set()).add(root)
            return
        if not added and paging.get("page", 1) > 1:
            return
        yield self._request(source, with_page(response.url, page), "listing")

    def parse_json_listing(self, response: Response, source: Source):
        """Store every offer on one JSON page, then ask for the next page if needed."""
        listing = str(source.listing)
        requested = self._requested(response)
        try:
            items = json_page_items(response, listing)
        except (ValueError, TypeError) as exc:
            self.state.error(source.key, str(exc))
            self.state.outcome(source.key, requested, "failed", reason=str(exc), kind="listing")
            self._log_page(response, source, "listing", method=None, records=[], error=str(exc))
            return
        root = without_page(response.url)
        seen = self.state.listing_seen.setdefault(source.key, {}).setdefault(root, set())
        build = shopify_record if listing == "shopify" else woo_record
        added: list[RawProductRecord] = []
        skipped = Counter()
        truncated = False
        for item in items:
            if self._remaining(source.key) <= 0:
                truncated = True
                break
            try:
                record = build(item, source, response.url)
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                skipped[str(exc)] += 1
                continue
            url = str(record.product["url"])
            seen.add(product_key(url))
            if self._reserve_product(source.key, url):
                added.append(record)
        for reason, count in skipped.items():
            self.state.skip(source.key, f"{listing} product skipped: {reason}", count)
        self._add_records(source.key, added)
        self._log_page(response, source, "listing", method=f"{listing}-json", records=added)
        self.state.outcome(source.key, requested, "ok", kind="listing")
        if truncated:
            return
        if not json_has_more(response, listing, len(items)):
            if self._remaining(source.key) > 0:
                self.state.complete_listings.setdefault(source.key, set()).add(root)
            return
        following = with_page(response.url, page_number(response.url) + 1)
        yield self._request(source, following, "listing")


def rendering_groups(sources: list[Source], browser: bool) -> dict[str, list[Source]]:
    """Split sources into plain-HTTP and Chromium crawls.

    A JSON product API always goes over plain HTTP: a browser would wrap the JSON in
    an HTML page and the reader would find nothing.
    """
    rendered = [
        source
        for source in sources
        if source.listing not in JSON_LISTINGS and (source.rendering == "browser" or browser)
    ]
    return {
        "http": [source for source in sources if source not in rendered],
        "browser": rendered,
    }


def _spread(values: list, count: int) -> list:
    """``count`` items evenly spread over ``values`` (a representative sample)."""
    if count <= 0:
        return []
    if len(values) <= count:
        return list(values)
    step = len(values) / count
    return [values[int(index * step)] for index in range(count)]


def crawl(
    sources: list[Source],
    limit: int,
    overrides: dict[str, list[str]] | None = None,
    browser: bool = False,
    browser_wait_ms: int = 1500,
    *,
    mode: str = "auto",
    max_requests: int = 200,
    delay: float | None = None,
    contact: str | None = None,
    store: CrawlStore | None = None,
    run_ids: dict[str, str] | None = None,
    plans: dict[str, list[PlanEntry]] | None = None,
    all_categories: bool = False,
    max_sitemaps: int = 3,
    known: dict[str, set[str]] | None = None,
    benchmark_pages: int = 0,
    time_budget_minutes: float | None = None,
    replay_dir: str | None = None,
    state: CrawlState | None = None,
) -> CrawlState:
    """Crawl the sources politely; browser-rendered sources run in their own crawler.

    Sources marked ``rendering = "browser"`` (or all, with ``browser=True``) use a
    separate Playwright crawler with one request at a time; everything else uses
    plain HTTP. Both share the run's telemetry and state. Pass an empty ``state`` to
    follow the crawl while it runs.
    """
    if any(source.key not in CRAWL_SOURCES for source in sources):
        raise ValueError("feed-only sources cannot be crawled")
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    if not 0 <= browser_wait_ms <= 10000:
        raise ValueError("browser wait must be between 0 and 10000 milliseconds")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if not 1 <= max_requests <= MAX_REQUESTS:
        raise ValueError(f"max requests must be between 1 and {MAX_REQUESTS}")
    delay = default_delay_seconds() if delay is None else delay
    floor = 0.0 if replay_dir else min_delay_seconds()
    if not floor <= delay <= 120:
        raise ValueError(f"delay must be between {floor:g} and 120 seconds")
    state = CrawlState() if state is None else state
    telemetry = Telemetry(sources, max_requests=max_requests, min_delay=delay, store=store)
    state.telemetry = telemetry
    groups = rendering_groups(sources, browser)

    def settings_for(rendered: bool, group: list[Source]) -> dict[str, Any]:
        settings = polite_settings(
            user_agent=user_agent(contact),
            min_delay=delay,
            timeout=30 if rendered else 20,
            concurrency=max(source.max_concurrency for source in group),
        )
        # Every shop keeps its own pace; this only stops shops from waiting for each other.
        wanted = sum(source.max_concurrency for source in group)
        settings["CONCURRENT_REQUESTS"] = min(MAX_OPEN_REQUESTS, max(16, wanted))
        if time_budget_minutes:
            settings["CLOSESPIDER_TIMEOUT"] = int(time_budget_minutes * 60)
        if replay_dir:
            settings["FASHION_FINDER_REPLAY_DIR"] = replay_dir
            settings["DOWNLOAD_HANDLERS"] = {
                "https": "fashion_finder_data.replay.ReplayDownloadHandler",
                "http": "fashion_finder_data.replay.ReplayDownloadHandler",
            }
        elif rendered:
            settings.update(
                {
                    "DOWNLOAD_HANDLERS": {
                        "https": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
                    },
                    "PLAYWRIGHT_BROWSER_TYPE": "chromium",
                    "PLAYWRIGHT_DEFAULT_NAVIGATION_TIMEOUT": 20000,
                    "PLAYWRIGHT_MAX_PAGES_PER_CONTEXT": 1,
                    "CONCURRENT_REQUESTS": 1,
                    "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
                }
            )
        return settings

    process = CrawlerProcess(settings={"TWISTED_REACTOR": ASYNCIO_REACTOR, "LOG_LEVEL": "INFO"})
    for rendering, group in groups.items():
        if not group:
            continue
        crawler = Crawler(
            ProductSpider,
            settings_for(rendering == "browser", group),
            init_reactor=not is_reactor_installed(),
        )
        process.crawl(
            crawler,
            sources=group,
            state=state,
            limit=limit,
            overrides=overrides,
            browser=rendering == "browser",
            browser_wait_ms=browser_wait_ms,
            mode=mode,
            plans=plans,
            store=store,
            run_ids=run_ids,
            telemetry=telemetry,
            all_categories=all_categories,
            max_sitemaps=max_sitemaps,
            known=known,
            benchmark_pages=benchmark_pages,
        )
    process.start()
    for source in sources:
        if NOTHING_PLANNED in state.skipped.get(source.key, {}):
            continue
        if not state.records.get(source.key) and not state.errors.get(source.key):
            reason = telemetry.stopped(source.key)
            if reason or mode != "refresh":
                state.error(
                    source.key,
                    f"no records: {reason}"
                    if reason
                    else "no records; robots policy or storefront access may block collection",
                )
    return state
