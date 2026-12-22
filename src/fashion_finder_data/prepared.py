"""The catalogue kept in memory, ready to search.

Until 2026-12-22 every search read every offer from SQLite and worked out the same facts
again: whether it may show, what kind of item it is, who it is for, which words it has.
On the real catalogue (34,330 offers) that was about a second on a laptop and 10 to 20
seconds on Render's free instance, which has a tenth of a CPU.

Now the work is done once per offer:

* ``offer_search`` stores what an offer's text says: its words, who it is for and what
  kind of item it names. The ingest API fills it as offers arrive (``store_prepared``)
  and the snapshot carries it, so a woken instance does not read every text again.
* ``Catalogue`` holds every active offer in memory with those facts, its parsed price,
  sizes and colours, and the key that groups it with its other size pages.
* SQLite triggers (catalogue migration 0006) log every changed offer in
  ``offer_change``, whoever wrote it. Before a search the catalogue reads the log and
  reads again only the offers in it.

What depends on the request (the source policies, the clock, the filters) is still
decided for each search in ``public_catalogue``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit

from django.db import DatabaseError, connections, transaction

from .deals import TrackedDrop, deal_for, tracked_drops
from .departments import department_for
from .smart_query import offer_genders
from .sources import SOURCES, Source, allowed_url
from .storage import Database
from .text_match import SEARCH_FIELDS, Term, accepting, words_of

log = logging.getLogger(__name__)

# The stored text facts follow these modules' rules. Any edit to one of them gives new
# RULES, and rows read with older rules are read again instead of trusted.
_RULE_MODULES = (
    "prepared.py",
    "text_match.py",
    "smart_query.py",
    "departments.py",
    "taxonomy.py",
    "hungarian.py",
    "sizes.py",
)


def _rules() -> str:
    digest = hashlib.sha256()
    for name in _RULE_MODULES:
        digest.update((Path(__file__).parent / name).read_bytes())
    return digest.hexdigest()[:16]


RULES = _rules()
# Above this many changed offers a full read is quicker than reading them one by one.
FULL_READ_AT = 8_000
# Each write call stores this many offers per transaction, holding the write lock briefly.
STORE_CHUNK = 500
# The change log keeps the last this many changes; a reader further behind reads all.
KEEP_CHANGES = 200_000
# Catalogues kept in one process: the live one, and a few for tests and tools.
MAX_CATALOGUES = 4
# How long a computed set of tracked price drops is reused when nothing changed.
TRACKED_FOR = timedelta(minutes=10)
# How long a result list worked out for live requests is reused (``Catalogue.reuse``),
# and how many such lists are kept.
REUSE_FOR = timedelta(minutes=1)
MAX_REUSED = 16
T = TypeVar("T")

_COLUMNS = (
    "o.id, r.source_key, r.market_code, o.source_product_id, o.source_url, o.title, "
    "o.brand, o.category, o.source_category, o.price_amount, o.currency, "
    "o.original_price_amount, o.image_urls, o.colour_names, o.size_options, "
    "o.availability_status, o.source_fetched_at, o.status, "
    "s.words, s.bounds, s.genders, s.unisex, s.kind, "
    # The description is only needed to work out facts that are not stored yet.
    "CASE WHEN s.offer_id IS NULL THEN o.description END"
)
_ROW_KEYS = (
    "id",
    "source_key",
    "market_code",
    "source_product_id",
    "source_url",
    "title",
    "brand",
    "category",
    "source_category",
    "price_amount",
    "currency",
    "original_price_amount",
    "image_urls",
    "colour_names",
    "size_options",
    "availability_status",
    "source_fetched_at",
    "status",
)
# The offers a search can show at all; the same rules as public_catalogue._rows.
_ACTIVE = (
    "o.status = 'active' AND o.currency = 'HUF' AND o.price_amount IS NOT NULL "
    "AND NOT (o.availability_status = 'out_of_stock')"
)
_SELECT = (
    f"SELECT {_COLUMNS} FROM retailer_offer o JOIN retailer r ON r.id = o.retailer_id "
    "LEFT JOIN offer_search s ON s.offer_id = o.id AND s.rules = %s "
    f"WHERE {_ACTIVE}"
)


@dataclass(frozen=True, slots=True)
class TextFacts:
    """What an offer's text says; stored in ``offer_search``."""

    words: tuple[str, ...]
    # Where each of text_match.SEARCH_FIELDS ends in ``words``.
    bounds: tuple[int, ...]
    genders: frozenset[str]
    unisex: bool
    # departments.department_for(row, "mixed"): what a marketplace offer is. Only
    # marketplaces need it, and reading it is slow, so it is "" for other shops.
    kind: str


