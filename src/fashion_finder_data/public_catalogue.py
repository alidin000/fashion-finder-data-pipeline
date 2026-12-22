"""Policy-aware read model for the shopper application."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from django.db.models import Count, F, Q

from .deals import TrackedDrop, deal_for, tracked_drops
from .departments import DEPARTMENTS, department_for
from .sizes import matches_size, offer_size_labels, size_fit, size_labels, size_order
from .smart_query import (
    GENDER_CHOICES,
    basic_colours,
    made_for,
    offer_genders,
    relax,
    understand,
)
from .source_policy import SourcePolicy
from .sources import SOURCES, Source, allowed_url
from .storage import Database, offer_rows
from .text_match import (
    fits_type,
    item_types,
    matches_terms,
    query_terms,
    relevance,
    row_text,
)


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _safe_image_url(value: str) -> bool:
    try:
        parts = urlsplit(value)
        return (
            parts.scheme == "https"
            and bool(parts.hostname)
            and not parts.username
            and not parts.password
        )
    except ValueError:
        return False


@lru_cache(maxsize=131_072)
def _listed_url(source: Source, url: str) -> bool:
    # Every search checks the same product links again; the answer depends only on the
    # link and the shop's configuration, which is part of the cache key.
    return allowed_url(source, url)


def _visible(
    row: dict[str, Any], policies: dict[tuple[str, str], SourcePolicy], now: datetime
) -> SourcePolicy | None:
    if row["source_key"] == "demo" and os.environ.get("FASHION_FINDER_DEMO_MODE") != "1":
        return None
    policy = policies.get((row["source_key"], row["market_code"]))
    if policy is None or policy.approval_status != "approved" or not policy.allow_public_listing:
        return None
    if (
        row["status"] != "active"
        or row["availability_status"] == "out_of_stock"
        or row["currency"] != "HUF"
        or row["price_amount"] is None
        or (source := SOURCES.get(row["source_key"])) is None
        or not _listed_url(source, row["source_url"])
    ):
        return None
    try:
        price = Decimal(row["price_amount"])
        checked_at = _utc(row["source_fetched_at"])
        colours = json.loads(row["colour_names"])
        sizes = json.loads(row["size_options"])
        images = json.loads(row["image_urls"]) if policy.allow_image_display else []
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not price.is_finite() or price < 0:
        return None
    if any(
        not isinstance(values, list) or any(not isinstance(item, str) for item in values)
        for values in (colours, sizes, images)
    ):
        return None
    if checked_at > now or checked_at + timedelta(hours=policy.freshness_hours) < now:
        return None
    return policy


_SLUG_ID = re.compile(r"[-_]\d+$")


def _shown_title(title: str) -> str:
    """The title, or a name read from the page address when the shop's name was lost.

    Retro Jeans marks the product link itself as the name, and until 2026-12-19 the
    reader stored that link ("/shop/amora-blouse-pink-21263?category=73").
    """
    if not title.startswith("/"):
        return title
    slug = urlsplit(title).path.rstrip("/").rsplit("/", 1)[-1]
    words = _SLUG_ID.sub("", slug).replace("-", " ").replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else title


def _without_size(title: str, sizes: list[str], *, loose: bool = False) -> str:
    """The title without the size a one-size page adds to it.

    "Női leggings … – kék - L" → "Női leggings … – kék"; "Pulóver (fehér, XS)" →
    "Pulóver (fehér)". Only after " - " or a comma, so "Air Max 90" keeps its 90, unless
    ``loose``: pages already known to be sizes of one product ("… 5-Pack S").
    """
    before = r"(?:\s*[-–,]\s*|\s+)" if loose else r"(?:\s+[-–]\s+|,\s*)"
    spellings = {spelling for raw in sizes for spelling in (raw.strip(), *size_labels(raw))}
    for size in sorted(filter(None, spellings), key=len, reverse=True):
        cut = re.sub(rf"{before}{re.escape(size)}(\)?)\s*$", r"\1", title, flags=re.IGNORECASE)
        if cut != title and cut.strip(" -–,"):
            return cut.rstrip(" -–,")
    return title


def fold_size_pages(
    visible: list[tuple[dict[str, Any], SourcePolicy]], size: str | None = None
) -> list[tuple[dict[str, Any], SourcePolicy]]:
    """One result per product where a shop gives each size, or each listing, its own page.

    On 2026-12-19 New Balance listed ``…_kek?size=L`` and ``…_kek?size=XL`` as two
    products (1,440 pages for about 190 products), About You did the same with ``?vid=``,
    and Retro Jeans showed one product under several ``?category=`` pages. Offers of one
    shop on the same page path with the same first photo are one product. It keeps every
    size and colour; its cheapest page stands for it, or the cheapest page in the chosen
    size, so the link opens that size.
    """
    groups: dict[tuple, list[tuple[dict[str, Any], SourcePolicy]]] = {}
    for row, policy in visible:
        images = json.loads(row["image_urls"])
        parts = urlsplit(row["source_url"])
        key = (row["source_key"], parts.netloc, parts.path, images[0]) if images else (row["id"],)
        groups.setdefault(key, []).append((row, policy))
    folded = []
    for members in groups.values():
        if len(members) == 1:
            row, policy = members[0]
            own = json.loads(row["size_options"])
            title = _without_size(row["title"], own) if len(own) == 1 else row["title"]
            folded.append(({**row, "title": title} if title != row["title"] else row, policy))
            continue

        def order(member: tuple[dict[str, Any], SourcePolicy]) -> tuple:
            row = member[0]
            fits = size is not None and matches_size(size, json.loads(row["size_options"]))
            return (not fits, Decimal(row["price_amount"]), row["id"])

        members.sort(key=order)
        row, policy = members[0]
        sizes: list[str] = []
        colours: list[str] = []
        for member, _ in members:
            sizes += [s for s in json.loads(member["size_options"]) if s not in sizes]
            colours += [c for c in json.loads(member["colour_names"]) if c not in colours]
        sizes.sort(key=lambda raw: size_order((size_labels(raw) or (raw,))[0]))
        title = _without_size(
            _shown_title(row["title"]), json.loads(row["size_options"]), loose=True
        )
        merged = {
            **row,
            "title": title,
            "size_options": json.dumps(sizes, ensure_ascii=False),
            "colour_names": json.dumps(colours, ensure_ascii=False),
        }
        folded.append((merged, policy))
    return folded


def _public_offer(
    row: dict[str, Any],
    policy: SourcePolicy,
    tracked: dict[int, TrackedDrop] | None = None,
) -> dict[str, Any]:
    demo_image = (
        f"/api/v1/demo/images/{row['source_product_id']}"
        if row["source_key"] == "demo"
        and os.environ.get("FASHION_FINDER_DEMO_MODE") == "1"
        and policy.allow_image_display
        and row["image_urls"] != "[]"
        else None
    )
    return {
        "id": row["id"],
        "source_key": row["source_key"],
        "source_name": shop_name(row["source_key"]),
        "source_product_id": row["source_product_id"],
        "title": _shown_title(row["title"]),
        "category": row["category"],
        "price_amount": row["price_amount"],
        "currency": row["currency"],
        "deal": deal_for(row, tracked),
        "source_url": row["source_url"],
        "image_urls": [demo_image]
        if demo_image
        else (
            [url for url in json.loads(row["image_urls"]) if _safe_image_url(url)]
            if policy.allow_image_display and row["source_key"] != "demo"
            else []
        ),
        "colour_names": json.loads(row["colour_names"]),
        "size_options": json.loads(row["size_options"]),
        "availability_status": row["availability_status"],
        "last_checked_at": row["source_fetched_at"],
        "match_type": "style_inspiration",
        "attribution": policy.attribution,
    }


def department_of(row: dict[str, Any]) -> str:
    """What kind of thing the offer is (departments.DEPARTMENTS)."""
    source = SOURCES.get(row["source_key"])
    return department_for(row, source.department if source is not None else "fashion")


def is_fashion(row: dict[str, Any]) -> bool:
    """The search, the Deals tab, the shop list and photo search show fashion only."""
    return department_of(row) == "fashion"


def shop_name(source_key: str) -> str:
    """The shop's own name ("Fashion Days"), not its key ("fashiondays")."""
    from .sources import SOURCES

    source = SOURCES.get(source_key)
    return source.name if source is not None and source.name else source_key


