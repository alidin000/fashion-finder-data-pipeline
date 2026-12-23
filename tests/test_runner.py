"""Refresh runs: planning, outcome mapping, reporting and a replayed round trip."""

from __future__ import annotations

import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
from collections import Counter
from pathlib import Path

import pytest

from fashion_finder_data import runner
from fashion_finder_data.collectors import CrawlState
from fashion_finder_data.runner import (
    ApiBackend,
    ApiError,
    LiveSaver,
    RefreshItems,
    _batches,
    fetch_due,
    markdown,
    plan_refresh,
    share_limit,
)
from fashion_finder_data.schema import RawProductRecord, utc_now
from fashion_finder_data.sources import SOURCES

REPLAY = Path(__file__).parent / "fixtures" / "replay"
LISTING = "https://www.reserved.com/hu/hu/noi/ruhazat/kabatok"


def due(offer_id: int, url: str, kind: str = "product", check: str | None = None) -> dict:
    return {
        "id": offer_id,
        "source_key": "reserved",
        "product_url": url,
        "check_url": check or url,
        "check_kind": kind,
        "sku": f"SKU-{offer_id}",
    }


def test_plan_groups_offers_by_check_url_within_the_request_budget() -> None:
    offers = [
        due(1, "https://www.reserved.com/hu/hu/a-111aa-11x", "listing", LISTING),
        due(2, "https://www.reserved.com/hu/hu/b-222bb-22x", "listing", LISTING),
        due(3, "https://www.reserved.com/hu/hu/c-333cc-33x"),
        due(4, "https://www.reserved.com/hu/hu/d-444dd-44x"),
    ]
    plan, chosen = plan_refresh(offers, requests_available=3)
    assert [(entry.url, entry.kind) for entry in plan] == [
        (LISTING, "listing"),
        ("https://www.reserved.com/hu/hu/c-333cc-33x", "product"),
    ]  # the listing costs two requests, so the fourth offer waits for the next run
    assert [offer["id"] for offer in chosen[LISTING]] == [1, 2]


def test_outcomes_become_ingest_items_and_unattempted_offers_stay_due() -> None:
    state = CrawlState()
    gone = "https://www.reserved.com/hu/hu/gone-111aa-11x"
    broken = "https://www.reserved.com/hu/hu/broken-222bb-22x"
    same = "https://www.reserved.com/hu/hu/same-333cc-33x"
    late = "https://www.reserved.com/hu/hu/late-444dd-44x"
    listed = "https://www.reserved.com/hu/hu/listed-555ee-55x"
    absent = "https://www.reserved.com/hu/hu/absent-666ff-66x"
    state.outcome("reserved", gone, "gone", reason="HTTP 404", status=404)
    state.outcome("reserved", broken, "failed", reason="HTTP 500", status=500)
    state.outcome("reserved", same, "not_modified", status=304)
    state.outcome("reserved", LISTING, "ok", kind="listing")
    state.complete_listings["reserved"] = {LISTING}
    state.listing_seen["reserved"] = {LISTING: {listed}}
    groups = {
        "reserved": {
            gone: [due(1, gone)],
            broken: [due(2, broken)],
            same: [due(3, same)],
            late: [due(4, late)],
            LISTING: [due(5, listed, "listing", LISTING), due(6, absent, "listing", LISTING)],
        }
    }
    crawled = RefreshItems(state, groups)
    items, reasons = crawled.rest(), crawled.reasons
    by_offer = {item["offer_id"]: item for item in items}
    assert by_offer[1]["type"] == "failure" and by_offer[1]["gone"] is True
    assert by_offer[2]["type"] == "failure" and by_offer[2]["gone"] is False
    assert by_offer[3]["type"] == "not_modified"
    assert 4 not in by_offer and reasons["not attempted"] == 1
    assert 5 not in by_offer  # seen in the listing; its observation carries the update
    assert by_offer[6]["type"] == "missing"


def record(url: str, sku: str) -> RawProductRecord:
    return RawProductRecord(
        source_key="reserved",
        source_url=url,
        fetched_at=utc_now(),
        product={"url": url, "sku": sku, "name": "Kabát", "price": 9995, "currency": "HUF"},
    )


def page(number: int) -> str:
    return f"https://www.reserved.com/hu/hu/kabat-{number}-11x"


