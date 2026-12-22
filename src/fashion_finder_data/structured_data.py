"""Generic product extraction from schema.org JSON-LD, microdata, OpenGraph and state JSON.

A shop that publishes structured product data needs no parser code: its source
definition only names its hosts and, where needed, small overrides such as
localised ``@type`` names or a title suffix to strip. The output is the
source-native ``product`` dictionary that ``schema.normalize`` already accepts,
one per offer URL, with sizes and colours of the variants grouped onto it.

Rules that keep the data honest:
- a product's price must be one concrete amount; a price range (``AggregateOffer``
  with different low and high prices) or variants with different prices on one
  offer URL are rejected with a reason, not averaged or guessed;
- a regular price is taken only from an explicit strikethrough or list price, or
  from the page's own statement that this product's current price was reduced
  from another (``regular_statements``), and only when it is higher;
- availability is normalised, and stays ``unknown`` when the page does not say.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from urllib.parse import urljoin, urlsplit

from lxml import html as lxml_html

from .category_mapping import map_category
from .discovery import is_other_market
from .image_selection import rank_images
from .normalisation import (
    clean_colours,
    clean_list,
    clean_text,
    normalise_availability,
    parse_price_text,
)
from .page_events import js_object, view_item
from .schema import canonical_url
from .sources import ROBOTS_TOKEN, Source, allowed_url

PRODUCT_TYPES = {"Product", "ProductGroup", "IndividualProduct", "ProductModel", "SomeProducts"}
OFFER_TYPES = {"Offer", "AggregateOffer"}
# Localised type names seen on Hungarian shops (hungarian-shop-survey.md, Sports Direct).
DEFAULT_TYPE_ALIASES = {"termék": "Product", "ajánlat": "Offer"}
REGULAR_PRICE_TYPES = {"StrikethroughPrice", "ListPrice", "SRP", "MSRP"}
MAX_PAYLOAD_CHARS = 20_000
MISSING = "no Product structured data or product price metadata"
ZERO_PRICE = "price is zero, not a concrete price"
VARIANT_PRICES = "variants on one offer URL have different prices"


@dataclass(frozen=True)
class ExtractionSettings:
    type_aliases: Mapping[str, str] = field(default_factory=dict)
    title_suffix: re.Pattern[str] | None = None
    listing_structured_data: bool = False
    state: tuple[Mapping[str, Any], ...] = ()
    brand: str | None = None
    first_offer: bool = False  # the page's first offer is the product's own
    regular_price: tuple[Mapping[str, Any], ...] = ()  # where the page states it

    @classmethod
    def for_source(cls, source: Source) -> ExtractionSettings:
        config = source.extraction
        aliases = {**DEFAULT_TYPE_ALIASES, **dict(config.get("type_aliases") or {})}
        suffix = config.get("title_suffix")
        return cls(
            type_aliases={key.casefold(): value for key, value in aliases.items()},
            title_suffix=re.compile(suffix, re.IGNORECASE) if suffix else None,
            listing_structured_data=bool(config.get("listing_structured_data")),
            state=tuple(config.get("state") or ()),
            brand=config.get("brand"),
            first_offer=config.get("offer") == "first",
            regular_price=tuple(config.get("regular_price") or ()),
        )


@dataclass
class Extraction:
    """What one page yielded: complete product dictionaries plus rejection reasons."""

    products: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    method: str | None = None
    robots: set[str] = field(default_factory=set)


# --------------------------------------------------------------------------- parsing


def _types(node: Mapping[str, Any], aliases: Mapping[str, str]) -> set[str]:
    raw = node.get("@type", [])
    values = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    result = set()
    for value in values:
        if isinstance(value, str):
            short = value.rstrip("/").rsplit("/", 1)[-1]
            result.add(aliases.get(short.casefold(), short))
    return result


def json_ld_documents(document: lxml_html.HtmlElement) -> list[Any]:
    """Every parseable JSON-LD block; a broken block is skipped, not fatal."""
    result = []
    for script in document.xpath("//script[@type]"):
        if script.get("type", "").split(";")[0].strip().lower() != "application/ld+json":
            continue
        text = (script.text or "").strip()
        text = re.sub(r"^\s*(?:<!--|<!\[CDATA\[)|(?:-->|\]\]>)\s*$", "", text)
        if not text:
            continue
        try:
            result.append(json.loads(text, parse_float=Decimal, strict=False))
        except (json.JSONDecodeError, ValueError):
            continue
    return result


def _walk(
    obj: Any,
    aliases: Mapping[str, str],
    products: list[dict],
    crumbs: list[list[str]],
    depth: int = 0,
) -> None:
    if depth > 12:
        return
    if isinstance(obj, list):
        for item in obj:
            _walk(item, aliases, products, crumbs, depth + 1)
        return
    if not isinstance(obj, dict):
        return
    types = _types(obj, aliases)
    if types & PRODUCT_TYPES:
        products.append(obj)  # related products inside it are recommendations: skip them
        return
    if "BreadcrumbList" in types:
        crumbs.append(_breadcrumbs(obj))
        return
    for key in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement", "item", "about"):
        if key in obj:
            _walk(obj[key], aliases, products, crumbs, depth + 1)
    # MediaMarkt's page states its product as the object of a BuyAction (2026-12-22).
    if "object" in obj and any(kind.endswith("Action") for kind in types):
        _walk(obj["object"], aliases, products, crumbs, depth + 1)


def _breadcrumbs(node: Mapping[str, Any]) -> list[str]:
    items = node.get("itemListElement") or []
    items = items if isinstance(items, list) else [items]
    ordered = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        inner = item.get("item")
        if not name and isinstance(inner, dict):
            name = inner.get("name")
        try:
            position = float(item.get("position", index))
        except (TypeError, ValueError):
            position = float(index)
        text = clean_text(name)
        if text:
            ordered.append((position, text))
    return [text for _, text in sorted(ordered, key=lambda pair: pair[0])]


# Microdata (WHATWG): properties belong to the nearest ancestor with itemscope.
_URL_TAGS = {"a": "href", "area": "href", "link": "href"}
_SRC_TAGS = {"img", "audio", "embed", "iframe", "source", "track", "video"}
# Properties that are words, never addresses. Retro Jeans (Odoo) writes
# <a itemprop="name" href="/shop/amora-blouse-pink-21263">Amora blouse</a>; the standard
# reading gives the href, which became the title of 615 offers on 2026-12-19.
_TEXT_PROPERTIES = frozenset(("name", "description", "brand", "color", "category"))
# Property names some shop platforms write in the wrong case. Gémklub and Társasjáték
# Mánia (2026-12-22) write <meta itemprop="pricecurrency" content="HUF"> in their Offer,
# so every offer lacked a currency and failed validation.
_PROPERTY_CASE = {"pricecurrency": "priceCurrency"}


def _microdata_value(element: lxml_html.HtmlElement, name: str | None = None) -> Any:
    tag = element.tag if isinstance(element.tag, str) else ""
    if element.get("content") is not None:
        return element.get("content")
    if tag in _URL_TAGS and name in _TEXT_PROPERTIES:
        text = clean_text(element.text_content())
        if text:
            return text
    if tag in _URL_TAGS:
        return element.get(_URL_TAGS[tag])
    if tag in _SRC_TAGS:
        return element.get("src")
    if tag == "object":
        return element.get("data")
    if tag in {"data", "meter"}:
        return element.get("value")
    if tag == "time" and element.get("datetime"):
        return element.get("datetime")
    return clean_text(element.text_content())


def _microdata_item(element: lxml_html.HtmlElement, depth: int = 0) -> dict[str, Any]:
    item: dict[str, Any] = {"@type": (element.get("itemtype") or "").split()}
    if depth > 8:
        return item

    def visit(parent: lxml_html.HtmlElement) -> None:
        for child in parent:
            if not isinstance(child.tag, str):
                continue
            names = [
                _PROPERTY_CASE.get(name, name) for name in (child.get("itemprop") or "").split()
            ]
            nested = child.get("itemscope") is not None
            if names:
                nested_value = _microdata_item(child, depth + 1) if nested else None
                for name in names:
                    value = nested_value if nested else _microdata_value(child, name)
                    item.setdefault(name, []).append(value)
            if not nested:
                visit(child)

    visit(element)
    return {
        key: value[0] if isinstance(value, list) and len(value) == 1 and key != "@type" else value
        for key, value in item.items()
    }


def microdata_items(document: lxml_html.HtmlElement) -> list[dict[str, Any]]:
    """Top-level microdata items (those that are not a property of another item)."""
    return [
        _microdata_item(element)
        for element in document.xpath("//*[@itemscope]")
        if element.get("itemprop") is None
    ]


def meta_properties(document: lxml_html.HtmlElement) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for meta in document.xpath("//meta[@content]"):
        name = (meta.get("property") or meta.get("name") or "").strip().lower()
        if name:
            result.setdefault(name, []).append(meta.get("content").strip())
    return result


_VALUED_DIRECTIVES = {"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"}


def robots_directives(
    document: lxml_html.HtmlElement | None, header: str | None = None
) -> set[str]:
    """Directives such as ``noindex`` or ``noai`` that apply to this crawler.

    Reads ``<meta name="robots">``, ``<meta name="fashionfinderbot">`` and the
    ``X-Robots-Tag`` header. A header group addressed to another crawler
    (``googlebot: noindex``) does not apply.
    """
    ours = ROBOTS_TOKEN.lower()
    directives: set[str] = set()
    values = []
    if document is not None:
        for meta in document.xpath("//meta[@name and @content]"):
            if meta.get("name", "").strip().lower() in {"robots", ours}:
                values.append(meta.get("content", ""))
    for value in values:
        directives |= {token for token in re.split(r"[,\s]+", value.lower()) if token}
    agent = None
    for token in (header or "").lower().split(","):
        match = re.match(r"\s*([a-z0-9_.-]+)\s*:\s*(.*)$", token)
        if match and match[1] not in _VALUED_DIRECTIVES:
            agent, token = match[1], match[2]
        token = token.strip()
        if token and agent in (None, ours):
            directives.add(token.split(":", 1)[0].strip())
    if "none" in directives:
        directives |= {"noindex", "nofollow"}
    return directives


# --------------------------------------------------------------------------- state JSON


def _path(value: Any, path: str) -> Any:
    """Follow ``a.b[0].c`` or map over ``images[].url``; missing steps give None."""
    current: list[Any] = [value]
    mapped = False
    for step in re.findall(r"[^.\[\]]+|\[\d*\]", path):
        following = []
        for item in current:
            if step == "[]":
                mapped = True
                following.extend(item if isinstance(item, list) else [])
            elif step.startswith("["):
                index = int(step[1:-1])
                if isinstance(item, list) and -len(item) <= index < len(item):
                    following.append(item[index])
            elif isinstance(item, dict) and step in item:
                following.append(item[step])
        current = following
    if mapped:
        return [item for item in current if item is not None]
    return current[0] if current else None


def state_products(
    document: lxml_html.HtmlElement, text: str, configs: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Products from embedded state JSON described by the source definition.

    Each config names ``script_selector`` (an ``id`` such as ``__NEXT_DATA__``) or
    ``script_pattern`` (a regex that ends where the JSON value starts), a
    ``product_path`` and a ``fields`` map from product keys to paths.
    """
    products = []
    for config in configs:
        payload: Any = None
        decoder = json.JSONDecoder(parse_float=Decimal)
        try:
            if config.get("script_id"):
                scripts = document.xpath("//script[@id=$id]", id=config["script_id"])
                payload = (
                    json.loads(scripts[0].text or "", parse_float=Decimal) if scripts else None
                )
            elif config.get("script_pattern"):
                match = re.search(config["script_pattern"], text)
                payload = decoder.raw_decode(text, match.end())[0] if match else None
        except (json.JSONDecodeError, ValueError, IndexError):
            payload = None
        if payload is None:
            continue
        found = (
            _path(payload, config.get("product_path", ""))
            if config.get("product_path")
            else payload
        )
        for node in found if isinstance(found, list) else [found]:
            if not isinstance(node, dict):
                continue
            fields = config.get("fields") or {}
            product = {key: _path(node, path) for key, path in fields.items()}
            products.append(
                {
                    "@type": ["Product"],
                    "name": product.get("name"),
                    "sku": product.get("sku"),
                    "productGroupID": product.get("item_group_id"),
                    "url": product.get("url"),
                    "brand": product.get("brand"),
                    "description": product.get("description"),
                    "image": product.get("images"),
                    "color": product.get("colours"),
                    "size": product.get("sizes"),
                    "category": product.get("category"),
                    "offers": {
                        "@type": "Offer",
                        "price": product.get("price"),
                        "priceCurrency": product.get("currency"),
                        "availability": product.get("availability"),
                        "_regular_price": product.get("original_price"),
                    },
                }
            )
    return products


