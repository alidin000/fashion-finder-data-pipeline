"""The in-memory catalogue (``prepared``) follows every change, whoever writes it."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fashion_finder_data import prepared, search_facts
from fashion_finder_data.prepared import TRIGGERS, Catalogue, CatalogueLoading
from fashion_finder_data.public_catalogue import search_public_catalogue
from fashion_finder_data.schema import RetailerOffer
from fashion_finder_data.search_facts import RULES, store_prepared
from fashion_finder_data.source_policy import SourcePolicy
from fashion_finder_data.storage import open_database, upsert_offer
from fashion_finder_data.text_match import (
    _quality,
    accepting,
    field_relevance,
    query_terms,
    query_words,
    words_of,
)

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

    monkeypatch.setattr(search_facts, "text_facts", unread)
    assert facts(Catalogue(database)) == read
    with sqlite3.connect(database.path) as connection:
        assert connection.execute("SELECT DISTINCT rules FROM offer_search").fetchall() == [
            (RULES,)
        ]


def test_storing_text_facts_stops_when_its_time_is_up_and_goes_on_later(
    tmp_path, monkeypatch
) -> None:
    # The snapshot request gives the backlog a time limit: on the free plan's 0.1 CPU the
    # whole catalogue would take longer than the runner waits for the file.
    monkeypatch.setattr(search_facts, "STORE_CHUNK", 1)
    database = open_database(tmp_path / "catalog.sqlite")
    for item, title in (("111aa", "Gyapjúkabát"), ("222bb", "Pulóver"), ("333cc", "Cipő")):
        upsert_offer(database, offer(item, title))
    assert store_prepared(database, seconds=0) == 1
    assert found(database, "cipő") == [("333cc", "20000")]  # read from its text meanwhile
    assert store_prepared(database, seconds=60) == 2
    assert store_prepared(database, seconds=60) == 0


def test_only_a_few_requests_wait_for_a_full_read(tmp_path, monkeypatch) -> None:
    # On Render every waiting request held a server thread, /health got none for 115
    # seconds, and Render restarts an instance after 60 (measured 2026-12-23).
    database = open_database(tmp_path / "catalog.sqlite")
    upsert_offer(database, offer("111aa", "Gyapjúkabát"))
    catalogue = Catalogue(database)
    reading, finish = threading.Event(), threading.Event()
    read_all = Catalogue._read_all

    def slow_read(self) -> None:
        reading.set()
        assert finish.wait(30)
        read_all(self)

    monkeypatch.setattr(Catalogue, "_read_all", slow_read)
    with ThreadPoolExecutor(prepared.MAX_WAITING + 1) as threads:
        answers = [threads.submit(catalogue.offers)]
        assert reading.wait(30)
        answers += [threads.submit(catalogue.offers) for _ in range(prepared.MAX_WAITING)]
        until = time.monotonic() + 30
        while catalogue._waiting < prepared.MAX_WAITING and time.monotonic() < until:
            time.sleep(0.01)
        with pytest.raises(CatalogueLoading):
            catalogue.offers()
        finish.set()
        assert [[entry.title for entry in answer.result(30)] for answer in answers] == [
            ["Gyapjúkabát"]
        ] * (prepared.MAX_WAITING + 1)
    assert len(catalogue.offers()) == 1  # nothing is turned away once it is read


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


def test_a_full_read_in_chunks_reads_every_offer_once(tmp_path, monkeypatch) -> None:
    # A full read takes a few offers per query so it never holds every row at once; a
    # chunk boundary must neither skip nor repeat an offer.
    monkeypatch.setattr(prepared, "READ_CHUNK", 2)
    database = open_database(tmp_path / "catalog.sqlite")
    for number in range(5):
        upsert_offer(database, offer(f"{number}aa", f"Kabát {number}", price=str(1000 + number)))
    ids = [entry.id for entry in Catalogue(database).offers()]
    assert len(ids) == 5
    assert ids == sorted(set(ids))
    assert found(database, "kabát") == [(f"{number}aa", str(1000 + number)) for number in range(5)]


def test_size_pages_of_one_product_share_one_copy_of_their_words(tmp_path) -> None:
    # The memory budget (512 MB on Render) relies on offers sharing what they have in
    # common, stored facts or not.
    database = open_database(tmp_path / "catalog.sqlite")
    for code in ("111aa", "111ab"):
        upsert_offer(database, offer(code, "Gyapjúkabát fekete", description="Meleg kabát."))
    upsert_offer(database, offer("222bb", "Fekete pulóver"))
    for _ in range(2):
        by_code = {entry.id: entry for entry in Catalogue(database).offers()}
        first, second, other = (by_code[key] for key in sorted(by_code))
        assert first.facts is second.facts
        assert other.facts.words[other.facts.words.index("fekete")] is next(
            word for word in first.facts.words if word == "fekete"
        )
        store_prepared(database)


def test_a_word_repeated_in_a_field_never_changes_how_an_offer_matches() -> None:
    # The stored facts keep each field's words once (search_facts.text_facts).
    fields = {
        "title": words_of("Kabát kabát télikabát Kabátok"),
        "brand": words_of("Reserved"),
        "description": words_of("meleg meleg kabát, fekete fekete gyapjú kabát"),
        "category": words_of("coats coats"),
        "source_category": words_of("Kabátok kabátok"),
        "colour_names": words_of("fekete fekete"),
    }
    once = {name: tuple(dict.fromkeys(words)) for name, words in fields.items()}
    for query in QUERIES:
        terms = query_terms(query)
        assert field_relevance(terms, once) == field_relevance(terms, fields), query
        for options in terms:
            for name, words in fields.items():
                assert _quality(options, once[name]) == _quality(options, words)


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