def test_results_are_ready_during_the_crawl_and_given_once() -> None:
    state = CrawlState()
    groups = {"reserved": {page(n): [due(n, page(n))] for n in range(1, 5)}}
    groups["reserved"][LISTING] = [due(9, page(9), "listing", LISTING)]
    crawled = RefreshItems(state, groups)
    assert crawled.ready() == []
    state.records["reserved"] = [record(page(1), "SKU-1")]
    state.outcome("reserved", page(1), "ok", kind="product")
    state.outcome("reserved", page(2), "gone", reason="HTTP 404", status=404)
    # This page showed another product. A later page may still show offer 3.
    state.outcome("reserved", page(3), "ok", kind="product")
    first = crawled.ready()
    assert [(i["type"], i.get("offer_id")) for i in first] == [
        ("observation", None),
        ("failure", 2),
    ]
    assert crawled.ready() == []
    state.outcome("reserved", LISTING, "ok", kind="listing")
    state.complete_listings["reserved"] = {LISTING}
    rest = crawled.rest()
    assert [(i["type"], i["offer_id"]) for i in rest] == [("failure", 3), ("missing", 9)]
    assert crawled.reasons["not attempted"] == 1  # offer 4 stays due


class FakeApi(ApiBackend):
    """Keeps items per store id; a restart starts an empty store, as on a free instance."""

    def __init__(self, problems=()):
        super().__init__("http://127.0.0.1:1", "token")
        self.problems = list(problems)  # one answer per push: None, "restart" or an ApiError
        self.stores: dict[str, list[dict]] = {"store-0": []}
        self.store = "store-0"
        self.touched = 0

    def push(self, items, *, intervals, run_id, cycle_report=None):
        problem = self.problems.pop(0) if self.problems else None
        if isinstance(problem, ApiError):
            raise problem
        if problem == "restart":
            self.store = f"store-{len(self.stores)}"
            self.stores[self.store] = []
        self.stores[self.store].extend(items)
        return [{"status": "updated", "source_key": "reserved"} for _ in items]

    def touch(self):
        self.touched += 1


def crawl_pages(state: CrawlState, numbers: range) -> None:
    for n in numbers:
        state.outcome("reserved", page(n), "failed", reason="HTTP 500", status=500)


def saver_for(api: FakeApi, count: int) -> tuple[CrawlState, LiveSaver]:
    state = CrawlState()
    groups = {"reserved": {page(n): [due(n, page(n))] for n in range(count)}}
    return state, LiveSaver(api, RefreshItems(state, groups), dict, "refresh-x")