# --------------------------------------------------------------------------- regular prices

MAX_STATEMENT_MATCHES = 50  # pattern matches read per page; recommendations repeat a shape
_DEVALUE_FORMS = {"Set", "Map", "null"}


@dataclass(frozen=True)
class RegularStatement:
    """The page says a price was reduced from ``regular``.

    ``price`` is the current price it belongs with (None: it belongs to the page's one
    product, whatever its price); ``sku`` names the variant when the page says which.
    Amounts are raw page values, read with the product's currency when matched;
    ``minor_units`` scales amounts given in fillér or cents.
    """

    regular: Any
    price: Any = None
    sku: str | None = None
    minor_units: int = 0


def devalue(payload: list[Any]) -> Any:
    """Hydrate a Nuxt 3 ``__NUXT_DATA__`` payload (the ``devalue`` format).

    The payload is a flat array: index 0 is the root, objects and arrays hold the
    indexes of their values, a negative index is a special value (undefined, NaN...)
    and an array that starts with a type name (``["Reactive", 3]``) wraps a value.
    """
    done: dict[int, Any] = {}

    def value(index: Any, depth: int = 0) -> Any:
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(payload):
            return None
        if index in done:
            return done[index]
        item = payload[index]
        if depth > 200:
            return None
        if isinstance(item, list) and item and isinstance(item[0], str):
            if item[0] in _DEVALUE_FORMS:
                result: Any = (
                    [value(part, depth + 1) for part in item[1:]] if item[0] == "Set" else {}
                )
                done[index] = result
                if item[0] != "Set":
                    pairs = item[1:]
                    for key, part in zip(pairs[::2], pairs[1::2], strict=False):
                        name = value(key, depth + 1) if item[0] == "Map" else key
                        result[str(name)] = value(part, depth + 1)
                return result
            done[index] = None  # a value that refers back to its own wrapper
            done[index] = value(item[1], depth + 1) if len(item) > 1 else None
            return done[index]
        if isinstance(item, list):
            result = done[index] = []
            result.extend(value(part, depth + 1) for part in item)
            return result
        if isinstance(item, dict):
            result = done[index] = {}
            result.update({key: value(part, depth + 1) for key, part in item.items()})
            return result
        done[index] = item
        return item

    return value(0)


