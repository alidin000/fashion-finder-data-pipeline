"""Every shop a run selects gets a check, saved or not, and the API stores it safely."""

from __future__ import annotations

import json
from argparse import Namespace
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client

from fashion_finder_data import runner
from fashion_finder_data.api import ingest
from fashion_finder_data.api.views import api_context
from fashion_finder_data.catalogue.models import ShopCheck
from fashion_finder_data.collectors import CrawlState
from fashion_finder_data.politeness import Telemetry
from fashion_finder_data.schema import RawProductRecord
from fashion_finder_data.shop_checks import KEEP_PER_SHOP, PIPELINE_ENV, classify
from fashion_finder_data.sources import CRAWL_SOURCES
from fashion_finder_data.storage import open_database

TOKEN = "t" * 40
URL = "https://www.reserved.com/hu/hu/gyapju-kabat-101aa-99x"


def check(source="reserved", run="900", **changes) -> dict:
    now = datetime.now(UTC)
    return {
        "pipeline": "clothes",
        "command": "discover",
        "run_id": run,
        "source_key": source,
        "started_at": (now - timedelta(minutes=30)).isoformat(),
        "finished_at": (now - timedelta(minutes=1)).isoformat(),
        "outcome": "ok",
        "records_discovered": 12,
        "records_saved": 10,
        "status_counts": {"200": 14},
        "stop_reason": "",
        "error_summary": "",
        **changes,
    }


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv(ingest.TOKEN_ENV, TOKEN)
    ingest._calls.clear()
    database = open_database(tmp_path / "catalog.sqlite")
    with api_context(database):
        yield database, Client(enforce_csrf_checks=True)


def post(client: Client, body, token: str = TOKEN, content_type="application/json"):
    return client.post(
        "/api/v1/ingest/shop-checks",
        data=body if isinstance(body, bytes) else json.dumps(body),
        content_type=content_type,
        HTTP_AUTHORIZATION=f"Bearer {token}",
    )


@pytest.mark.parametrize(
    ("facts", "outcome"),
    [
        ({"saved": 40, "stop_reason": ""}, "ok"),
        ({"saved": 40, "stop_reason": "HTTP 429 answered 3 times"}, "partial"),
        ({"saved": 40, "stop_reason": "", "problems": 5}, "partial"),
        ({"saved": 0, "stop_reason": "HTTP 403 answered 3 times"}, "blocked"),
        ({"saved": 0, "stop_reason": "cloudflare challenge (HTTP 403)"}, "blocked"),
        ({"saved": 0, "stop_reason": "text-and-data-mining reserved (TDMRep)"}, "blocked"),
        ({"saved": 0, "stop_reason": "robots.txt unreachable (HTTP 503)"}, "failed"),
        ({"saved": 0, "stop_reason": "robots.txt could not be fetched (DNSLookupError)"}, "failed"),
        ({"saved": 0, "stop_reason": "", "status_counts": {"503": 4, "500": 1}}, "failed"),
        ({"saved": 0, "stop_reason": "", "status_counts": {"403": 2}}, "blocked"),
        ({"saved": 0, "stop_reason": "", "network_errors": 3}, "failed"),
        ({"saved": 0, "stop_reason": "", "status_counts": {"200": 9}}, "empty"),
        ({"saved": 0, "stop_reason": "", "planned": 0}, "empty"),
    ],
)
def test_outcomes_tell_a_refusal_from_a_broken_or_empty_shop(facts, outcome) -> None:
    assert classify(**{"status_counts": {}, **facts}) == outcome


class ClientBackend(runner.ApiBackend):
    """The real API client, talking to the Django test client instead of the network."""

    def __init__(self, client: Client):
        super().__init__("http://localhost", TOKEN)
        self.client = client
        self.paths: list[str] = []

    def _call(self, method, path, *, params=None, body=None):
        self.paths.append(path)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}
        if method == "GET":
            response = self.client.get(path, params or {}, **headers)
        else:
            response = self.client.post(
                path, json.dumps(body, default=str), content_type="application/json", **headers
            )
        if response.status_code != 200:
            raise runner.ApiError(f"{method} {path}: HTTP {response.status_code}")
        return response.json()


def discovery_args() -> Namespace:
    return Namespace(
        limit=50,
        browser=False,
        browser_wait_ms=0,
        mode="auto",
        max_requests=50,
        delay=0.0,
        contact_url=None,
        all_categories=False,
        max_sitemaps=1,
        time_budget_minutes=None,
        replay_dir=None,
    )


