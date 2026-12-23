"""The catalogue kept in memory, ready to search.

Until 2026-12-22 every search read every offer from SQLite and worked out the same facts
again: whether it may show, what kind of item it is, who it is for, which words it has.
On the real catalogue (34,330 offers) that was about a second on a laptop and 10 to 20
seconds on Render's free instance, which has a tenth of a CPU.

Now the work is done once per offer:

* ``offer_search`` stores what an offer's text says (``search_facts``). The ingest API
  fills it as offers arrive and the snapshot carries it, so a woken instance does not
  read every text again.
* ``Catalogue`` holds every active offer in memory with those facts, its parsed price,
  sizes and colours, and the key that groups it with its other size pages.
* SQLite triggers (catalogue migration 0006) log every changed offer in
  ``offer_change``, whoever wrote it. Before a search the catalogue reads the log and
  reads again only the offers in it.

Render's free instance has 512 MB for everything: the server, and the SQLite file and
photo index in ``/tmp``. The first version of this catalogue (2026-12-22) kept every
stored field of every offer, and Render restarted the instance for going over its limit.
So the catalogue keeps only what a search reads:

* one copy of each value many offers share: shop keys, categories, prices, size and
  colour lists, words, and the text facts the size pages of one product share;
* no photo lists, product codes or descriptions: a result page reads those for its own
  few offers (``display_fields``);
* a full read drops the old offers first and reads in chunks, so the process never
  holds two catalogues, or every row at once.

What depends on the request (the source policies, the clock, the filters) is still
decided for each search in ``public_catalogue``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from operator import attrgetter
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit

from django.db import DatabaseError, connections

from . import search_facts
from .deals import TrackedDrop, deal_for, tracked_drops
from .departments import department_for
from .search_facts import TextFacts, sells_everything
from .sources import SOURCES, Source, allowed_url
from .storage import Database
from .text_match import Term, accepting

log = logging.getLogger(__name__)

# Above this many changed offers a full read is quicker than reading them one by one.
FULL_READ_AT = 8_000
# A full read takes this many offers per query, so it never holds every row at once.
READ_CHUNK = 2_000
# Requests that may wait for a full read; any more are told to try again. The read takes
# up to two minutes on the free 0.1 CPU, and each waiting request holds a server thread:
# with all of them held, /health cannot answer and Render restarts the instance after
# 60 seconds. Keep it below gunicorn's --threads (scripts/render-api-start.sh).
MAX_WAITING = 2
# Catalogues kept in one process: the live one, and a few for tests and tools.
MAX_CATALOGUES = 4
# How long a computed set of tracked price drops is reused when nothing changed.
TRACKED_FOR = timedelta(minutes=10)
# How long a result list worked out for live requests is reused (``Catalogue.reuse``),
# and how many such lists are kept. Offers shown alone share one view across lists
# (``public_catalogue._fold``), so a list costs little more than its pointers.
REUSE_FOR = timedelta(minutes=1)
MAX_REUSED = 4
# Query words whose accepted catalogue words are kept (``Catalogue.accepted``).
MAX_ACCEPTED = 256
T = TypeVar("T")

_COLUMNS = (
    "o.id, r.source_key, r.market_code, o.source_url, o.title, o.brand, o.category, "
    "o.source_category, o.price_amount, o.original_price_amount, o.image_urls, "
    "o.colour_names, o.size_options, o.availability_status, o.source_fetched_at, "
    "s.words, s.bounds, s.genders, s.unisex, s.kind, "
    # The description is only needed to work out facts that are not stored yet.
    "CASE WHEN s.offer_id IS NULL THEN o.description END"
)
_WORDS_AT = 15  # where the stored facts start in a row of _SELECT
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
# Every active offer has the currency and status _ACTIVE asks for.
CURRENCY = "HUF"
STATUS = "active"
_MISSING = object()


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


def _fold_key(*parts: str) -> bytes:
    """A 16-byte digest of the parts that make two size pages one product.

    The parts (shop, host, page path, first photo address) took about 300 bytes per
    offer; any two different sets of parts give different digests in practice.
    """
    digest = hashlib.blake2b(digest_size=16)
    for part in parts:
        data = part.encode("utf-8", "surrogatepass")
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)
    return digest.digest()


class _Pools:
    """One copy of each value many offers share, for one catalogue.

    Only the catalogue's refresh, under its lock, adds to ``values`` and ``facts``.
    ``words`` is never changed once a search may read it: new words go to ``new_words``
    and the catalogue publishes a new dictionary (``Catalogue._read_changed``).
    """

    __slots__ = ("facts", "new_words", "values", "words")

    def __init__(self, words: dict[str, str] | None = None) -> None:
        # Shop keys, categories, colour lists, prices, and what is parsed from them.
        self.values: dict[Any, Any] = {}
        # Every word of the catalogue, once; its keys are also the vocabulary.
        self.words: dict[str, str] = {} if words is None else words
        self.new_words: dict[str, str] = {}
        # Text facts, shared by offers with the same text (the size pages of a product).
        self.facts: dict[TextFacts, TextFacts] = {}

    def text(self, value: Any) -> Any:
        """``value``, or an equal string kept before."""
        if type(value) is not str:
            return value
        return self.values.setdefault(value, value)

    def same(self, value: Any) -> Any:
        """An equal tuple or frozenset kept before, or ``value``."""
        return self.values.setdefault((type(value), value), value)

    def word(self, word: str) -> str:
        found = self.words.get(word)
        return found if found is not None else self.new_words.setdefault(word, word)

    def price(self, value: Any) -> Decimal:
        key = ("price", type(value), value)
        found = self.values.get(key)
        if found is None:
            found = self.values[key] = Decimal(value)
        return found

    def strings(self, value: Any) -> tuple[str, ...] | None:
        """A stored JSON list of strings as a shared tuple; None when it is not one."""
        key = ("strings", type(value), value)
        found = self.values.get(key, _MISSING)
        if found is _MISSING:
            found = _strings(_list(value))
            if found is not None:
                found = self.same(found)
            self.values[key] = found
        return found

    def shop_deal(self, price: Any, was: Any) -> dict[str, Any] | None:
        """The shop's own crossed-out price as a deal (``deals.deal_for``), shared."""
        key = ("deal", type(price), price, type(was), was)
        found = self.values.get(key, _MISSING)
        if found is _MISSING:
            found = self.values[key] = deal_for(
                {"price_amount": price, "original_price_amount": was}
            )
        return found

    def facts_of(self, facts: TextFacts) -> TextFacts:
        """``facts`` with shared words, or equal facts kept before."""
        kept = self.facts.get(facts)
        if kept is None:
            kept = TextFacts(
                tuple([self.word(word) for word in facts.words]),
                self.same(facts.bounds),
                self.same(facts.genders),
                facts.unisex,
                self.text(facts.kind),
            )
            self.facts[kept] = kept
        return kept

    def stored_facts(
        self, words: str, bounds: str, genders: str, unisex: Any, kind: str
    ) -> TextFacts:
        """Facts as ``search_facts.stored_row`` stored them."""
        found = self.values.get(("bounds", bounds))
        if found is None:
            found = self.values[("bounds", bounds)] = self.same(
                tuple(int(end) for end in bounds.split(","))
            )
        sexes = self.values.get(("genders", genders))
        if sexes is None:
            sexes = self.values[("genders", genders)] = self.same(frozenset(genders.split()))
        facts = TextFacts(
            tuple([self.word(word) for word in words.split()]),
            found,
            sexes,
            bool(unisex),
            self.text(kind),
        )
        return self.facts.setdefault(facts, facts)