def _decode(raw: str, config: Mapping[str, Any]) -> Any:
    try:
        data = json.loads(raw, parse_float=Decimal)
    except (json.JSONDecodeError, ValueError):
        return None
    if config.get("decode") == "devalue":
        return devalue(data) if isinstance(data, list) else None
    return data


_ATTRIBUTE_NAME = re.compile(r"[a-zA-Z][\w.-]*")


def _configured_payloads(
    document: lxml_html.HtmlElement, text: str, config: Mapping[str, Any]
) -> list[tuple[Any, str | None]]:
    """The decoded values one ``regular_price`` entry points at, each with the SKU
    its element names in ``sku_attribute`` (attribute entries only)."""
    if config.get("script_id"):
        scripts = document.xpath("//script[@id=$id]", id=config["script_id"])
        return [(_decode(script.text or "", config), None) for script in scripts[:1]]
    if config.get("attribute"):
        name, sku_name = str(config["attribute"]), config.get("sku_attribute")
        if not _ATTRIBUTE_NAME.fullmatch(name):
            return []
        elements = document.xpath(f"//*[@{name}]")[:MAX_STATEMENT_MATCHES]
        return [
            (_decode(element.get(name) or "", config), element.get(sku_name) if sku_name else None)
            for element in elements
        ]
    payloads: list[tuple[Any, str | None]] = []
    decoder = json.JSONDecoder(parse_float=Decimal)
    for match in list(re.finditer(config["script_pattern"], text))[:MAX_STATEMENT_MATCHES]:
        start = match.end()
        while text[start : start + 1].isspace():
            start += 1
        try:
            payloads.append((decoder.raw_decode(text, start)[0], None))
        except (json.JSONDecodeError, ValueError):
            if text[start : start + 1] == "{":
                payloads.append((js_object(text, start), None))
    return payloads