def wait_for(condition) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def fast_saves(monkeypatch):
    monkeypatch.setattr(runner, "SAVE_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(runner, "SAVE_AGAIN_SECONDS", 0.0)
    monkeypatch.setattr(runner, "SAVE_AT_LEAST", 10)


def test_a_refresh_saves_while_it_crawls(fast_saves) -> None:
    api = FakeApi([None, ApiError("HTTP 502")])  # the API is away for one of the batches
    state, saver = saver_for(api, 35)
    with saver:
        crawl_pages(state, range(20))
        wait_for(lambda: len(api.stores["store-0"]) == 20)  # saved with the crawl still open
        crawl_pages(state, range(20, 30))
        wait_for(lambda: len(api.stores["store-0"]) == 30)
        crawl_pages(state, range(30, 35))  # too few for a batch: they wait for the end
    items, results = saver.finish()
    assert [item["offer_id"] for item in api.stores["store-0"]] == list(range(35))
    assert len(items) == len(results) == 35
    assert saver.sent_while_crawling == 30 and saver.resends == 0


def test_saves_leave_the_api_half_its_time_while_crawling(fast_saves) -> None:
    busy = []  # when each batch started and ended

    class SlowApi(FakeApi):
        def push(self, items, **kwargs):
            busy.append(time.monotonic())
            time.sleep(0.1)
            results = super().push(items, **kwargs)
            busy.append(time.monotonic())
            return results

    state, saver = saver_for(SlowApi(), 1500)
    crawl_pages(state, range(1500))
    with saver:
        wait_for(lambda: len(busy) == 6)
    rests = [busy[2] - busy[1], busy[4] - busy[3]]
    assert min(rests) >= 0.1


def test_a_restarted_api_gets_the_results_it_lost_again() -> None:
    api = FakeApi([None, "restart"])
    state, saver = saver_for(api, 1200)
    crawl_pages(state, range(1200))
    items, results = saver.finish()
    assert api.store == "store-1" and saver.resends == 1
    assert {item["offer_id"] for item in api.stores["store-1"]} == set(range(1200))
    assert len(items) == len(results) == 1200  # the report counts each result once


def test_an_api_that_keeps_restarting_does_not_hold_the_run_for_ever() -> None:
    api = FakeApi([None, *["restart"] * 50])
    state, saver = saver_for(api, 1200)
    crawl_pages(state, range(1200))
    saver.finish()
    assert saver.resends == runner.MAX_RESENDS


def test_a_quiet_crawl_keeps_the_free_api_awake(fast_saves, monkeypatch) -> None:
    monkeypatch.setattr(runner, "SAVE_WITHIN_SECONDS", 0.02)
    api = FakeApi()
    _, saver = saver_for(api, 1)
    with saver:
        wait_for(lambda: api.touched >= 2)


def test_a_refused_token_ends_the_run_at_once_but_an_outage_is_waited_out(fast_saves) -> None:
    state, saver = saver_for(FakeApi([ApiError("HTTP 401", refused=True)]), 3)
    crawl_pages(state, range(3))
    with pytest.raises(ApiError, match="401"):
        saver.finish()
    api = FakeApi([ApiError("HTTP 502")] * 4)
    state, saver = saver_for(api, 3)
    crawl_pages(state, range(3))
    saver.finish()
    assert len(api.stores["store-0"]) == 3


def test_a_call_is_repeated_when_the_api_restarts_or_times_out(monkeypatch) -> None:
    answers = [
        urllib.error.HTTPError("u", 502, "Bad Gateway", {}, io.BytesIO(b"starting")),
        TimeoutError("timed out"),
        http.client.RemoteDisconnected("closed"),
        io.BytesIO(b'{"ok": true}'),
    ]

    def urlopen(request, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(runner.urllib.request, "urlopen", urlopen)
    assert ApiBackend("http://127.0.0.1:1", "token")._call("GET", "/x") == {"ok": True}


def test_the_limit_goes_to_the_shops_that_need_it() -> None:
    assert share_limit(500, {"a": 40, "b": 0, "c": 4000, "d": 4000}) == {
        "a": 40,
        "b": 0,
        "c": 230,
        "d": 230,
    }
    assert share_limit(60_000, {"a": 40, "c": 4067}) == {"a": 40, "c": 4067}
    assert sum(share_limit(500, {str(n): 900 for n in range(69)}).values()) == 500


def test_a_large_limit_plans_every_due_offer_of_a_big_shop() -> None:
    queue = {"reserved": 3, "aboutyou": 4067}

    class Queue:
        def due(self, source_key, limit):
            rows = [due(n, page(n)) for n in range(min(limit, queue[source_key]))]
            return rows, {"due_now": queue[source_key]}

    sources = [SOURCES[key] for key in queue]
    offers, _ = fetch_due(Queue(), sources, 6000)
    assert {key: len(rows) for key, rows in offers.items()} == queue
    offers, stats = fetch_due(Queue(), sources, 500)
    assert {key: len(rows) for key, rows in offers.items()} == {"reserved": 3, "aboutyou": 497}
    assert stats["aboutyou"]["due_now"] == 4067


def test_markdown_summary_shows_failures_and_stretched_intervals() -> None:
    report = {
        "run_id": "refresh-x",
        "backend": "api",
        "started_at": "2026-10-24T08:17:00+00:00",
        "duration_seconds": 61.0,
        "sources": {
            "reserved": {
                "due_at_start": 10,
                "checked_offers": 8,
                "results": {"updated": 2, "unchanged": 5},
                "failures_by_reason": {"HTTP 404": 1},
                "due_remaining": 2,
                "requests": 9,
                "latency_ms_p50": 300,
                "latency_ms_p95": 900,
                "effective_interval_hours": 28.4,
                "stretched": True,
                "reason": "Crawl-delay 10 s",
                "stopped": None,
                "stale_over_1_5x_interval": 0,
            }
        },
    }
    text = markdown(report, "Fashion Finder refresh")
    assert "| reserved | 10 | 8 | 2/5/0 | 1 | 2 | 9 | 300/900 | 28.4 h (stretched) |" in text
    assert "HTTP 404: 1" in text and "interval stretched: Crawl-delay 10 s" in text


def test_api_mode_refuses_plain_http_and_missing_tokens() -> None:
    with pytest.raises(ValueError, match="https"):
        ApiBackend("http://api.example.org", "t" * 40)
    with pytest.raises(ValueError, match="FASHION_FINDER_API_TOKEN"):
        ApiBackend("https://api.example.org", "")
    assert ApiBackend("http://127.0.0.1:8204", "t" * 40).base == "http://127.0.0.1:8204"


def test_batches_respect_item_and_byte_limits() -> None:
    small = [{"type": "x"}] * 1200
    assert [len(batch) for batch in _batches(small)] == [500, 500, 200]
    big = [{"pad": "x" * 1_000_000}] * 7
    assert [len(batch) for batch in _batches(big)] == [3, 3, 1]


def _cli(*args: str, env: dict) -> dict:
    completed = subprocess.run(
        [sys.executable, "-m", "fashion_finder_data.cli", *args],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )
    assert completed.returncode in (0, 1), completed.stderr[-3000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_replayed_discovery_then_refresh_round_trip(tmp_path) -> None:
    """No network: recorded responses stand in for the shop, the real crawler runs."""
    data = tmp_path / "data"
    summary = tmp_path / "summary.md"
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(summary)}
    env.pop("FASHION_FINDER_API_URL", None)
    common = ["--delay", "0"]
    discovered = _cli(
        "--data-dir", str(data), "collect", "reserved", "--limit", "50",
        "--replay-dir", str(REPLAY / "lpp-v1"), *common, env=env,
    )  # fmt: skip
    assert discovered["records_valid"] == 3 and discovered["offers"]["new"] == 3
    with sqlite3.connect(data / "fashion_finder.sqlite") as connection:
        connection.execute("UPDATE retailer_offer SET next_refresh_at='2026-01-01 00:00:00'")
    report = _cli(
        "--data-dir", str(data), "refresh", "--source", "reserved",
        "--replay-dir", str(REPLAY / "lpp-v2"), *common, env=env,
    )  # fmt: skip
    row = report["sources"]["reserved"]
    assert row["due_at_start"] == 3 and row["checked_offers"] == 3
    assert Counter(row["results"]) == Counter({"unchanged": 1, "updated": 1, "recorded": 1})
    assert row["failures_by_reason"] == {"missing from complete listing": 1}
    assert row["cycle_complete"] is True
    with sqlite3.connect(data / "fashion_finder.sqlite") as connection:
        prices = dict(
            connection.execute("SELECT source_product_id, price_amount FROM retailer_offer")
        )
        errors = dict(
            connection.execute("SELECT source_product_id, last_error FROM retailer_offer")
        )
    assert prices["202BB-80X"] == "19995"
    assert errors["303CC-01X"] == "missing from complete listing"
    # Each run left one shop check for the admin's Shop health page.
    with sqlite3.connect(data / "fashion_finder.sqlite") as connection:
        checks = connection.execute(
            "SELECT command, source_key, outcome, records_discovered, records_saved"
            " FROM shop_check ORDER BY finished_at"
        ).fetchall()
    assert checks == [
        ("discover", "reserved", "ok", 3, 3),
        ("refresh", "reserved", "partial", 2, 2),  # one offer missing from its listing
    ]
    assert "| reserved | 3 | 3 | 1/1/0 | 1 | 0 |" in summary.read_text(encoding="utf-8")


SHOPS_AT_ONCE = """
import asyncio, sys
from fashion_finder_data import replay
from fashion_finder_data.collectors import PlanEntry, ProductSpider, crawl
from fashion_finder_data.sources import DEFAULT_COLLECT_SOURCES

open_now, peak = 0, 0
answer = replay.ReplayDownloadHandler.download_request

async def slow(self, request):
    global open_now, peak
    open_now += 1
    peak = max(peak, open_now)
    await asyncio.sleep(0.4)
    open_now -= 1
    return await answer(self, request)

replay.ReplayDownloadHandler.download_request = slow
home = ProductSpider._home
shops = [s for s in DEFAULT_COLLECT_SOURCES.values() if s.rendering != "browser"][:30]
plans = {s.key: [PlanEntry(f"{home(s)}x-{n}", "product") for n in range(2)] for s in shops}
crawl(shops, 100, mode="refresh", plans=plans, delay=0.1, replay_dir=sys.argv[1])
print(peak)
"""


def test_shops_do_not_wait_for_each_other(tmp_path) -> None:
    """Scrapy opens 16 requests in all by default: 40 shops then crawl at half their pace."""
    (tmp_path / "index.json").write_text("{}")
    done = subprocess.run(
        [sys.executable, "-c", SHOPS_AT_ONCE, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "FASHION_FINDER_POLITENESS": "off"},
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    assert int(done.stdout.split()[-1]) == 30