def _sells_everything(source_key: str) -> bool:
    source = SOURCES.get(source_key)
    return source is not None and source.department == "mixed"


def text_facts(row: dict[str, Any], *, kind: bool) -> TextFacts:
    """Read an offer's text once: the same answers ``row_text``/``_words``,
    ``offer_genders`` and, with ``kind``, ``department_for`` give for it."""
    words: list[str] = []
    bounds: list[int] = []
    for name in SEARCH_FIELDS:
        words += map(sys.intern, words_of(str(row.get(name) or "")))
        bounds.append(len(words))
    genders, unisex = offer_genders(row)
    found = department_for(row, "mixed") if kind else ""
    return TextFacts(tuple(words), tuple(bounds), genders, unisex, found)


def _stored_facts(words: str, bounds: str, genders: str, unisex: Any, kind: str) -> TextFacts:
    return TextFacts(
        tuple(map(sys.intern, words.split())),
        tuple(int(end) for end in bounds.split(",")),
        frozenset(genders.split()),
        bool(unisex),
        kind,
    )


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _strings(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        return None
    return tuple(value)


def _list(text: str) -> Any:
    """``json.loads``, quicker for the empty list most offers store."""
    return [] if text == "[]" else json.loads(text)


@lru_cache(maxsize=131_072)
def _listed(source: Source, url: str) -> bool:
    return allowed_url(source, url)


@dataclass(slots=True, eq=False)
class Prepared:
    """One active offer, with everything a search reads worked out once."""

    id: int
    # The stored fields a result card and the deal rules read (no description).
    row: dict[str, Any]
    facts: TextFacts
    # The price, check time, colours and sizes read cleanly (public_catalogue._visible).
    ok: bool
    images_ok: bool
    price: Decimal
    checked_at: datetime
    colours: tuple[str, ...]
    sizes: tuple[str, ...]
    # Pages of one shop on the same path with the same first photo are one product.
    fold_key: tuple
    # The shop's own crossed-out price as a deal, or None (deals.deal_for without history).
    shop_deal: dict[str, Any] | None
    # Worked out from the shop's settings; ``source`` is the settings they were read with.
    source: Source | None = None
    department: str = "fashion"
    listed: bool = False
    # The title a lone page shows (public_catalogue._fold); worked out on use.
    single_title: str | None = field(default=None)
    # What a marketplace offer is (TextFacts.kind), worked out on first use.
    kind: str = ""

    def with_source(self) -> Prepared:
        """Read the shop's settings again when they changed since; returns itself."""
        source = SOURCES.get(self.row["source_key"])
        if source is not self.source or self.source is None:
            self.source = source
            home = source.department if source is not None else "fashion"
            if home == "mixed" and not self.kind:
                self.kind = self.facts.kind or department_for(self.row, "mixed")
            self.department = self.kind if home == "mixed" else home
            self.listed = source is not None and _listed(source, self.row["source_url"])
        return self


def prepare(values: tuple, facts: TextFacts | None = None) -> Prepared:
    """A ``Prepared`` offer from one row of ``_SELECT``."""
    row = dict(zip(_ROW_KEYS, values[: len(_ROW_KEYS)], strict=True))
    if facts is None:
        stored = values[len(_ROW_KEYS) : len(_ROW_KEYS) + 5]
        if stored[0] is not None:
            facts = _stored_facts(*stored)
        else:
            facts = text_facts(
                {**row, "description": values[len(_ROW_KEYS) + 5]},
                kind=_sells_everything(row["source_key"]),
            )
    ok = True
    price = Decimal(0)
    checked_at = datetime.min.replace(tzinfo=UTC)
    colours: tuple[str, ...] | None = ()
    sizes: tuple[str, ...] | None = ()
    try:
        price = Decimal(row["price_amount"])
        checked_at = _utc(row["source_fetched_at"])
        colours = _strings(_list(row["colour_names"]))
        sizes = _strings(_list(row["size_options"]))
    except (InvalidOperation, TypeError, ValueError):
        ok = False
    if colours is None or sizes is None or not price.is_finite() or price < 0:
        ok = False
    images: tuple[str, ...] | None = None
    first: Any = None
    try:
        raw = _list(row["image_urls"])
        images = _strings(raw)
        first = raw[0] if isinstance(raw, list) and raw else None
    except (TypeError, ValueError):
        pass
    parts = urlsplit(row["source_url"])
    fold_key = (
        (row["source_key"], parts.netloc, parts.path, first)
        if isinstance(first, str)
        else (row["id"],)
    )
    entry = Prepared(
        id=row["id"],
        row=row,
        facts=facts,
        ok=ok,
        images_ok=images is not None,
        price=price,
        checked_at=checked_at,
        colours=colours or (),
        sizes=sizes or (),
        fold_key=fold_key,
        # Without a crossed-out price deal_for finds no shop deal.
        shop_deal=deal_for(row) if ok and row["original_price_amount"] else None,
    )
    return entry.with_source()


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        status = os.stat(path)
    except OSError:
        return None
    return (status.st_dev, status.st_ino)


class Catalogue:
    """Every active offer of one database, prepared, and kept up to date from the log."""

    def __init__(self, database: Database) -> None:
        self.database = database
        self._lock = threading.Lock()
        self._entries: dict[int, Prepared] = {}
        self._list: list[Prepared] = []
        self._seq: int | None = None
        self._identity: tuple[int, int] | None = None
        # Folded words of the whole catalogue, for matching query words (``accepted``).
        self._vocabulary: frozenset[str] = frozenset()
        self._accepted: dict[Term, frozenset[str]] = {}
        self._tracked: tuple[Any, datetime, dict[int, TrackedDrop]] | None = None
        self._reused: OrderedDict[tuple, tuple[Any, Any, datetime, Any]] = OrderedDict()
        # What the catalogue was last read at: None when changes cannot be followed.
        self.version: tuple | None = None

    def offers(self) -> list[Prepared]:
        """Every active offer, read again where the change log says it changed."""
        with self._lock:
            self._refresh()
            return self._list

    def current_version(self) -> tuple | None:
        """Bring the catalogue up to date and say what it was read at."""
        with self._lock:
            self._refresh()
            return self.version

    def accepted(self, options: Term) -> frozenset[str]:
        """The catalogue's words that satisfy one query word (``text_match._quality``)."""
        with self._lock:
            found = self._accepted.get(options)
            vocabulary = self._vocabulary
        if found is None:
            found = accepting(options, vocabulary)
            with self._lock:
                if vocabulary is self._vocabulary:
                    self._accepted[options] = found
        return found

    def reuse(self, key: tuple, policies: Any, now: datetime, build: Callable[[], T]) -> T:
        """``build()``, or what it gave for this catalogue and these policies in the last
        minute. For live requests only: a request with its own clock builds afresh."""
        with self._lock:
            version = self.version
            found = self._reused.get(key)
        if (
            found is not None
            and version is not None
            and found[0] == version
            and timedelta(0) <= now - found[2] < REUSE_FOR
            and found[1] == policies
        ):
            return found[3]
        value = build()
        if version is not None:
            with self._lock:
                self._reused[key] = (version, policies, now, value)
                self._reused.move_to_end(key)
                while len(self._reused) > MAX_REUSED:
                    self._reused.popitem(last=False)
        return value

    def tracked(self, now: datetime) -> dict[int, TrackedDrop]:
        """Recent price drops, worked out again after a change or every ten minutes."""
        with self._lock:
            cached = self._tracked
            version = self.version
        if (
            cached is not None
            and version is not None
            and cached[0] == version
            and timedelta(0) <= now - cached[1] < TRACKED_FOR
        ):
            return cached[2]
        drops = tracked_drops(self.database, now=now)
        with self._lock:
            self._tracked = (version, now, drops)
        return drops

    def _refresh(self) -> None:
        identity = _identity(self.database.path)
        high = _high_water(self.database)
        changed = None
        if (
            high is not None
            and self._seq is not None
            and identity == self._identity
            and high >= self._seq
        ):
            if high == self._seq:
                return
            changed = _changed_since(self.database, self._seq, high)
        if changed is None or len(changed) > FULL_READ_AT:
            self._read_all()
        else:
            self._read_changed(changed)
        self._identity = identity
        self._seq = high
        self.version = None if high is None else (identity, high)

    def _publish(self, entries: dict[int, Prepared], new_words: set[str]) -> None:
        self._entries = entries
        self._list = sorted(entries.values(), key=lambda entry: entry.id)
        if new_words - self._vocabulary:
            self._vocabulary = self._vocabulary | new_words
            self._accepted = {}

    def _read_all(self) -> None:
        entries: dict[int, Prepared] = {}
        words: set[str] = set()
        with connections[self.database.alias].cursor() as cursor:
            cursor.execute(_SELECT, [RULES])
            for values in cursor.fetchall():
                entry = prepare(values)
                entries[entry.id] = entry
                words.update(entry.facts.words)
        self._vocabulary = frozenset()
        self._publish(entries, words)

    def _read_changed(self, ids: list[int]) -> None:
        entries = dict(self._entries)
        words: set[str] = set()
        for offer_id in ids:
            entries.pop(offer_id, None)
        with connections[self.database.alias].cursor() as cursor:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                marks = ", ".join(["%s"] * len(chunk))
                cursor.execute(f"{_SELECT} AND o.id IN ({marks})", [RULES, *chunk])
                for values in cursor.fetchall():
                    entry = prepare(values)
                    entries[entry.id] = entry
                    words.update(entry.facts.words)
        self._publish(entries, words)


# The triggers migration 0006 creates. Django rebuilds a SQLite table for some schema
# changes, which drops its triggers; without all of them the log may miss changes, so
# the catalogue then reads every offer for every search instead of trusting it.
TRIGGERS = (
    "offer_change_insert",
    "offer_change_update",
    "offer_search_stale",
    "offer_change_delete",
    "offer_change_price",
    "offer_change_retailer",
)
_HIGH_WATER = (
    "SELECT (SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name IN ({})),"
    " (SELECT seq FROM sqlite_sequence WHERE name = 'offer_change')"
).format(", ".join(f"'{name}'" for name in TRIGGERS))


def _high_water(database: Database) -> int | None:
    """The last change logged, or None when the database does not log every change."""
    with connections[database.alias].cursor() as cursor:
        cursor.execute(_HIGH_WATER)
        triggers, seq = cursor.fetchone()
    if triggers != len(TRIGGERS):
        log.warning("offer change triggers missing; every search reads the whole catalogue")
        return None
    return seq or 0


def _changed_since(database: Database, after: int, upto: int) -> list[int] | None:
    """Offers changed after ``after``; None when the log no longer reaches back so far."""
    with connections[database.alias].cursor() as cursor:
        cursor.execute("SELECT MIN(seq) FROM offer_change")
        (oldest,) = cursor.fetchone()
        if oldest is None or oldest > after + 1:
            return None
        cursor.execute(
            "SELECT DISTINCT offer_id FROM offer_change WHERE seq > %s AND seq <= %s",
            [after, upto],
        )
        return [offer_id for (offer_id,) in cursor.fetchall()]


_catalogues: OrderedDict[tuple[str, str], Catalogue] = OrderedDict()
_catalogues_lock = threading.Lock()


def catalogue_for(database: Database) -> Catalogue:
    """The process's catalogue for one database."""
    key = (database.alias, str(database.path))
    with _catalogues_lock:
        catalogue = _catalogues.get(key)
        if catalogue is None:
            catalogue = _catalogues[key] = Catalogue(database)
            while len(_catalogues) > MAX_CATALOGUES:
                _catalogues.popitem(last=False)
        _catalogues.move_to_end(key)
        return catalogue


def store_prepared(database: Database, *, limit: int | None = None) -> int:
    """Store the text facts of active offers that have none, or older ones.

    Runs where offers are written (the ingest API, the snapshot), in short transactions:
    IMMEDIATE takes the write lock first, so no other writer changes an offer between
    reading its text and storing what it says. Returns how many offers it stored.
    """
    stored = 0
    connection = connections[database.alias]
    while limit is None or stored < limit:
        size = STORE_CHUNK if limit is None else min(STORE_CHUNK, limit - stored)
        with transaction.atomic(using=database.alias), connection.cursor() as cursor:
            cursor.execute(
                "SELECT o.id, r.source_key, o.title, o.brand, o.description, o.category,"
                " o.source_category, o.colour_names, o.source_url FROM retailer_offer o"
                " JOIN retailer r ON r.id = o.retailer_id"
                " LEFT JOIN offer_search s ON s.offer_id = o.id"
                " WHERE o.status = 'active' AND (s.offer_id IS NULL OR s.rules != %s)"
                " LIMIT %s",
                [RULES, size],
            )
            rows = [dict(zip(_STORE_KEYS, values, strict=True)) for values in cursor]
            if not rows:
                break
            cursor.executemany(
                "INSERT OR REPLACE INTO offer_search"
                " (offer_id, rules, words, bounds, genders, unisex, kind)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [
                    _stored_row(
                        row["id"], text_facts(row, kind=_sells_everything(row["source_key"]))
                    )
                    for row in rows
                ],
            )
        stored += len(rows)
        if len(rows) < size:
            break
    _forget_old_changes(database)
    return stored