def _configured_statements(
    document: lxml_html.HtmlElement, text: str, configs: Iterable[Mapping[str, Any]]
) -> list[RegularStatement]:
    statements = []
    for config in configs:
        scale = int(config.get("minor_units") or 0)
        for payload, element_sku in _configured_payloads(document, text, config):
            found = _path(payload, config["items"]) if config.get("items") else payload
            for entry in found if isinstance(found, list) else [found]:
                if entry is None:
                    continue
                if config.get("when") and _path(entry, config["when"]) is not True:
                    continue  # the shop keeps this price but does not show it
                regular = _path(entry, config.get("regular") or "")
                if regular in (None, "") or isinstance(regular, dict | list | bool):
                    continue
                price = _path(entry, config["price"]) if config.get("price") else None
                sku = _path(entry, config["sku"]) if config.get("sku") else element_sku
                statements.append(
                    RegularStatement(
                        regular=regular,
                        price=price,
                        sku=str(sku).strip() if isinstance(sku, str | int) and sku != "" else None,
                        minor_units=scale,
                    )
                )
    return statements


def regular_statements(
    document: lxml_html.HtmlElement,
    text: str,
    meta: Mapping[str, list[str]],
    settings: ExtractionSettings,
) -> list[RegularStatement]:
    """Every place a product page says what its product cost before the reduction.

    Generic: OpenGraph ``product:sale_price:amount`` beside ``product:price:amount``
    (or ``product:original_price:amount``), as New Balance publishes for its sized
    variants, and a GA4 ``view_item`` event whose item names a ``discount`` (Geox).
    Per shop: the source definition's ``extraction.regular_price`` entries, each a
    script ``id``, a ``script_pattern`` that ends where a JSON value starts, or an
    HTML ``attribute`` holding JSON, with ``items``, ``price``, ``regular`` and
    ``sku`` paths inside it; an attribute entry may name the variant in another
    attribute of the same element (``sku_attribute``). A ``when`` path must hold
    JSON ``true`` for an item to count: eMAG and Pepita keep every offer's 30-day
    lowest price in their data but flag the ones the page shows crossed out.
    """

    def one(name: str) -> str | None:
        values = meta.get(name)
        return values[0] if values else None

    statements = []
    sale = one("product:sale_price:amount")
    regular = one("product:original_price:amount") or (
        one("product:price:amount") if sale else None
    )
    current = sale or (one("product:price:amount") if regular else None)
    if regular and current:
        statements.append(RegularStatement(regular=regular, price=current))
    found = view_item(text)
    if found is not None and found.get("original_price") is not None:
        statements.append(RegularStatement(regular=found["original_price"], price=found["price"]))
    statements += _configured_statements(document, text, settings.regular_price)
    return statements


def same_page(url: str, page_url: str) -> bool:
    """The product is the page's own: a variant of its URL, not a linked product."""
    own, page = urlsplit(url), urlsplit(page_url)
    return (own.hostname, own.path.rstrip("/")) == (page.hostname, page.path.rstrip("/"))


# A stated price per unit: JYSK writes its normal price as "12900 Ft /db" (per piece).
_PER_UNIT = re.compile(r"\s*/\s*[^\W\d_]+\.?\s*\Z")


def _stated_amount(value: Any, currency: str | None, scale: int) -> Decimal | None:
    if isinstance(value, str):
        value = _PER_UNIT.sub("", value)
    parsed = _decimal(value, currency)
    return parsed[0].scaleb(-scale) if parsed else None


def stated_regular(
    statements: Iterable[RegularStatement],
    price: Decimal,
    currency: str | None,
    skus: set[str],
    *,
    alone: bool,
) -> Decimal | None:
    """The regular price the page states for a product priced ``price``, or None.

    A statement counts when it names this product's variant (``sku``) or, naming
    none, pairs with exactly this price; a price-less statement counts only when
    the page shows a single product. Every counted statement must agree, so a
    recommended product priced the same but reduced from elsewhere makes it
    ambiguous instead of borrowed. The regular price must be higher.
    """
    found = set()
    for statement in statements:
        if statement.sku is not None and skus and statement.sku not in skus:
            continue
        if statement.price is None:
            if not alone:
                continue
        elif _stated_amount(statement.price, currency, statement.minor_units) != price:
            continue
        regular = _stated_amount(statement.regular, currency, statement.minor_units)
        if regular is not None:
            found.add(regular)
    if len(found) == 1 and (regular := found.pop()) > price:
        return regular
    return None


# --------------------------------------------------------------------------- mapping


def _first(value: Any) -> Any:
    if isinstance(value, list):
        return next((item for item in value if item not in (None, "", [], {})), None)
    return value


def _name(value: Any) -> str | None:
    value = _first(value)
    if isinstance(value, dict):
        value = value.get("name")
    return clean_text(value)


