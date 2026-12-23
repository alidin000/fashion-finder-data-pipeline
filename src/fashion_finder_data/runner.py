"""Refresh and discovery runs, against the local catalogue or the ingest API.

The same command runs on a laptop, a Render cron job, a self-hosted runner or
GitHub Actions:

- **database mode** (default): due offers come from the local catalogue and
  results are applied to it directly;
- **API mode** (``--api-url`` or ``FASHION_FINDER_API_URL``, token in
  ``FASHION_FINDER_API_TOKEN``): due offers come from ``GET /api/v1/ingest/due``
  and results go to ``POST /api/v1/ingest/offers`` in batches of at most 500. The
  runner keeps nothing: its crawl state lives in a temporary directory that is
  deleted at exit. A refresh sends its results while it is still crawling
  (``LiveSaver``), so a run that is cut off keeps what it had checked.

Both modes apply results through ``scheduler.apply_batch`` (directly or behind the
API), so the refresh rules are identical everywhere. Both also record one shop check per
selected shop at the end of a run (``shop_checks``), shops that saved nothing included.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self
from uuid import uuid4

from django.db import DatabaseError

from .collectors import MAX_LIMIT, MAX_REQUESTS, CrawlState, PlanEntry, crawl
from .crawl_state import CrawlStore, product_key
from .discovery import without_page
from .schema import RawProductRecord, normalize, utc_now
from .shop_checks import MAX_CHECKS, build_checks, results_by_source, run_identity
from .sources import Source, user_agent

API_URL_ENV = "FASHION_FINDER_API_URL"
API_TOKEN_ENV = "FASHION_FINDER_API_TOKEN"
BATCH_ITEMS = 500
BATCH_BYTES = 3 * 1024 * 1024
POLICY_REQUESTS = 2  # robots.txt and tdmrep.json per host and run
DUE_PAGE = 5000  # the most due offers the API lists for one shop
SAVE_EVERY_SECONDS = 20.0
SAVE_AT_LEAST = 200  # a smaller batch waits for more pages, but at most this long:
SAVE_WITHIN_SECONDS = 180.0  # well under the 15 idle minutes that put a free API to sleep
SAVE_ATTEMPTS = 10  # at the end of a run, 30 s apart: a restarting API needs minutes
SAVE_AGAIN_SECONDS = 30.0
MAX_RESENDS = 3  # an API that keeps losing its database is not sent everything for ever

log = logging.getLogger(__name__)


class ApiError(RuntimeError):
    """The API did not take a request. ``refused``: it said no, so asking again cannot help."""

    def __init__(self, message: str, *, refused: bool = False):
        super().__init__(message)
        self.refused = refused


# --------------------------------------------------------------------------- backends


class DatabaseBackend:
    """Read due offers from and apply results to the local Django catalogue."""

    name = "database"

    def __init__(self, engine: Any):
        self.engine = engine

    def due(self, source_key: str, limit: int) -> tuple[list[dict], dict]:
        from .scheduler import due_offers, queue_stats

        return due_offers(self.engine, source_key, limit=limit), queue_stats(
            self.engine, source_key
        )

    def known(self, source_key: str) -> set[str]:
        from .scheduler import known_urls

        urls: set[str] = set()
        cursor: int | None = 0
        while cursor is not None:
            page, cursor = known_urls(self.engine, source_key, after_id=cursor, limit=5000)
            urls.update(page)
        return urls

    def push(
        self,
        items: list[dict],
        *,
        intervals: dict[str, float],
        run_id: str,
        cycle_report: dict | None = None,
    ) -> list[dict]:
        from .scheduler import apply_batch, save_cycle_rows

        results: list[dict] = []
        for start in range(0, len(items), BATCH_ITEMS):
            chunk = items[start : start + BATCH_ITEMS]
            for result in apply_batch(self.engine, chunk, intervals=intervals):
                result["index"] += start
                results.append(result)
        if cycle_report:
            save_cycle_rows(self.engine, cycle_report)
        return results

    def save_shop_checks(self, checks: list[dict]) -> dict[str, int]:
        from .shop_checks import save_checks

        return dict(Counter(result["status"] for result in save_checks(self.engine, checks)))


class ApiBackend:
    """Talk to the Django ingest API with a bearer token; keep nothing locally."""

    name = "api"

    def __init__(self, base_url: str, token: str, *, contact: str | None = None):
        parts = urllib.parse.urlsplit(base_url)
        local = parts.hostname in {"127.0.0.1", "localhost"}
        if parts.scheme != "https" and not (parts.scheme == "http" and local):
            raise ValueError("the API URL must use https (http only for localhost)")
        if not token:
            raise ValueError(f"set {API_TOKEN_ENV} for API mode")
        self.base = base_url.rstrip("/")
        self.token = token
        self.agent = f"{user_agent(contact)} refresh-runner"
        # Names the API's copy of the catalogue (``api.ingest.store_id``). A restarted free
        # instance has another copy, restored from the last snapshot.
        self.store: str | None = None

    def _call(self, method: str, path: str, *, params: dict | None = None, body: Any = None) -> Any:
        url = f"{self.base}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body, default=str).encode() if body is not None else None
        for attempt in range(4):
            request = urllib.request.Request(url, data=data, method=method)
            request.add_header("Authorization", f"Bearer {self.token}")
            request.add_header("User-Agent", self.agent)
            if data is not None:
                request.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 502, 503, 504) and attempt < 3:  # 502: it is starting
                    wait = exc.headers.get("Retry-After", "")
                    time.sleep(min(60, int(wait)) if wait.isdigit() else 5 * (attempt + 1))
                    continue
                detail = exc.read()[:300].decode("utf-8", "replace")
                raise ApiError(
                    f"{method} {path}: HTTP {exc.code} {detail}",
                    refused=exc.code in (400, 401, 403, 413, 415, 422),
                ) from None
            except (OSError, http.client.HTTPException) as exc:
                # No connection, a reset or a timeout: ingest is idempotent, so ask again.
                if attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
                reason = getattr(exc, "reason", None) or str(exc) or type(exc).__name__
                raise ApiError(f"{method} {path}: {reason}") from None
        raise ApiError(f"{method} {path}: gave up after retries")

    def due(self, source_key: str, limit: int) -> tuple[list[dict], dict]:
        answer = self._call(
            "GET", "/api/v1/ingest/due", params={"source": source_key, "limit": limit}
        )
        return answer["offers"], answer["stats"]

    def known(self, source_key: str) -> set[str]:
        urls: set[str] = set()
        after: int | None = 0
        while after is not None:
            answer = self._call(
                "GET",
                "/api/v1/ingest/known",
                params={"source": source_key, "after": after, "limit": 10000},
            )
            urls.update(answer["urls"])
            after = answer["next_after"]
        return urls

    def push(
        self,
        items: list[dict],
        *,
        intervals: dict[str, float],
        run_id: str,
        cycle_report: dict | None = None,
    ) -> list[dict]:
        results: list[dict] = []
        batches = list(_batches(items)) or [[]]
        offset = 0
        for number, batch in enumerate(batches):
            body = {"run_id": run_id, "intervals": intervals, "items": batch}
            if cycle_report and number == len(batches) - 1:
                body["cycle_report"] = cycle_report
            answer = self._call("POST", "/api/v1/ingest/offers", body=body)
            self.store = answer.get("store") or self.store
            for result in answer["results"]:
                result["index"] += offset
                results.append(result)
            offset += len(batch)
        return results

    def photos(self, source_key: str, *, after: int, limit: int, per_offer: int) -> dict:
        """A page of offers whose photos may be indexed, with those already indexed."""
        return self._call(
            "GET",
            "/api/v1/ingest/photos",
            params={"source": source_key, "after": after, "limit": limit, "per_offer": per_offer},
        )

    def push_photo_vectors(
        self, feature_version: str, entries: list[dict], *, run_id: str
    ) -> list[dict]:
        """Upload at most 500 photo embeddings; per-entry ``indexed`` or ``rejected``."""
        answer = self._call(
            "POST",
            "/api/v1/ingest/image-index",
            body={"run_id": run_id, "feature_version": feature_version, "entries": entries},
        )
        return answer["results"]

    def save_shop_checks(self, checks: list[dict]) -> dict[str, int]:
        """One check per selected shop for the admin's Shop health page."""
        counts: Counter = Counter()
        for start in range(0, len(checks), MAX_CHECKS):
            answer = self._call(
                "POST",
                "/api/v1/ingest/shop-checks",
                body={"checks": checks[start : start + MAX_CHECKS]},
            )
            counts.update(answer.get("counts") or {})
        return dict(counts)

    def touch(self) -> None:
        """Any request keeps a free Render instance awake (it sleeps after 15 idle minutes)."""
        self._call("GET", "/api/v1/health")


