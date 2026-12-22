"""The in-memory catalogue (``prepared``) follows every change, whoever writes it."""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fashion_finder_data import prepared
from fashion_finder_data.prepared import RULES, TRIGGERS, Catalogue, store_prepared
from fashion_finder_data.public_catalogue import search_public_catalogue
from fashion_finder_data.schema import RetailerOffer
from fashion_finder_data.source_policy import SourcePolicy
from fashion_finder_data.storage import open_database, upsert_offer
from fashion_finder_data.text_match import _quality, accepting, query_words, words_of

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
POLICIES = {
    ("reserved", "HU"): SourcePolicy(
        source_key="reserved",
        approval_status="approved",
        evidence_ref="local test fixture only",
        allow_public_listing=True,
    )
}


def offer(code: str, title: str, price: str = "20000", **fields) -> RetailerOffer:
    url = f"https://www.reserved.com/hu/hu/item-{code}-1a"
    return RetailerOffer(
        source_key="reserved",
        source_url=url,
        canonical_url=url,
        source_product_id=code,
        title=title,
        price_amount=Decimal(price),
        currency="HUF",
        source_fetched_at=NOW - timedelta(hours=1),
        **fields,
    )


def found(database, query: str) -> list[tuple[str, str]]:
    items = search_public_catalogue(database, POLICIES, query=query, now=NOW)["items"]
    return [(item["source_product_id"], item["price_amount"]) for item in items]


def test_a_change_written_through_another_connection_reaches_the_next_search(tmp_path) -> None:
    # The command line, the ingest API and live re-checks each write through their own
    # connection; the search must not keep showing what they replaced.
    path = tmp_path / "catalog.sqlite"
    database = open_database(path)
    upsert_offer(database, offer("111aa", "Gyapjúkabát"))
    assert found(database, "kabát") == [("111aa", "20000")]
    assert store_prepared(database) == 1
    with sqlite3.connect(path) as other:
        other.execute("UPDATE retailer_offer SET title = 'Pamut pulóver', price_amount = '15000'")
        # The stored words were the old title's; SQLite drops them with the change.
        assert other.execute("SELECT COUNT(*) FROM offer_search").fetchone() == (0,)
    assert found(database, "kabát") == []
    assert found(database, "pulóver") == [("111aa", "15000")]


def test_stored_text_facts_read_the_same_as_reading_the_text(tmp_path, monkeypatch) -> None:
    database = open_database(tmp_path / "catalog.sqlite")
    upsert_offer(
        database,
        offer(
            "111aa",
            "Női gyapjúkabát – fekete - M",
            brand="Reserved",
            category="coats",
            description="Meleg, bélelt kabát.",
            colour_names=["fekete"],
            size_options=["M"],
        ),
    )
    upsert_offer(database, offer("222bb", "Men's running shoes", category="shoes"))
    upsert_offer(database, offer("333cc", "Unisex kapucnis felső", colour_names=["szürke"]))

    def facts(catalogue: Catalogue) -> dict:
        return {entry.id: entry.facts for entry in catalogue.offers()}

    read = facts(Catalogue(database))
    assert store_prepared(database) == 3
    assert store_prepared(database) == 0  # nothing left to store

    def unread(*args, **kwargs):
        raise AssertionError("the text was read again instead of the stored facts")

    monkeypatch.setattr(prepared, "text_facts", unread)
    assert facts(Catalogue(database)) == read
    with sqlite3.connect(database.path) as connection:
        assert connection.execute("SELECT DISTINCT rules FROM offer_search").fetchall() == [
            (RULES,)
        ]


def test_migrations_create_every_change_log_trigger(tmp_path) -> None:
    # Django rebuilds a SQLite table for some schema changes, which drops its triggers.
    # A later migration that does so must create them again.
    path = tmp_path / "catalog.sqlite"
    database = open_database(path)
    upsert_offer(database, offer("111aa", "Gyapjúkabát"))
    with sqlite3.connect(path) as connection:
        names = {
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        logged = connection.execute("SELECT COUNT(*) FROM offer_change").fetchone()[0]
        connection.execute(
            "INSERT INTO price_observation (offer_id, price_amount, currency, observed_at,"
            " source_fetched_at) VALUES (1, '1', 'HUF', 'x', 'x')"
        )
        # A new price reading can make a tracked drop, so it is logged too.
        assert connection.execute("SELECT COUNT(*) FROM offer_change").fetchone()[0] == logged + 1
    assert set(TRIGGERS) <= names


def test_without_its_triggers_the_catalogue_reads_every_offer_again(
    tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "catalog.sqlite"
    database = open_database(path)
    upsert_offer(database, offer("111aa", "Gyapjúkabát"))
    assert found(database, "kabát") == [("111aa", "20000")]
    with sqlite3.connect(path) as other:
        other.execute("DROP TRIGGER offer_change_update")
        other.execute("UPDATE retailer_offer SET price_amount = '15000'")
    with caplog.at_level(logging.WARNING, logger="fashion_finder_data.prepared"):
        assert found(database, "kabát") == [("111aa", "15000")]
    assert "triggers missing" in caplog.text


QUERIES = (
    "kabát",
    "női fekete kabát",
    "men's football shoes 42",
    "focicipő",
    "t-shirt",
    "farmer nadrág",
    "kapucnis pulóver",
    "red dress",
    "táskák",
    "sapka",
)


def test_word_index_accepts_exactly_the_words_a_query_word_matches() -> None:
    # The catalogue answers "does this offer have the word?" from a set worked out once;
    # it must be the very set _quality accepts, word by word.
    texts = (
        "Gyapjúkabát Kabátok kabatot Női télikabát fekete feketék Men's football shoes "
        "focicipők Focicipő cipő t-shirt tshirt póló farmernadrág nadrágok Kapucnis "
        "pulóverek redes dress dresses táska táskát sapkák baseballsapka abc s es k"
    )
    vocabulary = frozenset(words_of(texts))
    for query in QUERIES:
        for _, options in query_words(query):
            expected = {word for word in vocabulary if _quality(options, (word,)) > 0}
            assert accepting(options, vocabulary) == expected, (query, options)