def _price_type(spec: Mapping[str, Any]) -> str:
    value = _first(spec.get("priceType")) or ""
    return str(value).rstrip("/").rsplit("/", 1)[-1] if value else ""


def _internal_address(source: Source, url: str) -> bool:
    """A platform address leaked into the markup, not a page of any storefront.

    Intimissimi names its backend host, production-eu02-calzedonia.demandware.net;
    Calzedonia names the platform's own path, /s/calzedonia-hu/product/...
    Another country's page (/it/...) is a real storefront page, so it still counts.
    """
    host = (urlsplit(url).hostname or "").lower()
    if host != source.host and not host.endswith("." + source.host):
        return True
    return not allowed_url(source, url) and not is_other_market(url)


def _offers(
    value: Any, aliases: Mapping[str, str], depth: int = 0, inherited: str | None = None
) -> list[dict[str, Any]]:
    """Flatten Offer, AggregateOffer and priceSpecification data into plain offers.

    Offers listed inside an ``AggregateOffer`` take its ``priceCurrency`` when they
    name none (Mountex, 2026-12-19).
    """
    if depth > 4 or value is None:
        return []
    values = value if isinstance(value, list) else [value]
    result = []
    for node in values:
        if not isinstance(node, dict):
            continue
        types = _types(node, aliases) or {"Offer"}
        if "AggregateOffer" in types and node.get("offers"):
            outer = node.get("priceCurrency") or inherited
            result.extend(_offers(node["offers"], aliases, depth + 1, outer))
            continue
        price = node.get("price")
        currency = node.get("priceCurrency")
        regular = node.get("_regular_price")
        specs = node.get("priceSpecification") or []
        for spec in specs if isinstance(specs, list) else [specs]:
            if not isinstance(spec, dict):
                continue
            kind = _price_type(spec)
            if kind in REGULAR_PRICE_TYPES:
                regular = regular if regular is not None else spec.get("price")
            elif price is None and kind in {"", "SalePrice"}:
                price = spec.get("price")
            currency = currency or spec.get("priceCurrency")
        currency = currency or inherited
        aggregate = "AggregateOffer" in types and price is None
        if aggregate:
            low, high = node.get("lowPrice"), node.get("highPrice")
            price = low if low is not None and (high is None or str(high) == str(low)) else None
        item = node.get("itemOffered") if isinstance(node.get("itemOffered"), dict) else {}
        result.append(
            {
                "price": price,
                "currency": currency,
                "regular_price": regular,
                "availability": _first(node.get("availability")),
                "sku": _first(node.get("sku")) or _first(item.get("sku")),
                "url": _first(node.get("url")),
                "colour": item.get("color"),
                "size": _name(item.get("size")) if item else None,
                "range": aggregate and price is None,
            }
        )
    return result


def _images(node: Mapping[str, Any]) -> list[Any]:
    value = node.get("image")
    return value if isinstance(value, list) else [value] if value else []


def _gtin(node: Mapping[str, Any]) -> str | None:
    for key in ("gtin", "gtin13", "gtin14", "gtin12", "gtin8", "isbn"):
        value = _first(node.get(key))
        if value:
            return str(value).strip()
    return None


def _unit(
    node: Mapping[str, Any], aliases: Mapping[str, str], parent: Mapping | None = None
) -> dict:
    parent = parent or {}
    group = (
        _first(node.get("isVariantOf"))
        if isinstance(node.get("isVariantOf"), dict | list)
        else None
    )
    return {
        "name": clean_text(_first(node.get("name"))) or parent.get("name"),
        "description": clean_text(_first(node.get("description"))) or parent.get("description"),
        "sku": clean_text(_first(node.get("sku"))) or clean_text(_first(node.get("mpn"))),
        "item_group_id": clean_text(_first(node.get("inProductGroupWithID")))
        or clean_text(_first(node.get("productGroupID")))
        or (clean_text(group.get("productGroupID")) if isinstance(group, dict) else None)
        or parent.get("item_group_id"),
        "url": _first(node.get("url")) if isinstance(_first(node.get("url")), str) else None,
        "brand": _name(node.get("brand")) or parent.get("brand"),
        "gtin": _gtin(node),
        "images": _images(node) or list(parent.get("images") or []),
        "colours": clean_colours(node.get("color")) or [],
        "sizes": clean_list(
            _name(node.get("size"))
            if isinstance(_first(node.get("size")), dict)
            else node.get("size")
        ),
        "category": _name(node.get("category")) or parent.get("category"),
        "offers": _offers(node.get("offers"), aliases),
    }


def _units(node: Mapping[str, Any], aliases: Mapping[str, str]) -> list[dict[str, Any]]:
    """One unit per variant of a ProductGroup, or the product itself."""
    parent = _unit(node, aliases)
    parent["item_group_id"] = parent["item_group_id"] or (
        parent["sku"] if "ProductGroup" in _types(node, aliases) else None
    )
    variants = node.get("hasVariant") or []
    variants = [item for item in (variants if isinstance(variants, list) else [variants])]
    variants = [item for item in variants if isinstance(item, dict) and len(item) > 1]
    if not variants:
        return [parent]
    units = []
    for variant in variants:
        unit = _unit(variant, aliases, parent)
        if not unit["offers"]:
            unit["offers"] = parent["offers"]
        units.append(unit)
    return units


def _decimal(value: Any, currency: Any) -> tuple[Decimal, str | None] | None:
    if value is None or value == "":
        return None
    try:
        return parse_price_text(value if not isinstance(value, float) else str(value), currency)
    except (TypeError, ValueError):
        return None