def _batches(items: list[dict]):
    batch: list[dict] = []
    size = 0
    for item in items:
        length = len(json.dumps(item, default=str))
        if batch and (len(batch) >= BATCH_ITEMS or size + length > BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += length
    if batch:
        yield batch


def send_shop_checks(backend: DatabaseBackend | ApiBackend, checks: list[dict]) -> dict[str, Any]:
    """Store the run's shop checks; a failure here never fails the run that saved offers."""
    summary: dict[str, Any] = {
        "shops": len(checks),
        "outcomes": dict(Counter(check["outcome"] for check in checks)),
    }
    if not checks:
        return summary
    try:
        summary["stored"] = backend.save_shop_checks(checks)
    except (ApiError, DatabaseError) as exc:
        summary["error"] = str(exc)[:300]
    return summary


def backend_from(args: Any, engine_factory: Any) -> DatabaseBackend | ApiBackend:
    url = getattr(args, "api_url", None) or os.environ.get(API_URL_ENV)
    if url:
        return ApiBackend(url, os.environ.get(API_TOKEN_ENV, ""), contact=args.contact_url)
    return DatabaseBackend(engine_factory())


# --------------------------------------------------------------------------- items


def observation(record: RawProductRecord) -> dict[str, Any]:
    """An ingest item for an extracted record, without the bulky source payload."""
    data = record.model_dump(mode="json")
    data["product"].pop("_source_payload", None)
    return {"type": "observation", "record": data}


class RefreshItems:
    """Turns crawl outcomes into ingest items for the planned offers, each item once.

    ``ready`` may run while the crawl does: it gives what no later page can change, the
    records read so far and the checks that failed. ``rest`` runs after the crawl and gives
    everything else, such as offers missing from a listing. Offers whose check was not
    attempted (time budget, request budget, a stopped source) give no item and stay due.
    """

    def __init__(self, state: CrawlState, due_by_url: dict[str, dict[str, list[dict]]]):
        self.state = state
        self.due_by_url = due_by_url
        self.reasons: Counter = Counter()
        self._records: Counter = Counter()  # source -> records given
        self._pages = 0  # finished pages looked at
        self._given: set[tuple[str, str]] = set()  # product pages whose checks were given

    def ready(self) -> list[dict]:
        items = self._new_records()
        finished = self.state.finished
        while self._pages < len(finished):
            source_key, url = finished[self._pages]
            self._pages += 1
            offers = self.due_by_url.get(source_key, {}).get(url)
            if offers and offers[0]["check_kind"] == "product":
                items.extend(self._page_checks(source_key, url, offers))
        return items

    def _new_records(self) -> list[dict]:
        items = []
        for source_key, records in list(self.state.records.items()):
            new = records[self._records[source_key] :]
            self._records[source_key] += len(new)
            items.extend(observation(record) for record in new)
        return items

    def _page_checks(self, source_key: str, url: str, offers: list[dict]) -> list[dict]:
        """Items for a product page that was unchanged, gone or failed."""
        outcome = self.state.outcomes.get(source_key, {}).get(url) or {}
        status = outcome.get("outcome")
        if status not in {"not_modified", "gone", "failed"} or (source_key, url) in self._given:
            return []
        self._given.add((source_key, url))
        items = []
        for offer in offers:
            base = _check(offer, source_key)
            if status == "not_modified":
                items.append({"type": "not_modified", **base})
                continue
            reason = outcome.get("reason") or status
            items.append(
                {
                    "type": "failure",
                    **base,
                    "reason": reason[:200],
                    "gone": status == "gone",
                    "http_status": outcome.get("status"),
                }
            )
            self.reasons[reason[:80]] += 1
        return items

    def rest(self) -> list[dict]:
        items = self._new_records()
        for source_key, groups in self.due_by_url.items():
            outcomes = self.state.outcomes.get(source_key, {})
            complete = self.state.complete_listings.get(source_key, set())
            seen_urls: set[str] = set()
            seen_skus: set[str] = set()
            for urls in self.state.listing_seen.get(source_key, {}).values():
                seen_urls |= urls
            for record in self.state.records.get(source_key, []):
                seen_urls.add(product_key(str(record.product.get("url"))))
                if record.product.get("sku"):
                    seen_skus.add(str(record.product["sku"]))
            for url, offers in groups.items():
                outcome = outcomes.get(url)
                if outcome is None or outcome["outcome"] == "skipped":
                    self.reasons["not attempted"] += len(offers)
                elif offers[0]["check_kind"] == "listing":
                    unseen = [o for o in offers if not _seen(o, seen_urls, seen_skus)]
                    items.extend(
                        self._listing_checks(source_key, url, offers, unseen, outcome, complete)
                    )
                elif outcome["outcome"] in {"not_modified", "gone", "failed"}:
                    items.extend(self._page_checks(source_key, url, offers))
                else:
                    reason = "page did not show this offer"
                    for offer in offers:
                        if not _seen(offer, seen_urls, seen_skus):
                            base = _check(offer, source_key)
                            items.append({"type": "failure", **base, "reason": reason})
                            self.reasons[reason] += 1
        return items

    def _listing_checks(
        self,
        source_key: str,
        url: str,
        offers: list[dict],
        unseen: list[dict],
        outcome: dict[str, Any],
        complete: set[str],
    ) -> list[dict]:
        """Items for the offers a listing page answers for."""
        if outcome["outcome"] == "failed":
            reason = outcome.get("reason") or "listing failed"
            self.reasons[reason] += len(offers)
            return [
                {"type": "failure", **_check(offer, source_key), "reason": reason}
                for offer in offers
            ]
        if outcome["outcome"] == "gone":
            missing, reason = offers, "listing gone"
        elif without_page(url) in complete:
            missing, reason = unseen, "missing from complete listing"
        else:
            missing, reason = [], "listing not read completely"
        if missing or unseen:
            self.reasons[reason] += len(missing or unseen)
        return [
            {"type": "missing", **_check(offer, source_key), "listing_url": url}
            for offer in missing
        ]


def _check(offer: dict, source_key: str) -> dict[str, Any]:
    return {
        "offer_id": offer["id"],
        "source_key": source_key,
        "checked_at": utc_now().isoformat(),
    }


def _seen(offer: dict, urls: set[str], skus: set[str]) -> bool:
    return product_key(offer["product_url"]) in urls or (
        bool(offer.get("sku")) and str(offer["sku"]) in skus
    )


# --------------------------------------------------------------------------- planning


def plan_refresh(
    offers: list[dict], *, requests_available: int
) -> tuple[list[PlanEntry], dict[str, list[dict]]]:
    """Group due offers by the URL that refreshes them, most overdue first, within budget."""
    groups: dict[str, list[dict]] = {}
    for offer in offers:
        groups.setdefault(offer["check_url"], []).append(offer)
    plan: list[PlanEntry] = []
    chosen: dict[str, list[dict]] = {}
    spent = 0
    for index, (url, members) in enumerate(groups.items()):
        cost = 2 if members[0]["check_kind"] == "listing" else 1  # LPP: page 1, then one jump
        if spent + cost > requests_available:
            break
        spent += cost
        plan.append(PlanEntry(url, members[0]["check_kind"], priority=-index, reason="due"))
        chosen[url] = members
    return plan, chosen


def share_limit(limit: int, due: dict[str, int]) -> dict[str, int]:
    """Split ``limit`` offers evenly; what a shop does not need goes to the others."""
    shares = dict.fromkeys(due, 0)
    left = limit
    waiting = sorted((key for key in due if due[key] > 0), key=lambda key: due[key])
    for position, key in enumerate(waiting):
        shares[key] = min(due[key], math.ceil(left / (len(waiting) - position)))
        left -= shares[key]
    return shares


def fetch_due(
    backend: DatabaseBackend | ApiBackend, sources: list[Source], limit: int
) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    """The due offers to check this run, most overdue first, and each shop's queue."""
    page = min(DUE_PAGE, _split(limit, len(sources)))
    offers: dict[str, list[dict]] = {}
    stats: dict[str, dict] = {}
    for source in sources:
        offers[source.key], stats[source.key] = backend.due(source.key, page)
    due = {
        key: len(rows) if len(rows) < page else max(page, stats[key]["due_now"])
        for key, rows in offers.items()
    }
    for key, share in share_limit(limit, due).items():
        if share > len(offers[key]) and page < DUE_PAGE:
            offers[key], _ = backend.due(key, min(share, DUE_PAGE))
        offers[key] = offers[key][:share]
    return offers, stats


def _split(total: int, parts: int) -> int:
    return max(1, math.ceil(total / max(1, parts)))


# --------------------------------------------------------------------------- refresh


class LiveSaver:
    """Sends a refresh's results to the API while the crawl is still running.

    A night's refresh reads pages for an hour and a half. Sent only at the end, one API
    failure or a job that is cut off would lose all of it. So a background thread sends
    what is ready every few seconds; the crawl never waits for it. A free API that
    restarts loses what it stored since the last snapshot: it then answers with another
    store id, and gets this run's results again. The local database has no such risks and
    gets everything at the end (``finish``).
    """

    def __init__(
        self,
        backend: DatabaseBackend | ApiBackend,
        source_items: RefreshItems,
        intervals: Callable[[], dict[str, float]],
        run_id: str,
    ):
        self.backend = backend
        self.source_items = source_items
        self.intervals = intervals
        self.run_id = run_id
        self.waiting: list[dict] = []
        self.sent: list[tuple[list[dict], list[dict]]] = []  # batches and their results
        self.resends = 0
        self.sent_while_crawling = 0
        self._store: str | None = None
        self._last_call = time.monotonic()
        self._crawled = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Self:
        if isinstance(self.backend, ApiBackend):
            self._thread = threading.Thread(target=self._run, name="save-results", daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        self.sent_while_crawling = sum(len(batch) for batch, _ in self.sent)

    def _run(self) -> None:
        while not self._stop.wait(SAVE_EVERY_SECONDS):
            self.waiting.extend(self.source_items.ready())
            try:
                quiet = time.monotonic() - self._last_call
                if len(self.waiting) >= SAVE_AT_LEAST or (
                    self.waiting and quiet >= SAVE_WITHIN_SECONDS
                ):
                    self._send()
                elif quiet >= SAVE_WITHIN_SECONDS:
                    self.backend.touch()
                    self._last_call = time.monotonic()
            except ApiError as exc:
                log.warning("results not saved yet (%s); %d wait", exc, len(self.waiting))
                if exc.refused:
                    return  # ``finish`` meets the same answer and ends the run with it

    def _send(self) -> None:
        """Send everything that waits; what the API did not take keeps waiting.

        During the crawl it rests after each batch for as long as the batch took, so a
        small API spends at least half its time on visitors.
        """
        while self.waiting:
            batch = next(_batches(self.waiting))
            started = time.monotonic()
            results = self.backend.push(batch, intervals=self.intervals(), run_id=self.run_id)
            del self.waiting[: len(batch)]
            self._last_call = time.monotonic()
            store = getattr(self.backend, "store", None)
            if self._store is not None and store != self._store and self.resends < MAX_RESENDS:
                self.resends += 1
                lost = [item for items, _ in self.sent for item in items]
                log.warning("the API restarted without %d saved results; resending", len(lost))
                self.waiting[:0] = lost
                self.sent = []
            self._store = store
            self.sent.append((batch, results))
            if not self._crawled and self._stop.wait(self._last_call - started):
                return

    def finish(self) -> tuple[list[dict], list[dict]]:
        """After the crawl: send the rest, then give every item and the API's results."""
        self._crawled = True
        self.waiting.extend(self.source_items.rest())
        for attempt in range(1, SAVE_ATTEMPTS + 1):
            try:
                self._send()
                break
            except ApiError as exc:
                if exc.refused or attempt == SAVE_ATTEMPTS:
                    raise
                log.warning("results not saved yet (%s); %d wait", exc, len(self.waiting))
                time.sleep(SAVE_AGAIN_SECONDS)
        return (
            [item for items, _ in self.sent for item in items],
            [result for _, results in self.sent for result in results],
        )


def _capacities(
    args: Any, sources: list[Source], stats: dict[str, dict], state: CrawlState
) -> dict[str, dict]:
    """How often each shop's offers can be checked at the pace its site allows."""
    from .scheduler import plan_capacity

    capacities = {}
    for source in sources:
        telemetry = state.telemetry.get(source.key) if state.telemetry else None
        crawl_delay = max(list(telemetry.crawl_delays.values()) if telemetry else [], default=0.0)
        capacities[source.key] = plan_capacity(
            source.key,
            offers=stats[source.key]["active_offers"],
            units=stats[source.key]["refresh_units"],
            spacing_seconds=max(args.delay, crawl_delay),
            requests_per_unit=2 if source.refresh_strategy == "listing" else 1,
        ).as_dict()
    return capacities


def run_refresh(args: Any, backend: DatabaseBackend | ApiBackend, sources: list[Source]) -> dict:
    """Refresh due offers of each source within the request and time budgets."""
    started = utc_now()
    run_id = f"refresh-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:6]}"
    budget_minutes = args.time_budget_minutes
    due, stats = fetch_due(backend, sources, args.limit)
    max_requests = args.max_requests or refresh_request_budget(
        max((len(offers) for offers in due.values()), default=0)
    )
    by_time = int(budget_minutes * 60 / max(args.delay, 1.0)) - POLICY_REQUESTS
    available = max(0, min(max_requests - POLICY_REQUESTS, by_time))
    plans: dict[str, list[PlanEntry]] = {}
    chosen: dict[str, dict[str, list[dict]]] = {}
    for source in sources:
        plans[source.key], chosen[source.key] = plan_refresh(
            due[source.key], requests_available=available
        )
    active = [source for source in sources if plans[source.key]]
    state = CrawlState()
    source_items = RefreshItems(state, chosen)

    def intervals() -> dict[str, float]:
        capacities = _capacities(args, sources, stats, state)
        return {key: capacity["effective_interval_hours"] for key, capacity in capacities.items()}

    saver = LiveSaver(backend, source_items, intervals, run_id)
    if active:
        with tempfile.TemporaryDirectory(prefix="fashion-finder-refresh-") as scratch:
            store = (
                CrawlStore(Path(scratch) / "crawl-state.sqlite")
                if isinstance(backend, ApiBackend)
                else CrawlStore(args.data_dir / "crawl-state.sqlite")
            )
            try:
                with saver:
                    crawl(
                        active,
                        MAX_LIMIT,
                        mode="refresh",
                        plans={source.key: plans[source.key] for source in active},
                        max_requests=max_requests,
                        delay=args.delay,
                        contact=args.contact_url,
                        store=store,
                        time_budget_minutes=budget_minutes,
                        replay_dir=args.replay_dir,
                        state=state,
                    )
            finally:
                store.close()
    items, results = saver.finish()
    report = cycle_report(
        run_id=run_id,
        started=started,
        sources=sources,
        stats=stats,
        chosen=chosen,
        state=state,
        reasons=source_items.reasons,
        capacities=_capacities(args, sources, stats, state),
        results=results,
        items=items,
        backend=backend.name,
    )
    report["saving"] = {
        "sent_while_crawling": saver.sent_while_crawling,
        "sent": len(items),
        "api_restarts": saver.resends,
    }
    backend.push([], intervals=intervals(), run_id=run_id, cycle_report=report)
    saved, problems = results_by_source(results)
    for item in items:
        if item["type"] in {"failure", "missing"}:
            reason = str(item.get("reason") or "missing from complete listing")[:80]
            problems.setdefault(item["source_key"], Counter())[reason] += 1
    report["shop_checks"] = send_shop_checks(
        backend,
        build_checks(
            command="refresh",
            sources=sources,
            state=state,
            started=started,
            finished=utc_now(),
            run_id=run_identity(),
            saved=saved,
            discovered={key: len(records) for key, records in state.records.items()},
            problems=problems,
            planned={
                key: sum(len(group) for group in groups.values()) for key, groups in chosen.items()
            },
        ),
    )
    return report


def cycle_report(
    *,
    run_id: str,
    started: Any,
    sources: list[Source],
    stats: dict[str, dict],
    chosen: dict[str, dict[str, list[dict]]],
    state: CrawlState,
    reasons: Counter,
    capacities: dict[str, dict],
    results: list[dict],
    items: list[dict],
    backend: str,
) -> dict[str, Any]:
    by_source: dict[str, Counter] = {}
    details: dict[str, Counter] = {}
    for result in results:
        key = result.get("source_key") or "unknown"
        by_source.setdefault(key, Counter())[result["status"]] += 1
        if result.get("detail"):
            details.setdefault(key, Counter())[result["detail"]] += 1
    failures: dict[str, Counter] = {}
    for item in items:
        if item["type"] in {"failure", "missing"}:
            reason = item.get("reason") or "missing from complete listing"
            failures.setdefault(item["source_key"], Counter())[reason[:80]] += 1
    report_sources = {}
    for source in sources:
        key = source.key
        if not stats[key]["active_offers"] and not stats[key]["due_now"] and len(sources) > 1:
            continue  # nothing stored for this retailer yet
        telemetry = state.telemetry.get(key) if state.telemetry else None
        crawl_info = telemetry.as_dict() if telemetry else {}
        planned = sum(len(group) for group in chosen.get(key, {}).values())
        counts = by_source.get(key, Counter())
        attempted = planned - sum(
            1
            for url, group in chosen.get(key, {}).items()
            for _ in group
            if state.outcomes.get(key, {}).get(url, {}).get("outcome") in (None, "skipped")
        )
        due = stats[key]["due_now"]
        remaining = max(0, due - attempted)
        report_sources[key] = {
            "due_at_start": due,
            "active_offers": stats[key]["active_offers"],
            "stale_over_1_5x_interval": stats[key]["stale_over_1_5x_interval"],
            "planned_offers": planned,
            "checked_offers": attempted,
            "results": dict(counts),
            "failures_by_reason": dict(failures.get(key, Counter())),
            "removal": dict(details.get(key, Counter())),
            "due_remaining": remaining,
            "cycle_complete": remaining == 0,
            "requests": crawl_info.get("requests", 0),
            "status_counts": crawl_info.get("status_counts", {}),
            "latency_ms_p50": crawl_info.get("latency_ms_p50"),
            "latency_ms_p95": crawl_info.get("latency_ms_p95"),
            "stopped": crawl_info.get("stopped"),
            "budget_exhausted": crawl_info.get("budget_exhausted", False),
            "crawl_delays": crawl_info.get("crawl_delays", {}),
            "duration_seconds": crawl_info.get("duration_seconds"),
            **{
                key_: capacities.get(key, {}).get(key_)
                for key_ in ("interval_hours", "effective_interval_hours", "stretched", "reason")
            },
        }
    finished = utc_now()
    return {
        "run_id": run_id,
        "backend": backend,
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_seconds": round((finished - started).total_seconds(), 1),
        "not_attempted": reasons.get("not attempted", 0),
        "sources": report_sources,
    }


# --------------------------------------------------------------------------- discovery


def run_discovery_api(
    args: Any, backend: ApiBackend, sources: list[Source], overrides: dict | None
) -> dict:
    """Discover new offers with the crawler and send them to the ingest API."""
    from .pipeline import field_coverage

    started = utc_now()
    run_id = f"discover-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:6]}"
    known = {source.key: backend.known(source.key) for source in sources}
    with tempfile.TemporaryDirectory(prefix="fashion-finder-discover-") as scratch:
        store = CrawlStore(Path(scratch) / "crawl-state.sqlite")
        try:
            state = crawl(
                sources,
                args.limit,
                overrides,
                browser=args.browser,
                browser_wait_ms=args.browser_wait_ms,
                mode=args.mode,
                max_requests=args.max_requests,
                delay=args.delay,
                contact=args.contact_url,
                store=store,
                all_categories=args.all_categories,
                max_sitemaps=args.max_sitemaps,
                known=known,
                time_budget_minutes=args.time_budget_minutes,
                replay_dir=args.replay_dir,
            )
        finally:
            store.close()
    items = [observation(record) for records in state.records.values() for record in records]
    results = backend.push(items, intervals={}, run_id=run_id)
    counts: dict[str, Counter] = {}
    for result in results:
        counts.setdefault(result.get("source_key") or "unknown", Counter())[result["status"]] += 1
    report_sources = {}
    for source in sources:
        offers = []
        for record in state.records.get(source.key, []):
            try:
                offers.append(normalize(record))
            except (ValueError, TypeError):
                continue
        telemetry = state.telemetry.get(source.key) if state.telemetry else None
        report_sources[source.key] = {
            "known_before": len(known[source.key]),
            "records": len(state.records.get(source.key, [])),
            "results": dict(counts.get(source.key, Counter())),
            "field_coverage": field_coverage(offers),
            "errors": dict(Counter(state.errors.get(source.key, [])).most_common(10)),
            "crawl": {
                **(telemetry.as_dict() if telemetry else {}),
                "sale_pages_found": list(getattr(state, "sale_pages", {}).get(source.key, [])),
            },
        }
    finished = utc_now()
    saved, rejected = results_by_source(results)
    shop_checks = send_shop_checks(
        backend,
        build_checks(
            command="discover",
            sources=sources,
            state=state,
            started=started,
            finished=finished,
            run_id=run_identity(),
            saved=saved,
            discovered={key: len(records) for key, records in state.records.items()},
            problems=rejected,
        ),
    )
    return {
        "run_id": run_id,
        "backend": "api",
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "sources": report_sources,
        "shop_checks": shop_checks,
    }


# --------------------------------------------------------------------------- output


def markdown(report: dict[str, Any], title: str) -> str:
    """A short Markdown summary for ``$GITHUB_STEP_SUMMARY`` or a terminal."""
    lines = [
        f"## {title}",
        "",
        (
            f"Run `{report['run_id']}` ({report.get('backend')}),"
            f" {report['started_at'][:16]}Z, {report.get('duration_seconds', '-')} s."
        ),
        "",
    ]
    rows = report["sources"]
    if not rows:
        return "\n".join([*lines, "No sources selected."]) + "\n"
    first = next(iter(rows.values()))
    if "method" in first:
        lines += [
            (
                "| Source | Method | Success | Price | Sizes | p50/p95 ms | HTTP | JS | Catalogue"
                " | Cycle h (1 conn.) | Concurrency for 12 h |"
            ),
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for key, row in rows.items():
            statuses = ", ".join(
                f"{code}: {count}" for code, count in row.get("status_counts", {}).items()
            )
            lines.append(
                f"| {key} | {row['method']} | {row.get('extraction_success')} |"
                f" {row.get('price_coverage')} | {row.get('size_coverage')} |"
                f" {row.get('latency_ms_p50')}/{row.get('latency_ms_p95')} | {statuses} |"
                f" {row.get('javascript_needed', '-')} | {row.get('catalogue_size', '-')} |"
                f" {row.get('cycle_hours_one_connection', '-')} |"
                f" {row.get('concurrency_needed_for_12h', '-')} |"
            )
        return "\n".join(lines) + "\n"
    if "due_at_start" in first:
        lines += [
            (
                "| Source | Due | Checked | Updated/unchanged/new | Failures | Left due | Requests"
                " | p50/p95 ms | Interval | Stopped |"
            ),
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for key, row in rows.items():
            obs = row["results"]
            interval = f"{row.get('effective_interval_hours') or '-'} h"
            if row.get("stretched"):
                interval += " (stretched)"
            lines.append(
                f"| {key} | {row['due_at_start']} | {row['checked_offers']} |"
                f" {obs.get('updated', 0)}/{obs.get('unchanged', 0)}/{obs.get('created', 0)} |"
                f" {sum(row['failures_by_reason'].values())} | {row['due_remaining']} |"
                f" {row['requests']} | {row['latency_ms_p50'] or '-'}/{row['latency_ms_p95'] or '-'} |"
                f" {interval} | {row['stopped'] or ''} |"
            )
        for key, row in rows.items():
            if row["failures_by_reason"]:
                reasons = ", ".join(
                    f"{reason}: {count}" for reason, count in row["failures_by_reason"].items()
                )
                lines.append(f"\n- **{key}** failures: {reasons}")
            if row.get("stretched"):
                lines.append(f"\n- **{key}** interval stretched: {row.get('reason')}")
            if row["stale_over_1_5x_interval"]:
                lines.append(
                    f"\n- **{key}**: {row['stale_over_1_5x_interval']} offers older than 1.5x the interval"
                )
    else:
        lines += ["| Source | Records | Results | Requests | Stopped |", "|---|---|---|---|---|"]
        for key, row in rows.items():
            results = ", ".join(f"{name} {count}" for name, count in row["results"].items())
            lines.append(
                f"| {key} | {row['records']} | {results or '-'} |"
                f" {row['crawl'].get('requests', 0)} | {row['crawl'].get('stopped') or ''} |"
            )
    saving = report.get("saving")
    if saving:
        line = f"\nResults: {saving['sent']} sent, {saving['sent_while_crawling']} while crawling."
        if saving["api_restarts"]:
            line += f" API restarts, each followed by sending them again: {saving['api_restarts']}."
        lines.append(line)
    checks = report.get("shop_checks")
    if checks:
        outcomes = ", ".join(
            f"{name} {count}" for name, count in sorted(checks["outcomes"].items())
        )
        stored = "not stored: " + checks["error"] if checks.get("error") else "stored"
        lines.append(f"\nShop checks: {checks['shops']} shops ({outcomes}); {stored}.")
    return "\n".join(lines) + "\n"


def publish(report: dict[str, Any], title: str, render: Any = None) -> None:
    """Print the JSON report; also append Markdown to the GitHub job summary if present.

    ``render`` turns the report into Markdown (default: :func:`markdown`).
    """
    print(json.dumps(report, ensure_ascii=False, default=str))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write((render or markdown)(report, title))
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for key, row in report["sources"].items():
            stopped = row.get("stopped") or row.get("crawl", {}).get("stopped")
            if stopped:
                print(f"::warning title=Source {key} stopped::{stopped}")


def refresh_request_budget(offers: int) -> int:
    """Requests one shop may take: a page and a redirect or retry for each of its offers."""
    return min(MAX_REQUESTS, offers * 2 + 10)
