"""Authenticated ingest API for refresh runners (GitHub Actions, Render cron, laptops).

Routes (all need ``Authorization: Bearer <FASHION_FINDER_INGEST_TOKEN>``):
- ``GET  /api/v1/ingest/due?source=&limit=``: offers due for refresh;
- ``GET  /api/v1/ingest/known?source=&after=&limit=``: catalogue URLs, so discovery
  only fetches new products;
- ``POST /api/v1/ingest/offers``: a batch of at most 500 refreshed, newly discovered
  or failed offers, applied idempotently with per-item results;
- ``GET  /api/v1/ingest/photos?source=&limit=&per_offer=&after=``: visible offers whose
  policy allows photo processing, with the photos still missing from the photo index;
- ``POST /api/v1/ingest/image-index``: at most 500 photo embeddings encoded by a
  runner, merged into the photo index with per-entry results;
- ``POST /api/v1/ingest/shop-checks``: one check per shop a run selected, saved shops
  and empty ones alike, for the admin's Shop health page (``shop_checks``);
- ``GET  /api/v1/ingest/snapshot``: the catalogue and photo index as a gzip tar, with
  every non-catalogue table emptied, for the runner to publish so the next start of a
  wiped instance can restore it (``fashion_finder_data.snapshot``).

Without the environment variable the API answers 503 for every call; it never falls
back to open access. Ingest only stores offers: source policies still decide what
shoppers see. CSRF does not apply because requests carry no cookies or session and
are authenticated by the bearer token alone.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
from collections import Counter, deque
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from django.db import DatabaseError
from django.http import FileResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from pydantic import ValidationError

from fashion_finder_data.api.views import _config, _image_model_path
from fashion_finder_data.hosted_index import (
    MAX_UPLOAD_ENTRIES,
    ImageIndexUpload,
    apply_image_upload,
    photo_listing,
)
from fashion_finder_data.scheduler import (
    MAX_BATCH_ITEMS,
    BatchEnvelope,
    apply_batch,
    due_offers,
    known_urls,
    queue_stats,
    save_cycle_rows,
    save_run_row,
    summarise,
)
from fashion_finder_data.search_facts import store_prepared_quietly
from fashion_finder_data.shop_checks import MAX_CHECKS, ShopCheckBatch, save_checks
from fashion_finder_data.snapshot import build_snapshot
from fashion_finder_data.source_policy import load_policies
from fashion_finder_data.sources import NON_RETAIL_SOURCES, SOURCES
from fashion_finder_data.visual_encoder import get_encoder

TOKEN_ENV = "FASHION_FINDER_INGEST_TOKEN"
MAX_BODY_BYTES = 4 * 1024 * 1024
# 147 shops send about 75 KB; this leaves room without accepting the 4 MB of a batch.
MAX_SHOP_CHECK_BYTES = 512 * 1024
MIN_TOKEN_LENGTH = 32
# Offers whose text facts one batch stores for the search (``prepared``): its own, and
# a backlog left by a busy moment or new reading rules, a little at a time.
STORE_PER_BATCH = 2 * MAX_BATCH_ITEMS
# Longest a snapshot request spends on that backlog before it builds the file. Reading
# every offer takes minutes on the free 0.1 CPU, and the runner gives up after 5.
STORE_SECONDS_PER_SNAPSHOT = 60
# Per-process sliding-window limits; a runner needs far fewer calls than this.
RATE_LIMITS = {"GET": (120, 60.0), "POST": (60, 60.0)}
_calls: dict[tuple[str, str], deque] = {}
_calls_lock = threading.Lock()
audit_log = logging.getLogger("fashion_finder_data.ingest.audit")


def _error(detail: str, status: int, **headers: str) -> JsonResponse:
    response = JsonResponse({"detail": detail}, status=status)
    for key, value in headers.items():
        response[key] = value
    return response


def _configured_token() -> str | None:
    token = os.environ.get(TOKEN_ENV, "")
    return token if len(token) >= MIN_TOKEN_LENGTH else None


def store_id(database) -> str | None:
    """Names this copy of the catalogue. A free instance that restarts loses its disk and
    restores the last snapshot: the id is then another one, which tells a runner that what
    it stored since is gone. It is a file beside the database, never part of a snapshot."""
    path = database.path.with_name("store-id")
    try:
        if not path.exists():
            with suppress(FileExistsError), path.open("x", encoding="ascii") as stream:
                stream.write(uuid4().hex)
        return path.read_text(encoding="ascii") or None
    except OSError:
        return None


def _actor(token: str) -> str:
    return "ingest-token:" + hashlib.sha256(token.encode()).hexdigest()[:10]


def _authenticate(request) -> tuple[str | None, JsonResponse | None]:
    expected = _configured_token()
    if expected is None:
        return None, _error("the ingest API is not configured", 503)
    header = request.headers.get("Authorization", "")
    scheme, _, supplied = header.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        supplied.strip().encode(), expected.encode()
    ):
        return None, _error(
            "missing or invalid ingest token", 401, **{"WWW-Authenticate": "Bearer"}
        )
    return _actor(expected), None


def _throttled(actor: str, method: str) -> JsonResponse | None:
    limit, window = RATE_LIMITS[method]
    now = time.monotonic()
    with _calls_lock:
        calls = _calls.setdefault((actor, method), deque())
        while calls and now - calls[0] > window:
            calls.popleft()
        if len(calls) >= limit:
            wait = max(1, int(window - (now - calls[0])) + 1)
            return _error("too many ingest requests", 429, **{"Retry-After": str(wait)})
        calls.append(now)
    return None


def _guard(request, method: str) -> tuple[str | None, JsonResponse | None]:
    if request.method != method:
        return None, _error("method not allowed", 405)
    actor, problem = _authenticate(request)
    if problem is not None:
        return None, problem
    return actor, _throttled(actor, method)


def _source(request) -> tuple[str | None, JsonResponse | None]:
    source = request.GET.get("source")
    if source not in SOURCES or source in NON_RETAIL_SOURCES:
        return None, _error("source must name a configured retailer", 400)
    return source, None


def _limit(request, default: int, maximum: int) -> int | None:
    try:
        value = int(request.GET.get("limit", default))
    except ValueError:
        return None
    return value if 1 <= value <= maximum else None


def _json_body(request, limit: int = MAX_BODY_BYTES) -> tuple[bytes | None, JsonResponse | None]:
    """The raw JSON body, refused before parsing if it is too large or not JSON."""
    try:
        declared = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        declared = 0
    if declared > limit:
        return None, _error(f"request body exceeds {limit} bytes", 413)
    body = request.read(limit + 1)
    if len(body) > limit:
        return None, _error(f"request body exceeds {limit} bytes", 413)
    if request.content_type != "application/json":
        return None, _error("content type must be application/json", 415)
    return body, None


def _image_setup() -> tuple[Any, dict, Any, JsonResponse | None]:
    """The catalogue, source policies and the photo-search encoder (``search_image``'s)."""
    database, policy_path = _config()
    policies = load_policies(policy_path if policy_path and policy_path.is_file() else None)
    try:
        encoder = get_encoder(_image_model_path())
    except ValueError as exc:
        return database, policies, None, _error(f"the image model is unavailable: {exc}", 503)
    return database, policies, encoder, None


@csrf_exempt
def due(request):
    _actor_name, problem = _guard(request, "GET")
    if problem is not None:
        return problem
    source, problem = _source(request)
    if problem is not None:
        return problem
    limit = _limit(request, 500, 5000)
    if limit is None:
        return _error("limit must be between 1 and 5000", 400)
    database, _ = _config()
    try:
        offers = due_offers(database, source, limit=limit)
        stats = queue_stats(database, source)
    except DatabaseError:
        return _error("the catalogue is busy; try again shortly", 503)
    return JsonResponse({"source": source, "stats": stats, "offers": offers})


@csrf_exempt
def known(request):
    _actor_name, problem = _guard(request, "GET")
    if problem is not None:
        return problem
    source, problem = _source(request)
    if problem is not None:
        return problem
    limit = _limit(request, 5000, 10000)
    try:
        after = int(request.GET.get("after", 0))
    except ValueError:
        after = -1
    if limit is None or after < 0:
        return _error("limit must be 1–10000 and after a nonnegative id", 400)
    database, _ = _config()
    try:
        urls, cursor = known_urls(database, source, after_id=after, limit=limit)
    except DatabaseError:
        return _error("the catalogue is busy; try again shortly", 503)
    return JsonResponse({"source": source, "urls": urls, "next_after": cursor})


@csrf_exempt
def offers(request):
    actor, problem = _guard(request, "POST")
    if problem is not None:
        return problem
    body, problem = _json_body(request)
    if problem is not None:
        return problem
    try:
        envelope = BatchEnvelope.model_validate(json.loads(body))
    except (ValueError, ValidationError) as exc:
        too_many = isinstance(exc, ValidationError) and any(
            error.get("type") == "too_long" for error in exc.errors()
        )
        if too_many:
            return _error(f"a batch holds at most {MAX_BATCH_ITEMS} items", 413)
        return _error("body must be a JSON batch with an items list", 400)
    database, _ = _config()
    started = datetime.now(UTC)
    try:
        results = apply_batch(database, envelope.items, intervals=envelope.intervals)
        summary = summarise(results, envelope.items)
        for source_key, entry in summary.items():
            if source_key not in SOURCES:
                continue
            save_run_row(
                database,
                source_key=source_key,
                kind="api-ingest",
                started_at=started,
                counts=entry["counts"],
                errors={**entry["rejection_reasons"], **entry["failures"]},
                details={
                    "actor": actor,
                    "client_run_id": envelope.run_id,
                    "runner": request.headers.get("User-Agent", "")[:120],
                    "counts": dict(entry["counts"]),
                    "failures_by_reason": dict(entry["failures"]),
                },
            )
        if envelope.cycle_report:
            save_cycle_rows(database, envelope.cycle_report, actor=actor)
    except DatabaseError:
        return _error("the catalogue is busy; try again shortly", 503)
    # The search reads stored text facts instead of reading each new offer's text.
    store_prepared_quietly(database, limit=STORE_PER_BATCH)
    counts = Counter(result["status"] for result in results)
    audit_log.info(
        "ingest batch actor=%s run=%s items=%d results=%s",
        actor,
        envelope.run_id,
        len(results),
        json.dumps(dict(counts), sort_keys=True),
    )
    return JsonResponse(
        {
            "run_id": envelope.run_id,
            "store": store_id(database),
            "counts": dict(counts),
            "results": results,
        }
    )


@csrf_exempt
def photos(request):
    """Visible offers whose photos may be processed, and which are already indexed."""
    _actor_name, problem = _guard(request, "GET")
    if problem is not None:
        return problem
    source, problem = _source(request)
    if problem is not None:
        return problem
    limit = _limit(request, 500, 1000)
    try:
        per_offer = int(request.GET.get("per_offer", 1))
        after = int(request.GET.get("after", 0))
    except ValueError:
        per_offer = after = -1
    if limit is None or not 1 <= per_offer <= 8 or after < 0:
        return _error("limit must be 1–1000, per_offer 1–8 and after a nonnegative id", 400)
    database, policies, encoder, problem = _image_setup()
    if problem is not None:
        return problem
    try:
        offers, cursor = photo_listing(
            database,
            policies,
            encoder.version,
            source,
            after_id=after,
            limit=limit,
            per_offer=per_offer,
        )
    except DatabaseError:
        return _error("the catalogue is busy; try again shortly", 503)
    return JsonResponse(
        {
            "source": source,
            "feature_version": encoder.version,
            "offers": offers,
            "next_after": cursor,
        }
    )


@csrf_exempt
def image_index(request):
    """Merge photo embeddings encoded by a runner into the photo index."""
    actor, problem = _guard(request, "POST")
    if problem is not None:
        return problem
    body, problem = _json_body(request)
    if problem is not None:
        return problem
    try:
        upload = ImageIndexUpload.model_validate(json.loads(body))
    except (ValueError, ValidationError) as exc:
        too_many = isinstance(exc, ValidationError) and any(
            error.get("type") == "too_long" for error in exc.errors()
        )
        if too_many:
            return _error(f"an upload holds at most {MAX_UPLOAD_ENTRIES} entries", 413)
        return _error("body must be JSON with feature_version and an entries list", 400)
    database, policies, encoder, problem = _image_setup()
    if problem is not None:
        return problem
    if upload.feature_version != encoder.version:
        return _error(
            f"feature_version {upload.feature_version} does not match this API's image"
            f" encoder {encoder.version}; encode with the same model",
            400,
        )
    try:
        outcome = apply_image_upload(database, policies, encoder, upload.entries)
    except DatabaseError:
        return _error("the catalogue is busy; try again shortly", 503)
    results = outcome["results"]
    counts = Counter(result["status"] for result in results)
    reasons = Counter(result["reason"] for result in results if result["status"] == "rejected")
    audit_log.info(
        "image index batch actor=%s run=%s entries=%d results=%s rejected=%s index_entries=%d",
        actor,
        upload.run_id,
        len(results),
        json.dumps(dict(counts), sort_keys=True),
        json.dumps(dict(reasons.most_common(5)), ensure_ascii=False),
        outcome["index_entries"],
    )
    return JsonResponse(
        {
            "run_id": upload.run_id,
            "feature_version": encoder.version,
            "counts": dict(counts),
            "results": results,
            "index_entries": outcome["index_entries"],
        }
    )


@csrf_exempt
def shop_checks(request):
    """Store one check per shop of a finished run, including shops that saved nothing."""
    actor, problem = _guard(request, "POST")
    if problem is not None:
        return problem
    body, problem = _json_body(request, MAX_SHOP_CHECK_BYTES)
    if problem is not None:
        return problem
    try:
        envelope = ShopCheckBatch.model_validate(json.loads(body))
    except (ValueError, ValidationError) as exc:
        too_many = isinstance(exc, ValidationError) and any(
            error.get("type") == "too_long" for error in exc.errors()
        )
        if too_many:
            return _error(f"a request holds at most {MAX_CHECKS} checks", 413)
        return _error("body must be JSON with a non-empty checks list", 400)
    database, _ = _config()
    try:
        results = save_checks(database, envelope.checks)
    except DatabaseError:
        return _error("the catalogue is busy; try again shortly", 503)
    counts = Counter(result["status"] for result in results)
    audit_log.info(
        "shop checks actor=%s checks=%d results=%s",
        actor,
        len(results),
        json.dumps(dict(counts), sort_keys=True),
    )
    return JsonResponse(
        {
            "counts": dict(counts),
            "rejected": [result for result in results if result["status"] == "rejected"],
        }
    )


@csrf_exempt
def snapshot(request):
    """The catalogue as a gzip tar for the runner to publish; private tables come empty."""
    actor, problem = _guard(request, "GET")
    if problem is not None:
        return problem
    database, _ = _config()
    # The snapshot carries the offers' text facts, so a woken instance need not read
    # each text again before its first search.
    store_prepared_quietly(database, seconds=STORE_SECONDS_PER_SNAPSHOT)
    # FileResponse closes the file once the download ends, so no `with` block here.
    buffer = tempfile.TemporaryFile()  # noqa: SIM115
    try:
        summary = build_snapshot(database.path, buffer)
    except (sqlite3.Error, OSError):
        buffer.close()
        return _error("the catalogue is busy; try again shortly", 503)
    size = buffer.tell()
    buffer.seek(0)
    audit_log.info(
        "snapshot actor=%s offers=%d photo_index=%s bytes=%d",
        actor,
        summary["offers"],
        summary["photo_index"],
        size,
    )
    response = FileResponse(
        buffer,
        content_type="application/gzip",
        as_attachment=True,
        filename="catalogue-snapshot.tar.gz",
    )
    response["X-Snapshot-Offers"] = str(summary["offers"])
    response["X-Snapshot-Photo-Index"] = "1" if summary["photo_index"] else "0"
    return response