def _choose_price(
    offers: list[dict[str, Any]], first: bool = False
) -> tuple[dict[str, Any] | None, str | None]:
    """One concrete price for an offer URL, or a rejection reason.

    ``first``: the shop's product block also holds its recommendations' offers
    (Tamaris), so the first priced offer is the product's own.

    A zero amount is a placeholder, not a price: Fashion Days brand pages
    (``/g/formula-1``, 2026-12-19) mark the brand up as a Product priced 0.00.
    """
    priced = []
    zero = False
    for offer in offers:
        parsed = _decimal(offer["price"], offer["currency"])
        if parsed is not None and parsed[0] <= 0:
            zero = True
        elif parsed is not None:
            priced.append((parsed, normalise_availability(offer["availability"]), offer))
    if not priced:
        if any(offer.get("range") for offer in offers):
            return None, "price range without one concrete price"
        if zero:
            return None, ZERO_PRICE
        return None, None
    if first:
        return priced[0][2], None
    distinct = {parsed for parsed, _, _ in priced}
    if len(distinct) > 1:
        distinct = {parsed for parsed, stock, _ in priced if stock == "in_stock"}
    if len(distinct) != 1:
        return None, VARIANT_PRICES
    amount = distinct.pop()
    chosen = next(offer for parsed, _, offer in priced if parsed == amount)
    return chosen, None


def _availability(offers: list[dict[str, Any]]) -> str:
    states = [normalise_availability(offer["availability"]) for offer in offers]
    if "in_stock" in states:
        return "in_stock"
    if states and all(state == "out_of_stock" for state in states):
        return "out_of_stock"
    return "unknown"


def _clean_title(name: str | None, settings: ExtractionSettings) -> str | None:
    if name and settings.title_suffix is not None:
        name = settings.title_suffix.sub("", name).strip()
    return name or None


def _payload(node: Any) -> Any:
    text = json.dumps(node, default=str, ensure_ascii=False)
    if len(text) <= MAX_PAYLOAD_CHARS:
        return json.loads(text)
    if isinstance(node, dict):
        keys = ("@type", "name", "sku", "productGroupID", "url", "offers", "color", "size")
        return json.loads(
            json.dumps({key: node.get(key) for key in keys if key in node}, default=str)
        )
    return None


def _varies_by_size_only(node: Mapping[str, Any]) -> bool:
    """A schema.org ProductGroup whose variants differ only in size."""
    varies = node.get("variesBy")
    values = varies if isinstance(varies, list) else [varies]
    names = {str(value).rstrip("/").rsplit("/", 1)[-1].casefold() for value in values if value}
    return names == {"size"} and isinstance(node.get("url"), str) and bool(node["url"])


def _split_by_offer_url(
    members: list[tuple[Any, dict, dict]],
) -> list[list[tuple[Any, dict, dict]]]:
    """The members regrouped by each offer's own page, when every offer names one.

    Tchibo (2026-12-19) puts a sheet's three sizes under one product ``url`` as
    offers with their own ``?article_id=`` page and price. Each page is a product
    with one concrete price. Offers that name no page of their own stay together,
    so their different prices are still rejected.
    """
    split: dict[str, list[tuple[Any, dict, dict]]] = {}
    for node, unit, holder in members:
        for offer, page in zip(holder["offers"], holder["own"], strict=True):
            if page is None:
                return []
            try:
                key = canonical_url(page)
            except ValueError:
                return []
            split.setdefault(key, []).append(
                (node, unit | {"url": page}, {"offers": [offer], "own": [page]})
            )
    return list(split.values()) if len(split) > 1 else []