def public_shops(
    engine: Database,
    policies: dict[tuple[str, str], SourcePolicy],
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Shops with offers a search can show now, by name, with how many.

    Counts follow the visibility rules of ``_visible`` that a database can apply:
    active, priced in forint, not sold out and checked within the shop's
    freshness window.
    """
    pairs = _approved_pairs(policies)
    if not pairs:
        return []
    current = now or datetime.now(UTC)
    whole = Q()  # fashion shops: every offer counts
    mixed = Q()  # marketplaces: only offers the search reads as fashion
    for key, market in pairs:
        department = SOURCES[key].department if key in SOURCES else "fashion"
        if department not in ("fashion", "mixed"):
            continue
        cutoff = current - timedelta(hours=policies[(key, market)].freshness_hours)
        window = Q(
            retailer__source_key=key,
            retailer__market_code=market,
            source_fetched_at__gte=cutoff.astimezone(UTC).isoformat(),
            source_fetched_at__lte=current.astimezone(UTC).isoformat(),
        )
        if department == "mixed":
            mixed |= window
        else:
            whole |= window
    from .catalogue.models import RetailerOffer

    shown = (
        RetailerOffer.objects.using(engine.alias)
        .filter(status="active", currency="HUF", price_amount__isnull=False)
        .exclude(availability_status="out_of_stock")
    )
    offers: dict[str, int] = {}
    if whole:
        for row in shown.filter(whole).values("retailer__source_key").annotate(n=Count("id")):
            offers[row["retailer__source_key"]] = row["n"]
    if mixed:
        rows = shown.filter(mixed).values(
            "category", "title", "source_category", source_key=F("retailer__source_key")
        )
        for row in rows:
            if department_for(row, "mixed") == "fashion":
                offers[row["source_key"]] = offers.get(row["source_key"], 0) + 1
    shops = [{"key": key, "name": shop_name(key), "offers": count} for key, count in offers.items()]
    return sorted(shops, key=lambda shop: shop["name"].casefold())


def _approved_pairs(
    policies: dict[tuple[str, str], SourcePolicy], source: str | None = None
) -> list[tuple[str, str]]:
    return [
        (key, market)
        for (key, market), policy in policies.items()
        if policy.approval_status == "approved"
        and policy.allow_public_listing
        and (key != "demo" or os.environ.get("FASHION_FINDER_DEMO_MODE") == "1")
        and (source is None or key == source)
    ]


def _may_sell_clothing(source_key: str) -> bool:
    """A clothing shop or a marketplace; an unknown shop counts as clothing."""
    source = SOURCES.get(source_key)
    return source is None or source.department in ("fashion", "mixed")


def _rows(
    engine: Database,
    policies: dict[tuple[str, str], SourcePolicy],
    *,
    source: str | None = None,
    category: str | None = None,
    offer_id: int | None = None,
    fashion_only: bool = False,
) -> list[dict[str, Any]]:
    pairs = _approved_pairs(policies, source)
    if fashion_only:
        # Shops that sell no clothing at all (IKEA, MediaMarkt…) are left out in the
        # query, so the clothing search does not read their rows only to drop them.
        pairs = [(key, market) for key, market in pairs if _may_sell_clothing(key)]
    if not pairs:
        return []
    approved = Q()
    for key, market in pairs:
        approved |= Q(retailer__source_key=key, retailer__market_code=market)
    filters: dict[str, Any] = {
        "status": "active",
        "currency": "HUF",
        "price_amount__isnull": False,
    }
    if category:
        filters["category"] = category
    if offer_id is not None:
        filters["id"] = offer_id
    return offer_rows(
        engine,
        predicate=approved & ~Q(availability_status="out_of_stock"),
        **filters,
    )


def public_offer(
    engine: Database,
    offer_id: int,
    policies: dict[tuple[str, str], SourcePolicy],
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    current = now or datetime.now(UTC)
    for row in _rows(engine, policies, offer_id=offer_id):
        policy = _visible(row, policies, current)
        if policy is None:
            return None
        return _public_offer(row, policy, tracked_drops(engine, now=current, offer_ids=[offer_id]))
    return None


def search_public_catalogue(
    engine: Database,
    policies: dict[tuple[str, str], SourcePolicy],
    *,
    query: str | None = None,
    category: str | None = None,
    colour: str | None = None,
    size: str | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    source: str | None = None,
    gender: str | None = None,
    on_sale: bool = False,
    sort: str = "price-asc",
    limit: int = 20,
    cursor: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """One page of offers, what the words were read as, and live-filter counts.

    ``facets`` come with the first page only. Each list counts the results that choosing
    one of its values would give, keeping every other filter, so picking a shop still shows
    how many the other shops have.
    """
    if sort not in SORTS:
        raise ValueError("unsupported sort order")
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    for name, amount in (("min price", min_price), ("max price", max_price)):
        if amount is not None and (not amount.is_finite() or amount < 0):
            raise ValueError(f"{name} must be finite and nonnegative")
    if gender and gender not in GENDER_CHOICES:
        raise ValueError("gender must be women, men or kids")
    filters = [query, category, colour, size, str(max_price), source, sort]
    if on_sale:
        filters.append("on-sale")
    if min_price is not None or gender:
        filters += [str(min_price), gender]
    fingerprint = hashlib.sha256(json.dumps(filters).encode()).hexdigest()[:16]
    current = now or datetime.now(UTC)
    understood = understand(query)
    gender = gender or understood.gender
    size = size or understood.size
    want_facets = cursor is None
    if source and not _approved_pairs(policies, source):
        # A shop nobody may list: no rows to read, and nothing to count.
        empty = _FacetCounts().as_dict() if want_facets else None
        return {
            "items": [],
            "next_cursor": None,
            "understood": understood.as_dict([]),
            "facets": empty,
        }
    tracked = tracked_drops(engine, now=current)
    # The facets count across every shop and category, so read them all on the first page.
    rows = _rows(
        engine,
        policies,
        source=None if want_facets else source,
        category=None if want_facets else category,
        fashion_only=True,
    )
    visible = fold_size_pages(
        [
            (row, policy)
            for row in rows
            if (policy := _visible(row, policies, current)) and is_fashion(row)
        ],
        size,
    )
    terms = [term for _, term in understood.words]
    dropped: list[str] = []
    if terms:
        texts = [row_text(row) for row, _ in visible]
        hits = [matches_terms(terms, text) for text in texts]
        if not any(hits) and len(terms) > 1:
            terms, dropped = relax(understood.words, texts)
            hits = [matches_terms(terms, text) for text in texts]
        # A search for shoes skips a title that says it is a ball, whatever its shop's
        # category says.
        wanted = item_types(" ".join(word for word, _ in understood.words if word not in dropped))
        visible = [
            pair
            for pair, hit in zip(visible, hits, strict=True)
            if hit and fits_type(wanted, pair[0]["title"], pair[0]["category"], pair[0]["brand"])
        ]
    colour_terms = query_terms(colour) if colour else None
    counts = _FacetCounts() if want_facets else None
    matches: list[tuple[tuple, dict[str, Any], SourcePolicy]] = []
    for row, policy in visible:
        price = Decimal(row["price_amount"])
        sizes = tuple(json.loads(row["size_options"]))
        genders, unisex = offer_genders(row)
        fit = size_fit(size, sizes) if size else 0
        wants_deal = on_sale or sort == "discount" or counts is not None
        deal = deal_for(row, tracked) if wants_deal else None
        failed = [
            name
            for name, ok in (
                ("source", not source or row["source_key"] == source),
                ("category", not category or row["category"] == category),
                (
                    "price",
                    (min_price is None or price >= min_price)
                    and (max_price is None or price <= max_price),
                ),
                ("size", fit is not None),
                (
                    "colour",
                    not colour_terms
                    or any(
                        matches_terms(colour_terms, name)
                        for name in json.loads(row["colour_names"])
                    ),
                ),
                ("gender", not gender or made_for(gender, genders, unisex)),
                ("on_sale", not on_sale or deal is not None),
            )
            if not ok
        ]
        if counts is not None and len(failed) <= 1:
            counts.add(row, failed[0] if failed else None, price, sizes, genders, unisex, deal)
        if failed:
            continue
        # Accent folding dominates the cost, so score only when the order uses it. An
        # empty query scores 0, as relevance() does, so paging cursors stay the same.
        score = 0.0
        if sort == "relevance" and terms:
            score = relevance(terms, row)
        percent = deal["percent"] if deal else 0
        # Offers that say they are for the chosen person come before those that name
        # nobody; then offers that list the size come before those whose shop lists none.
        tiers = ((0 if unisex or gender in genders else 1,) if gender else ()) + (
            (fit,) if size else ()
        )
        matches.append((_with_tiers(sort, sort_key(sort, row, score, percent), tiers), row, policy))
    page, next_cursor = _page(
        matches, cursor, fingerprint, sort, limit, tiers=bool(gender) + bool(size)
    )
    return {
        "items": [_public_offer(row, policy, tracked) for _, row, policy in page],
        "next_cursor": next_cursor,
        "understood": understood.as_dict(dropped),
        "facets": counts.as_dict() if counts is not None else None,
    }


def _page(
    matches: list[tuple], cursor: str | None, fingerprint: str, sort: str, limit: int, *, tiers=0
) -> tuple[list[tuple], str | None]:
    """Sort ``(key, …)`` matches and return the page after ``cursor`` and the next cursor."""
    matches.sort(key=lambda item: item[0])
    start = 0
    if cursor:
        try:
            payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            if payload["f"] != fingerprint:
                raise ValueError("cursor does not match filters")
            after = _decode_key(sort, payload["k"], tiers=tiers)
        except (ValueError, KeyError, TypeError, InvalidOperation, binascii.Error) as exc:
            raise ValueError("invalid or expired cursor") from exc
        # Keyset paging: continue after the last key shown, even if that offer has
        # since gone out of stock or changed price.
        start = next((i for i, item in enumerate(matches) if item[0] > after), len(matches))
    page = matches[start : start + limit]
    next_cursor = None
    if start + limit < len(matches):
        payload = {"f": fingerprint, "k": _encode_key(page[-1][0])}
        next_cursor = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return page, next_cursor


ALL_DEALS_SORTS = ("discount", "price-asc", "price-desc")
DISCOUNT_STEPS = (20, 40, 60)
# SQLite takes 32,766 bound values; above this many tracked drops, every row is read.
MAX_TRACKED_IDS = 5_000


def _deal_rows(
    engine: Database,
    policies: dict[tuple[str, str], SourcePolicy],
    tracked: dict[int, TrackedDrop],
) -> list[dict[str, Any]]:
    """Rows that can be a deal: a crossed-out price, or a drop in our price history."""
    pairs = _approved_pairs(policies)
    if not pairs:
        return []
    approved = Q()
    for key, market in pairs:
        approved |= Q(retailer__source_key=key, retailer__market_code=market)
    maybe_deal = Q()
    if len(tracked) <= MAX_TRACKED_IDS:
        maybe_deal = (Q(original_price_amount__isnull=False) & ~Q(original_price_amount="")) | Q(
            id__in=sorted(tracked)
        )
    return offer_rows(
        engine,
        predicate=approved & ~Q(availability_status="out_of_stock") & maybe_deal,
        status="active",
        currency="HUF",
        price_amount__isnull=False,
    )


def all_deals(
    engine: Database,
    policies: dict[tuple[str, str], SourcePolicy],
    *,
    department: str | None = None,
    query: str | None = None,
    source: str | None = None,
    min_discount: int = 0,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    sort: str = "discount",
    limit: int = 24,
    cursor: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """One page of deals from every kind of shop, for the All deals tab.

    Each item is a public offer with its ``type`` (departments.DEPARTMENTS). ``facets``
    come with the first page only and count, like the search's, what choosing each value
    would give while keeping the other filters.
    """
    if department is not None and department not in DEPARTMENTS:
        raise ValueError(f"type must be one of {', '.join(DEPARTMENTS)}")
    if sort not in ALL_DEALS_SORTS:
        raise ValueError("sort must be discount, price-asc or price-desc")
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    if not 0 <= min_discount <= 90:
        raise ValueError("min discount must be between 0 and 90")
    for name, amount in (("min price", min_price), ("max price", max_price)):
        if amount is not None and (not amount.is_finite() or amount < 0):
            raise ValueError(f"{name} must be finite and nonnegative")
    filters = ["all-deals", department, query, source, min_discount, str(min_price)]
    filters += [str(max_price), sort]
    fingerprint = hashlib.sha256(json.dumps(filters).encode()).hexdigest()[:16]
    current = now or datetime.now(UTC)
    tracked = tracked_drops(engine, now=current)
    terms = query_terms(query) if query else []
    counts = _DealCounts() if cursor is None else None
    matches: list[tuple[tuple, dict[str, Any], SourcePolicy, str]] = []
    rows = _deal_rows(engine, policies, tracked)
    visible = fold_size_pages(
        [(row, policy) for row in rows if (policy := _visible(row, policies, current))]
    )
    for row, policy in visible:
        deal = deal_for(row, tracked)
        if deal is None or (terms and not matches_terms(terms, row_text(row))):
            continue
        kind = department_of(row)
        price = Decimal(row["price_amount"])
        failed = [
            name
            for name, ok in (
                ("type", not department or kind == department),
                ("source", not source or row["source_key"] == source),
                ("discount", deal["percent"] >= min_discount),
                (
                    "price",
                    (min_price is None or price >= min_price)
                    and (max_price is None or price <= max_price),
                ),
            )
            if not ok
        ]
        if counts is not None and len(failed) <= 1:
            counts.add(kind, row["source_key"], deal["percent"], failed[0] if failed else None)
        if not failed:
            matches.append((sort_key(sort, row, 0.0, deal["percent"]), row, policy, kind))
    page, next_cursor = _page(matches, cursor, fingerprint, sort, limit)
    return {
        "items": [
            {**_public_offer(row, policy, tracked), "type": kind, "type_label": DEPARTMENTS[kind]}
            for _, row, policy, kind in page
        ],
        "next_cursor": next_cursor,
        "facets": counts.as_dict(department) if counts is not None else None,
    }


class _DealCounts:
    """Counts for the All deals filters; ``skip`` is the one filter an offer fails."""

    def __init__(self) -> None:
        self.types: dict[str, int] = {}
        self.shops: dict[str, int] = {}
        self.discounts = dict.fromkeys(DISCOUNT_STEPS, 0)
        self.total = 0

    def add(self, kind: str, source_key: str, percent: int, skip: str | None) -> None:
        if skip in (None, "type"):
            self.types[kind] = self.types.get(kind, 0) + 1
        if skip in (None, "source"):
            self.shops[source_key] = self.shops.get(source_key, 0) + 1
        if skip in (None, "discount"):
            for step in DISCOUNT_STEPS:
                self.discounts[step] += percent >= step
        if skip is None:
            self.total += 1

    def as_dict(self, chosen_type: str | None) -> dict[str, Any]:
        shops = [
            {"key": key, "name": shop_name(key), "count": count}
            for key, count in self.shops.items()
        ]
        return {
            "types": [
                {"key": key, "label": label, "count": self.types.get(key, 0)}
                for key, label in DEPARTMENTS.items()
                if self.types.get(key) or key == chosen_type
            ],
            "shops": sorted(shops, key=lambda shop: (-shop["count"], shop["name"].casefold())),
            "discounts": [{"min": step, "count": count} for step, count in self.discounts.items()],
            "total": self.total,
        }


FACET_SIZES = 40


class _FacetCounts:
    """Counts for the live filters; ``skip`` is the one filter this offer fails, if any."""

    def __init__(self) -> None:
        self.sources: dict[str, int] = {}
        self.categories: dict[str, int] = {}
        self.sizes: dict[str, int] = {}
        self.colours: dict[str, int] = {}
        self.genders = dict.fromkeys(GENDER_CHOICES, 0)
        self.on_sale = 0
        self.low: Decimal | None = None
        self.high: Decimal | None = None

    def add(self, row, skip, price, sizes, genders, unisex, deal) -> None:
        if skip in (None, "source"):
            self.sources[row["source_key"]] = self.sources.get(row["source_key"], 0) + 1
        if skip in (None, "category") and row["category"]:
            self.categories[row["category"]] = self.categories.get(row["category"], 0) + 1
        if skip in (None, "size"):
            for label in offer_size_labels(sizes):
                self.sizes[label] = self.sizes.get(label, 0) + 1
        if skip in (None, "colour"):
            for name in basic_colours(row["colour_names"]):
                self.colours[name] = self.colours.get(name, 0) + 1
        # Like sizes, a person counts the offers that say they are for them; offers that
        # name nobody still show when one is chosen, after those.
        if skip in (None, "gender"):
            for choice in GENDER_CHOICES:
                self.genders[choice] += unisex or choice in genders
        if skip in (None, "on_sale") and deal is not None:
            self.on_sale += 1
        if skip in (None, "price"):
            self.low = price if self.low is None else min(self.low, price)
            self.high = price if self.high is None else max(self.high, price)

    def as_dict(self) -> dict[str, Any]:
        def by_count(counts: dict[str, int]) -> list[tuple[str, int]]:
            return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

        top_sizes = by_count(self.sizes)[:FACET_SIZES]
        return {
            "sources": [
                {"value": key, "label": shop_name(key), "count": count}
                for key, count in by_count(self.sources)
            ],
            "categories": [
                {"value": key, "count": count} for key, count in by_count(self.categories)
            ],
            "sizes": [
                {"value": label, "count": count}
                for label, count in sorted(top_sizes, key=lambda item: size_order(item[0]))
            ],
            "genders": [{"value": key, "count": count} for key, count in self.genders.items()],
            "colours": [{"value": key, "count": count} for key, count in by_count(self.colours)],
            "on_sale": self.on_sale,
            "price": None
            if self.low is None
            else {"min": _money(self.low), "max": _money(self.high)},
        }


def _money(value: Decimal) -> str:
    return format(value.normalize(), "f")


SORTS = {"price-asc", "price-desc", "recent", "relevance", "discount"}


def sort_key(sort: str, row: dict[str, Any], score: float = 0.0, percent: int = 0) -> tuple:
    """Total order for one sort; the offer id breaks ties."""
    price = Decimal(row["price_amount"])
    if sort == "discount":
        return (-percent, price, row["id"])
    if sort == "recent":
        return (-_utc(row["source_fetched_at"]).timestamp(), row["id"])
    if sort == "price-desc":
        return (-price, row["id"])
    if sort == "relevance":
        return (-round(score, 6), price, row["id"])
    return (price, row["id"])


def _with_tiers(sort: str, key: tuple, tiers: tuple) -> tuple:
    """Put the who-and-size tiers into a sort key.

    "Best match" keeps the closer match first and uses the tiers to break ties, so a
    sneaker that names men never jumps above football boots that match every word.
    The other orders are the shopper's own, and the tiers come first.
    """
    if sort == "relevance":
        return (key[0], *tiers, *key[1:])
    return (*tiers, *key)


def _encode_key(key: tuple) -> list:
    return [str(value) if isinstance(value, Decimal) else value for value in key]


def _decode_key(sort: str, values: list, *, tiers: int = 0) -> tuple:
    types = {
        "recent": (float, int),
        "price-desc": (Decimal, int),
        "relevance": (float, Decimal, int),
        "discount": (int, Decimal, int),
        "price-asc": (Decimal, int),
    }[sort]
    types = _with_tiers(sort, types, (int,) * tiers)
    if not isinstance(values, list) or len(values) != len(types):
        raise ValueError("cursor key has the wrong shape")
    return tuple(kind(value) for kind, value in zip(types, values, strict=True))
