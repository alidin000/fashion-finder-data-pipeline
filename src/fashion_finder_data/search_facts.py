"""What an offer's text says, read once and stored in ``offer_search``.

Reading an offer's text is the slow part of a search: its words, who it is for, and
what kind of item a marketplace offer is. ``store_prepared`` does it where offers are
written (the ingest API, the snapshot). The in-memory catalogue (``prepared``) then reads
the stored facts, not the text, so a woken instance does not read every text again.

The facts follow the rules of the modules in ``_RULE_MODULES``. Any edit to one of
them gives new ``RULES``, and facts stored under older rules are read again. The
in-memory catalogue is not one of them: changing how it keeps offers in memory does not
make every stored fact stale.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.db import DatabaseError, connections, transaction

from .departments import department_for, department_of_text
from .smart_query import _genders_of, offer_genders
from .sources import SOURCES
from .storage import Database
from .text_match import SEARCH_FIELDS, _words, item_types, words_of

log = logging.getLogger(__name__)

_RULE_MODULES = (
    "search_facts.py",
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
# Each write call stores this many offers per transaction, holding the write lock briefly.
STORE_CHUNK = 500
# The change log keeps the last this many changes; a reader further behind reads all.
KEEP_CHANGES = 200_000


@dataclass(frozen=True, slots=True)
class TextFacts:
    """What an offer's text says; stored in ``offer_search``.

    Each field's words are kept once, in the order they first appear. A search only
    asks whether a field has a word (``text_match._quality``), so repeats add nothing.
    """

    words: tuple[str, ...]
    # Where each of text_match.SEARCH_FIELDS ends in ``words``.
    bounds: tuple[int, ...]
    genders: frozenset[str]
    unisex: bool
    # departments.department_for(row, "mixed"): what a marketplace offer is. Only
    # marketplaces need it, and reading it is slow, so it is "" for other shops.
    kind: str


def sells_everything(source_key: str) -> bool:
    """A marketplace: its offers are fashion, home, electronics and more."""
    source = SOURCES.get(source_key)
    return source is not None and source.department == "mixed"


def text_facts(row: dict[str, Any], *, kind: bool) -> TextFacts:
    """Read an offer's text once: the same answers ``row_text``/``_words``,
    ``offer_genders`` and, with ``kind``, ``department_for`` give for it."""
    words: list[str] = []
    bounds: list[int] = []
    for name in SEARCH_FIELDS:
        words += dict.fromkeys(words_of(str(row.get(name) or "")))
        bounds.append(len(words))
    genders, unisex = offer_genders(row)
    found = department_for(row, "mixed") if kind else ""
    return TextFacts(tuple(words), tuple(bounds), genders, unisex, found)


def forget_text_caches() -> None:
    """Empty the text caches after reading many offers' texts.

    Searches use these caches for what shoppers type. Reading every offer's text fills
    them with texts nobody reads again (their facts are kept): about 60 MB on the real
    catalogue, on an instance that has 512 MB for everything.
    """
    for cached in (_words, _genders_of, item_types, department_of_text):
        cached.cache_clear()


def stored_row(offer_id: int, facts: TextFacts) -> tuple:
    """One ``offer_search`` row for ``facts``."""
    return (
        offer_id,
        RULES,
        " ".join(facts.words),
        ",".join(map(str, facts.bounds)),
        " ".join(sorted(facts.genders)),
        facts.unisex,
        facts.kind,
    )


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


def store_prepared(
    database: Database, *, limit: int | None = None, seconds: float | None = None
) -> int:
    """Store the text facts of active offers that have none, or older ones.

    Runs where offers are written (the ingest API, the snapshot), in short transactions:
    IMMEDIATE takes the write lock first, so no other writer changes an offer between
    reading its text and storing what it says. ``limit`` and ``seconds`` stop it early;
    the next call goes on from there. Returns how many offers it stored.
    """
    stored = 0
    stop_at = None if seconds is None else time.monotonic() + seconds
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
                    stored_row(row["id"], text_facts(row, kind=sells_everything(row["source_key"])))
                    for row in rows
                ],
            )
        forget_text_caches()
        stored += len(rows)
        if len(rows) < size or (stop_at is not None and time.monotonic() >= stop_at):
            break
    _forget_old_changes(database)
    return stored


def _forget_old_changes(database: Database) -> None:
    with transaction.atomic(using=database.alias), connections[database.alias].cursor() as cursor:
        cursor.execute(
            "DELETE FROM offer_change WHERE seq <= (SELECT MAX(seq) FROM offer_change) - %s",
            [KEEP_CHANGES],
        )


def store_prepared_quietly(
    database: Database, *, limit: int | None = None, seconds: float | None = None
) -> int:
    """``store_prepared`` that logs a busy database instead of failing the caller."""
    try:
        return store_prepared(database, limit=limit, seconds=seconds)
    except DatabaseError as exc:
        log.warning("prepared text facts not stored: %s", exc)
        return 0