def build_products(
    nodes: list[dict[str, Any]],
    *,
    source: Source,
    page_url: str,
    settings: ExtractionSettings,
    breadcrumbs: list[str] | None = None,
    listing_category: str | None = None,
    method: str = "jsonld",
    statements: list[RegularStatement] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Group the units of structured product nodes into one product dict per offer URL.

    ``statements`` (product pages only) fill a missing regular price of the page's
    own products from what the rest of the page says about them.
    """
    groups: dict[str, list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]] = {}
    rejected: list[str] = []
    variant_skus: dict[str, set[str]] = {}
    for node in nodes:
        # Sizes of one product, each on its own "?size=36" page (Zalando, 2026-12-19), are
        # one product with every size; colour variants keep their own pages.
        group_url = node.get("url") if _varies_by_size_only(node) else None
        for unit in _units(node, settings.type_aliases):
            by_url: dict[str, list[dict[str, Any]]] = {}
            own: dict[str, list[str | None]] = {}
            for offer in unit["offers"] or [
                {
                    "price": None,
                    "currency": None,
                    "availability": None,
                    "regular_price": None,
                    "url": None,
                    "sku": None,
                    "colour": None,
                    "size": None,
                    "range": False,
                }
            ]:
                if offer.get("currency") is None and source.extraction.get("currency"):
                    # The shop's definition names the currency its markup misspells
                    # (bikepro.hu's itemprop="pricecurrency", 2026-12-22).
                    offer = offer | {"currency": source.extraction["currency"]}
                offer_url = offer.get("url")
                if offer_url and _internal_address(source, urljoin(page_url, str(offer_url))):
                    offer_url = None  # the page is the offer
                target = str(
                    urljoin(page_url, str(group_url or unit["url"] or offer_url or page_url))
                )
                # A size whose price differs still has a page of its own to split off to.
                page = offer_url or (unit["url"] if group_url else None)
                by_url.setdefault(target, []).append(offer)
                own.setdefault(target, []).append(
                    str(urljoin(page_url, str(page))) if page else None
                )
            for url, offers in by_url.items():
                try:
                    key = canonical_url(url)
                except ValueError:
                    rejected.append("product URL is not an absolute HTTP(S) URL")
                    continue
                groups.setdefault(key, []).append(
                    (node, unit | {"url": url}, {"offers": offers, "own": own[url]})
                )
    products = []
    pending = list(groups.values())
    while pending:
        members = pending.pop(0)
        url = members[0][1]["url"]
        if not allowed_url(source, url):
            rejected.append("product URL is outside the Hungarian storefront")
            continue
        units = [unit for _, unit, _ in members]
        offers = [offer for _, _, holder in members for offer in holder["offers"]]
        chosen, problem = _choose_price(offers, settings.first_offer)
        if problem == VARIANT_PRICES and (split := _split_by_offer_url(members)):
            pending[:0] = split  # each variant has a page and a price of its own
            continue
        if problem:
            rejected.append(problem)
            continue
        first = units[0]
        name = _clean_title(next((unit["name"] for unit in units if unit["name"]), None), settings)
        if not name:
            rejected.append("product has no name")
            continue
        group_id = next((unit["item_group_id"] for unit in units if unit["item_group_id"]), None)
        skus = {unit["sku"] or (chosen or {}).get("sku") for unit in units} - {None}
        sku = skus.pop() if len(skus) == 1 else group_id
        regular = None
        if chosen is not None and chosen.get("regular_price") is not None:
            parsed = _decimal(chosen["regular_price"], chosen["currency"])
            regular = str(parsed[0]) if parsed else None
        if chosen is not None:
            # The variants this offer stands for: the chosen one, then its siblings.
            variant_skus[url] = {
                str(value).strip()
                for value in (chosen.get("sku"), *(unit["sku"] for unit in units))
                if value not in (None, "")
            }
        colours: list[str] = []
        sizes: list[str] = []
        images: list[Any] = []
        for unit in units:
            colours += [colour for colour in unit["colours"] if colour not in colours]
            sizes += [size for size in unit["sizes"] if size not in sizes]
            images += [image for image in unit["images"] if image not in images]
        for offer in offers:
            if offer.get("size") and offer["size"] not in sizes:
                sizes.append(offer["size"])
        label, category_key = map_category(
            breadcrumbs=breadcrumbs or [],
            product_category=first["category"],
            listing_category=listing_category,
            product_name=name,
        )
        products.append(
            {
                "url": url,
                "sku": sku,
                "item_group_id": group_id,
                "name": name,
                "brand": first["brand"] or settings.brand,
                "category": label,
                "category_key": category_key,
                "breadcrumbs": breadcrumbs or [],
                "description": first["description"],
                "gtin": first["gtin"],
                "price": None
                if chosen is None
                else str(_decimal(chosen["price"], chosen["currency"])[0]),
                "currency": None
                if chosen is None
                else _decimal(chosen["price"], chosen["currency"])[1],
                "original_price": regular,
                "images": rank_images(
                    [
                        urljoin(page_url, image) if isinstance(image, str) else image
                        for image in images
                    ]
                ),
                "colours": colours,
                "sizes": sizes,
                "availability": _availability(offers),
                "variant_count": len(units),
                "_extraction": method,
                "_source_payload": _payload(members[0][0]),
            }
        )
    if statements:
        own = [product for product in products if same_page(product["url"], page_url)]
        for product in own:
            if product["original_price"] is not None or product["price"] is None:
                continue
            regular_amount = stated_regular(
                statements,
                Decimal(product["price"]),
                product["currency"],
                variant_skus.get(product["url"], set()),
                alone=len(own) == 1,
            )
            product["original_price"] = str(regular_amount) if regular_amount else None
    return products, rejected


def _merge_meta(product: dict[str, Any], meta: Mapping[str, list[str]], source: Source) -> None:
    """Fill fields the structured data left empty from OpenGraph/product meta tags."""

    def one(name: str) -> str | None:
        values = meta.get(name)
        return values[0] if values else None

    if not product.get("images"):
        product["images"] = rank_images(meta.get("og:image", []))
    if product.get("price") is None and one("product:price:amount"):
        product["price"] = one("product:sale_price:amount") or one("product:price:amount")
        product["currency"] = one("product:price:currency") or one("product:sale_price:currency")
        if one("product:sale_price:amount"):
            product["original_price"] = one("product:price:amount")
    if product.get("original_price") is None and one("product:original_price:amount"):
        product["original_price"] = one("product:original_price:amount")
    if product.get("availability") in (None, "unknown") and one("product:availability"):
        product["availability"] = normalise_availability(one("product:availability"))
    product["brand"] = product.get("brand") or clean_text(one("product:brand") or one("og:brand"))
    product["sku"] = product.get("sku") or clean_text(one("product:retailer_item_id"))
    if not product.get("colours") and one("product:color"):
        product["colours"] = clean_colours(one("product:color"))


def _meta_product(
    meta: Mapping[str, list[str]], page_url: str, source: Source, settings: ExtractionSettings
) -> dict[str, Any] | None:
    def one(name: str) -> str | None:
        values = meta.get(name)
        return values[0] if values else None

    if not one("product:price:amount"):
        return None
    url = one("og:url") or page_url
    url = url if allowed_url(source, urljoin(page_url, url)) else page_url
    product = {
        "url": urljoin(page_url, url),
        "sku": clean_text(one("product:retailer_part_no") or one("product:retailer_item_id")),
        "item_group_id": clean_text(one("product:item_group_id")),
        "name": _clean_title(clean_text(one("og:title")), settings),
        "brand": None,
        "category": None,
        "category_key": None,
        "breadcrumbs": [],
        "description": clean_text(one("og:description")),
        "gtin": None,
        "price": None,
        "currency": None,
        "original_price": None,
        "images": [],
        "colours": [],
        "sizes": clean_list(meta.get("product:size", [])),
        "availability": "unknown",
        "variant_count": 1,
        "_extraction": "opengraph",
        "_source_payload": {
            key: value for key, value in meta.items() if key.startswith(("og:", "product:"))
        },
    }
    _merge_meta(product, meta, source)
    return product


def _analytics_product(
    found: Mapping[str, Any],
    meta: Mapping[str, list[str]],
    page_url: str,
    source: Source,
    settings: ExtractionSettings,
) -> dict[str, Any]:
    """A product from the page's analytics event, with OpenGraph name and photos."""
    og_title = (meta.get("og:title") or [None])[0]
    name = clean_text(str(found["name"])) if found.get("name") else None
    original = found.get("original_price")
    product = {
        "url": page_url,
        "sku": clean_text(str(found["sku"])) if found.get("sku") else None,
        "item_group_id": None,
        "name": _clean_title(name or clean_text(og_title), settings),
        "brand": clean_text(str(found["brand"])) if found.get("brand") else None,
        "category": None,
        "category_key": None,
        "breadcrumbs": [],
        "description": clean_text((meta.get("og:description") or [None])[0]),
        "gtin": None,
        "price": str(found["price"]),
        "currency": found.get("currency") or source.extraction.get("currency"),
        "original_price": str(original) if original else None,
        "images": [],
        "colours": [],
        "sizes": [],
        "availability": "unknown",
        "variant_count": 1,
        "_extraction": "analytics",
        "_source_payload": {key: str(value) for key, value in found.items()},
    }
    _merge_meta(product, meta, source)
    return product


def parse_document(text: str) -> lxml_html.HtmlElement | None:
    try:
        return lxml_html.fromstring(text) if text and text.strip() else None
    except (ValueError, lxml_html.etree.ParserError):
        return None


def extract(
    text: str,
    page_url: str,
    source: Source,
    *,
    listing_category: str | None = None,
    listing: bool = False,
    robots_header: str | None = None,
) -> Extraction:
    """Extract every complete product a page publishes.

    On a product page (``listing=False``) one product node with its variants is
    expected; OpenGraph tags fill gaps. On a listing page only complete product
    nodes are kept (own product URL, name and one concrete price), so a priceless
    category-level ``Product``/``AggregateOffer`` never stands in for the products.
    """
    result = Extraction()
    document = parse_document(text)
    if document is None:
        result.rejected.append(MISSING)
        return result
    result.robots = robots_directives(document, robots_header)
    settings = ExtractionSettings.for_source(source)
    nodes: list[dict] = []
    crumbs: list[list[str]] = []
    for item in json_ld_documents(document):
        _walk(item, settings.type_aliases, nodes, crumbs)
    method = "jsonld"
    if not nodes:
        for item in microdata_items(document):
            _walk(item, settings.type_aliases, nodes, crumbs)
        method = "microdata"
    if not nodes and settings.state:
        nodes = state_products(document, text, settings.state)
        method = "state"
    breadcrumbs = next((trail for trail in crumbs if trail), [])
    meta = meta_properties(document)
    if listing:
        products, rejected = build_products(
            nodes,
            source=source,
            page_url=page_url,
            settings=settings,
            listing_category=listing_category,
            method=method,
        )
        page = canonical_url(page_url)
        for product in products:
            if (
                product["price"] is None
                or product["currency"] is None
                or canonical_url(product["url"]) == page
                or (
                    source.product_pattern
                    and not re.search(source.product_pattern, product["url"], re.IGNORECASE)
                )
            ):
                continue
            result.products.append(product)
        result.method = method if result.products else None
        return result
    products, rejected = build_products(
        nodes,
        source=source,
        page_url=page_url,
        settings=settings,
        breadcrumbs=breadcrumbs if len(nodes) == 1 else [],
        listing_category=listing_category,
        method=method,
        statements=regular_statements(document, text, meta, settings) if nodes else None,
    )
    result.rejected.extend(rejected)
    if nodes and len(products) == 1:
        _merge_meta(products[0], meta, source)
    if not products and not rejected:
        fallback = _meta_product(meta, page_url, source, settings)
        if fallback is not None:
            label, key = map_category(
                breadcrumbs=breadcrumbs,
                listing_category=listing_category,
                product_name=fallback["name"],
            )
            fallback["category"], fallback["category_key"] = label, key
            products = [fallback]
            method = "opengraph"
    if not products and not rejected:
        found = view_item(text)
        if found is not None:
            product = _analytics_product(found, meta, page_url, source, settings)
            label, key = map_category(
                breadcrumbs=breadcrumbs,
                listing_category=listing_category,
                product_name=product["name"],
            )
            product["category"], product["category_key"] = label, key
            products = [product]
            method = "analytics"
    if not products and not result.rejected:
        result.rejected.append(MISSING)
    result.products = [product for product in products if product.get("name")]
    if products and not result.products:
        result.rejected.append("product has no name")
    result.method = method if result.products else None
    return result