@dataclass(slots=True, eq=False)
class Prepared:
    """One active offer, with everything a search reads worked out once.

    It keeps the stored fields a search and its result card read; the product code and
    photo list a result page reads from SQLite (``display_fields``).
    """

    id: int
    source_key: str
    market_code: str
    source_url: str
    title: str
    brand: str | None
    category: str | None
    source_category: str | None
    # As stored: a result card shows these as they are.
    price_amount: Any
    original_price_amount: Any
    colour_names: str
    availability_status: str | None
    source_fetched_at: str
    facts: TextFacts
    # The price, check time, colours and sizes read cleanly (public_catalogue._visible).
    ok: bool
    images_ok: bool
    price: Decimal
    checked_at: datetime
    colours: tuple[str, ...]
    sizes: tuple[str, ...]
    # Pages of one shop on the same path with the same first photo are one product:
    # their digest (``_fold_key``), or the offer's id when it has no photo.
    fold_key: bytes | int
    # The shop's own crossed-out price as a deal, or None (deals.deal_for without history).
    shop_deal: dict[str, Any] | None
    # Worked out from the shop's settings; ``source`` is the settings they were read with.
    source: Source | None = None
    department: str = "fashion"
    listed: bool = False
    # The title a lone page shows (public_catalogue._fold); worked out on use.
    single_title: str | None = None
    # What a marketplace offer is (TextFacts.kind), worked out on first use.
    kind: str = ""
    # The result view of this offer shown alone (public_catalogue._fold), made on use.
    view: Any = None

    @property
    def row(self) -> dict[str, Any]:
        """The stored fields the deal and department rules read, as a row."""
        return {
            "id": self.id,
            "source_key": self.source_key,
            "market_code": self.market_code,
            "source_url": self.source_url,
            "title": self.title,
            "brand": self.brand,
            "category": self.category,
            "source_category": self.source_category,
            "price_amount": self.price_amount,
            "original_price_amount": self.original_price_amount,
            "colour_names": self.colour_names,
            "availability_status": self.availability_status,
            "source_fetched_at": self.source_fetched_at,
        }

    def with_source(self) -> Prepared:
        """Read the shop's settings again when they changed since; returns itself."""
        source = SOURCES.get(self.source_key)
        if source is not self.source or self.source is None:
            self.source = source
            home = source.department if source is not None else "fashion"
            if home == "mixed" and not self.kind:
                self.kind = self.facts.kind or department_for(self.row, "mixed")
            self.department = self.kind if home == "mixed" else home
            self.listed = source is not None and allowed_url(source, self.source_url)
            self.view = None
        return self