def test_a_shop_that_saved_nothing_still_gets_a_check_row(api, monkeypatch) -> None:
    """Reserved saves an offer; IKEA answers 403 and saves nothing: both are recorded."""
    database, client = api
    sources = [CRAWL_SOURCES["reserved"], CRAWL_SOURCES["ikea"]]

    def fake_crawl(selected, limit, overrides, **kwargs) -> CrawlState:
        telemetry = Telemetry(selected)
        telemetry.by_source["reserved"].statuses.update({200: 3})
        telemetry.by_source["ikea"].statuses.update({200: 1, 403: 3})
        telemetry.stop("ikea", "HTTP 403 answered 3 times")
        record = RawProductRecord(
            source_key="reserved",
            source_url=URL,
            fetched_at=datetime.now(UTC) - timedelta(minutes=2),
            product={"url": URL, "sku": "101AA-99X", "name": "Kabát", "price": 39995,
                     "currency": "HUF", "availability": "in_stock"},
        )  # fmt: skip
        state = CrawlState(telemetry=telemetry)
        state.records["reserved"] = [record]
        state.error("ikea", "no records: HTTP 403 answered 3 times")
        return state

    monkeypatch.setattr(runner, "crawl", fake_crawl)
    monkeypatch.setenv("GITHUB_RUN_ID", "123456789")
    monkeypatch.delenv(PIPELINE_ENV, raising=False)
    backend = ClientBackend(client)
    report = runner.run_discovery_api(discovery_args(), backend, sources, None)
    assert "/api/v1/ingest/shop-checks" in backend.paths
    assert report["shop_checks"] == {
        "shops": 2,
        "outcomes": {"ok": 1, "blocked": 1},
        "stored": {"saved": 2},
    }
    rows = {row.source_key: row for row in ShopCheck.objects.using(database.alias).all()}
    assert set(rows) == {"reserved", "ikea"}
    ikea = rows["ikea"]
    assert (ikea.outcome, ikea.records_saved, ikea.records_discovered) == ("blocked", 0, 0)
    assert ikea.stop_reason == "HTTP 403 answered 3 times"
    assert ikea.status_counts == {"200": 1, "403": 3}
    assert "no records" in ikea.error_summary
    assert (ikea.run_id, ikea.command, ikea.pipeline) == ("123456789", "discover", "deals")
    reserved = rows["reserved"]
    assert (reserved.outcome, reserved.records_saved, reserved.pipeline) == ("ok", 1, "clothes")
    assert "Shop checks: 2 shops (blocked 1, ok 1); stored." in runner.markdown(report, "t")


def test_shop_checks_need_the_ingest_token(api, monkeypatch) -> None:
    database, client = api
    assert post(client, {"checks": [check()]}, token="x" * 40).status_code == 401
    assert client.get("/api/v1/ingest/shop-checks").status_code == 405  # POST only
    monkeypatch.delenv(ingest.TOKEN_ENV)
    assert post(client, {"checks": [check()]}).status_code == 503
    assert ShopCheck.objects.using(database.alias).count() == 0


def test_bad_checks_are_refused_one_by_one_and_whole_bodies_are_bounded(api) -> None:
    database, client = api
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    body = {
        "checks": [
            check(),
            check(source="nosuchshop"),
            check(source="demo"),
            check(outcome="great"),
            check(finished_at=future),
            check(status_counts={"OK": 1}),
            check(records_saved="10"),
            check(run_id="a b"),
            {**check(), "token": "leak"},
        ]
    }
    response = post(client, body)
    assert response.status_code == 200
    answer = response.json()
    assert answer["counts"] == {"saved": 1, "rejected": 8}
    assert [entry["index"] for entry in answer["rejected"]] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert ShopCheck.objects.using(database.alias).count() == 1
    assert post(client, {"checks": []}).status_code == 400
    assert post(client, {"rows": [check()]}).status_code == 400
    assert post(client, b"not json").status_code == 400
    assert post(client, {"checks": [check()] * 501}).status_code == 413
    padded = b'{"checks": [' + b" " * (600 * 1024) + b"]}"
    assert post(client, padded).status_code == 413  # over the 512 KB body limit
    assert post(client, {"checks": [check()]}, content_type="text/plain").status_code == 415


def test_a_repeated_check_replaces_and_only_the_newest_thirty_stay(api) -> None:
    database, client = api
    assert post(client, {"checks": [check(records_saved=1)]}).status_code == 200
    assert post(client, {"checks": [check(records_saved=7)]}).status_code == 200
    stored = ShopCheck.objects.using(database.alias).get()
    assert stored.records_saved == 7  # the client retried: one row, the latest answer
    now = datetime.now(UTC)
    older = [
        check(
            run=f"run-{number}",
            started_at=(now - timedelta(hours=number + 1)).isoformat(),
            finished_at=(now - timedelta(hours=number)).isoformat(),
        )
        for number in range(1, KEEP_PER_SHOP + 5)
    ]
    assert post(client, {"checks": older + [check(source="sinsay")]}).status_code == 200
    rows = ShopCheck.objects.using(database.alias)
    assert rows.filter(source_key="reserved").count() == KEEP_PER_SHOP
    assert rows.filter(source_key="sinsay").count() == 1
    kept = set(rows.filter(source_key="reserved").values_list("run_id", flat=True))
    assert "900" in kept and f"run-{KEEP_PER_SHOP + 4}" not in kept  # the oldest went first
    assert Counter(rows.values_list("pipeline", flat=True)) == {"clothes": KEEP_PER_SHOP + 1}