_STORE_KEYS = (
    "id",
    "source_key",
    "title",
    "brand",
    "description",
    "category",
    "source_category",
    "colour_names",
    "source_url",
)


def _stored_row(offer_id: int, facts: TextFacts) -> tuple:
    return (
        offer_id,
        RULES,
        " ".join(facts.words),
        ",".join(map(str, facts.bounds)),
        " ".join(sorted(facts.genders)),
        facts.unisex,
        facts.kind,
    )


def _forget_old_changes(database: Database) -> None:
    with transaction.atomic(using=database.alias), connections[database.alias].cursor() as cursor:
        cursor.execute(
            "DELETE FROM offer_change WHERE seq <= (SELECT MAX(seq) FROM offer_change) - %s",
            [KEEP_CHANGES],
        )


def store_prepared_quietly(database: Database, *, limit: int | None = None) -> int:
    """``store_prepared`` that logs a busy database instead of failing the caller."""
    try:
        return store_prepared(database, limit=limit)
    except DatabaseError as exc:
        log.warning("prepared text facts not stored: %s", exc)
        return 0


def warm(database: Database) -> None:
    """Read the catalogue into memory before the first search needs it."""
    try:
        catalogue_for(database).offers()
    except DatabaseError as exc:
        log.warning("catalogue not read ahead: %s", exc)
    finally:
        connections[database.alias].close()