def prepare(values: tuple, pools: _Pools | None = None) -> Prepared:
    """A ``Prepared`` offer from one row of ``_SELECT``."""
    pools = _Pools() if pools is None else pools
    (
        offer_id,
        source_key,
        market_code,
        source_url,
        title,
        brand,
        category,
        source_category,
        price_amount,
        original_price_amount,
        image_urls,
        colour_names,
        size_options,
        availability_status,
        source_fetched_at,
        words,
        bounds,
        genders,
        unisex,
        kind,
        description,
    ) = values
    text = pools.text
    source_key = text(source_key)
    market_code = text(market_code)
    brand = text(brand)
    category = text(category)
    source_category = text(source_category)
    colour_names = text(colour_names)
    price_amount = text(price_amount)
    original_price_amount = text(original_price_amount)
    availability_status = text(availability_status)
    if words is not None:
        facts = pools.stored_facts(words, bounds, genders, unisex, kind)
    else:
        row = {
            "source_key": source_key,
            "source_url": source_url,
            "title": title,
            "brand": brand,
            "description": description,
            "category": category,
            "source_category": source_category,
            "colour_names": colour_names,
        }
        facts = pools.facts_of(search_facts.text_facts(row, kind=sells_everything(source_key)))
    ok = True
    price = Decimal(0)
    checked_at = datetime.min.replace(tzinfo=UTC)
    colours: tuple[str, ...] | None = ()
    sizes: tuple[str, ...] | None = ()
    try:
        price = pools.price(price_amount)
        checked_at = _utc(source_fetched_at)
        colours = pools.strings(colour_names)
        sizes = pools.strings(size_options)
    except (InvalidOperation, TypeError, ValueError):
        ok = False
    if colours is None or sizes is None or not price.is_finite() or price < 0:
        ok = False
    images_ok = False
    first: Any = None
    try:
        raw = _list(image_urls)
        images_ok = _strings(raw) is not None
        first = raw[0] if isinstance(raw, list) and raw else None
    except (TypeError, ValueError):
        pass
    parts = urlsplit(source_url)
    entry = Prepared(
        id=offer_id,
        source_key=source_key,
        market_code=market_code,
        source_url=source_url,
        title=title,
        brand=brand,
        category=category,
        source_category=source_category,
        price_amount=price_amount,
        original_price_amount=original_price_amount,
        colour_names=colour_names,
        availability_status=availability_status,
        source_fetched_at=source_fetched_at,
        facts=facts,
        ok=ok,
        images_ok=images_ok,
        price=price,
        checked_at=checked_at,
        colours=colours or (),
        sizes=sizes or (),
        fold_key=_fold_key(source_key, parts.netloc, parts.path, first)
        if isinstance(first, str)
        else offer_id,
        # Without a crossed-out price deal_for finds no shop deal.
        shop_deal=pools.shop_deal(price_amount, original_price_amount)
        if ok and original_price_amount
        else None,
    )
    return entry.with_source()


class CatalogueLoading(Exception):
    """The catalogue is being read and enough requests already wait for it."""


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
        self._reading_all = False
        self._waiting = 0
        self._waiting_lock = threading.Lock()
        self._entries: dict[int, Prepared] = {}
        self._list: list[Prepared] = []
        self._pools = _Pools()
        self._seq: int | None = None
        self._identity: tuple[int, int] | None = None
        # Catalogue words that satisfy a query word, for the last few query words.
        self._accepted: OrderedDict[Term, frozenset[str]] = OrderedDict()
        self._tracked: tuple[Any, datetime, dict[int, TrackedDrop]] | None = None
        self._reused: OrderedDict[tuple, tuple[Any, Any, datetime, Any]] = OrderedDict()
        # What the catalogue was last read at: None when changes cannot be followed.
        self.version: tuple | None = None

    def offers(self) -> list[Prepared]:
        """Every active offer, read again where the change log says it changed."""
        with self._current():
            return self._list

    def current_version(self) -> tuple | None:
        """Bring the catalogue up to date and say what it was read at."""
        with self._current():
            return self.version

    @contextmanager
    def _current(self) -> Iterator[None]:
        """Hold the lock with the catalogue up to date, or raise ``CatalogueLoading``."""
        if not self._lock.acquire(blocking=False):
            with self._waiting_lock:
                if self._reading_all and self._waiting >= MAX_WAITING:
                    raise CatalogueLoading
                self._waiting += 1
            self._lock.acquire()
            with self._waiting_lock:
                self._waiting -= 1
        try:
            self._refresh()
            yield
        finally:
            self._lock.release()

    def accepted(self, options: Term) -> frozenset[str]:
        """The catalogue's words that satisfy one query word (``text_match._quality``)."""
        with self._lock:
            found = self._accepted.get(options)
            if found is not None:
                self._accepted.move_to_end(options)
            vocabulary = self._pools.words
        if found is None:
            found = accepting(options, vocabulary)
            with self._lock:
                if vocabulary is self._pools.words:
                    self._accepted[options] = found
                    while len(self._accepted) > MAX_ACCEPTED:
                        self._accepted.popitem(last=False)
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
        with self._lock:
            # Kept only while the catalogue is as it was built from: an older list would
            # keep replaced offers in memory.
            if version is not None and version == self.version:
                self._reused.pop(key, None)
                self._reused[key] = (version, policies, now, value)
                # The oldest list is first: drop it when it is too old or one too many.
                while (
                    len(self._reused) > MAX_REUSED
                    or now - next(iter(self._reused.values()))[2] >= REUSE_FOR
                ):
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
        # Result lists worked out from the offers being replaced would keep them alive.
        self._reused.clear()
        if changed is None or len(changed) > FULL_READ_AT:
            self._reading_all = True
            try:
                self._read_all()
            finally:
                self._reading_all = False
        else:
            self._read_changed(changed)
        self._identity = identity
        self._seq = high
        self.version = None if high is None else (identity, high)

    def _read_all(self) -> None:
        # Drop the old offers before reading new ones, so the process never holds both.
        # A read that fails leaves no position, and the next search reads everything.
        self._seq = None
        self.version = None
        self._entries = {}
        self._list = []
        self._accepted.clear()
        self._pools = _Pools()
        pools = _Pools()
        entries: dict[int, Prepared] = {}
        after = -(2**63)
        with connections[self.database.alias].cursor() as cursor:
            while True:
                # One chunk per query: the rows of one chunk are all in memory at once,
                # and writers can go ahead between chunks.
                cursor.execute(
                    f"{_SELECT} AND o.id > %s ORDER BY o.id LIMIT %s",
                    [search_facts.RULES, after, READ_CHUNK],
                )
                rows = cursor.fetchall()
                for values in rows:
                    entry = prepare(values, pools)
                    entries[entry.id] = entry
                if any(values[_WORDS_AT] is None for values in rows):
                    search_facts.forget_text_caches()
                if len(rows) < READ_CHUNK:
                    break
                after = rows[-1][0]
                rows = []
        pools.words, pools.new_words = pools.new_words, {}
        self._pools = pools
        self._entries = entries
        self._list = list(entries.values())  # read in id order

    def _read_changed(self, ids: list[int]) -> None:
        entries = dict(self._entries)
        for offer_id in ids:
            entries.pop(offer_id, None)
        pools = self._pools
        computed = False
        with connections[self.database.alias].cursor() as cursor:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                marks = ", ".join(["%s"] * len(chunk))
                cursor.execute(f"{_SELECT} AND o.id IN ({marks})", [search_facts.RULES, *chunk])
                for values in cursor.fetchall():
                    entry = prepare(values, pools)
                    entries[entry.id] = entry
                    computed = computed or values[_WORDS_AT] is None
        if computed:
            search_facts.forget_text_caches()
        if pools.new_words:
            # A new dictionary, so a search reading the old one is never disturbed.
            pools.words = {**pools.words, **pools.new_words}
            pools.new_words = {}
            self._accepted.clear()
        # Facts of replaced offers stay in the pool until it is made again from the
        # offers in use.
        if len(pools.facts) > len(entries) + FULL_READ_AT:
            pools.facts = {entry.facts: entry.facts for entry in entries.values()}
        self._entries = entries
        self._list = sorted(entries.values(), key=attrgetter("id"))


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


def display_fields(database: Database, ids: list[int]) -> dict[int, tuple[Any, Any]]:
    """The product code and photo list of a few offers, which the catalogue does not keep.

    An offer deleted since the catalogue was read is missing from the answer.
    """
    found: dict[int, tuple[Any, Any]] = {}
    with connections[database.alias].cursor() as cursor:
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            marks = ", ".join(["%s"] * len(chunk))
            cursor.execute(
                "SELECT id, source_product_id, image_urls FROM retailer_offer"
                f" WHERE id IN ({marks})",
                chunk,
            )
            for offer_id, product_id, image_urls in cursor.fetchall():
                found[offer_id] = (product_id, image_urls)
    return found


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


def warm(database: Database) -> None:
    """Read the catalogue into memory before the first search needs it."""
    try:
        catalogue_for(database).offers()
    except DatabaseError as exc:
        log.warning("catalogue not read ahead: %s", exc)
    finally:
        connections[database.alias].close()
