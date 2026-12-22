"""One row per shop per crawl run, so the admin can see which shops changed or went quiet.

The catalogue's run log (``collection_run``) only gets a row for a shop whose offers
reached the catalogue, so a shop that answered 403 or found nothing left no trace. At
the end of every ``collect`` (discover) and ``refresh`` run the CLI now records a check
for EVERY selected shop: in API mode through ``POST /api/v1/ingest/shop-checks``, in
database mode straight into the ``shop_check`` table. The table is part of the public
snapshot (it holds counts and reasons, never secrets), so the history survives the free
API's wipe-on-sleep; the newest :data:`KEEP_PER_SHOP` checks of each shop are kept.

Outcomes (``docs/admin.md``):

- ``ok``: offers were saved and nothing went wrong;
- ``partial``: offers were saved, but the shop stopped us part-way or more than one
  check in ten failed or was rejected;
- ``blocked``: nothing saved and the shop refused us (HTTP 401/403/429, a bot challenge
  or CAPTCHA, an AI or text-and-data-mining opt-out, a too-long crawl delay);
- ``failed``: nothing saved and the shop could not be read (server errors, network
  errors, every page an error);
- ``empty``: the shop answered but nothing was saved (no products found, or a refresh
  with no offers due).
"""

from __future__ import annotations

import os
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from .sources import NON_RETAIL_SOURCES, SOURCES, Source

PIPELINE_ENV = "FASHION_FINDER_PIPELINE"
PIPELINES = ("clothes", "deals")
COMMANDS = ("discover", "refresh")
OUTCOMES = ("ok", "partial", "blocked", "failed", "empty")
GOOD_OUTCOMES = frozenset({"ok", "partial"})
KEEP_PER_SHOP = 30
MAX_CHECKS = 500  # one request; 157 shops are configured today
MAX_STOP_REASON = 200
MAX_ERROR_SUMMARY = 300
MAX_STATUS_CODES = 60
MAX_RECORDS = 10_000_000
FUTURE_TOLERANCE = timedelta(minutes=10)
# Ingest statuses that mean the offer is in the catalogue after this run.
SAVED_STATUSES = ("created", "updated", "unchanged")
# A stop for one of these reasons means the shop refuses us, not that it is broken.
_BLOCKED = re.compile(
    r"\b(?:401|403|429)\b|challenge|captcha|bot manager|interruption|data-mining|tdmrep"
    r"|noai|crawl delay|retry-after",
    re.IGNORECASE,
)
_STATUS_CODE = re.compile(r"[1-5]\d\d")
_RUN_ID = r"^[A-Za-z0-9_.:-]+$"


def department_pipeline(source_key: str) -> str:
    """The pipeline a shop belongs to: fashion shops are Clothes, every other (mixed too) Deals."""
    source = SOURCES.get(source_key)
    return "clothes" if source is not None and source.department == "fashion" else "deals"


def pipeline_for(source_key: str) -> str:
    """The pipeline that ran this check: ``FASHION_FINDER_PIPELINE``, else the shop's own."""
    configured = os.environ.get(PIPELINE_ENV, "").strip().lower()
    return configured if configured in PIPELINES else department_pipeline(source_key)


def run_identity() -> str:
    """The GitHub Actions run id when the CLI runs there (it links back to the run)."""
    run = os.environ.get("GITHUB_RUN_ID", "").strip()
    return run if re.fullmatch(r"\d{1,20}", run) else uuid4().hex


def classify(
    *,
    saved: int,
    stop_reason: str | None,
    status_counts: dict[str, int],
    problems: int = 0,
    network_errors: int = 0,
    planned: int | None = None,
) -> str:
    """One shop's outcome in one run (see the module docstring)."""
    if saved > 0:
        return "partial" if stop_reason or problems * 10 > saved else "ok"
    if stop_reason:
        return "blocked" if _BLOCKED.search(stop_reason) else "failed"
    if planned == 0:
        return "empty"  # a refresh with nothing due never contacted the shop
    total = sum(status_counts.values())
    answered = sum(
        count for code, count in status_counts.items() if code.startswith("2") or code == "304"
    )
    if total and not answered:
        refused = sum(
            count for code, count in status_counts.items() if code in {"401", "403", "429"}
        )
        return "blocked" if refused * 2 >= total else "failed"
    if not total and network_errors:
        return "failed"
    return "empty"


def _summary(errors: list[str], problems: Counter, note: str = "") -> str:
    counts = Counter(errors) + problems
    parts = [note] if note else []
    parts += [
        f"{reason} (x{count})" if count > 1 else reason for reason, count in counts.most_common(3)
    ]
    return "; ".join(parts)[:MAX_ERROR_SUMMARY]


def build_checks(
    *,
    command: str,
    sources: list[Source],
    state: Any,
    started: datetime,
    finished: datetime,
    run_id: str,
    saved: dict[str, int],
    discovered: dict[str, int],
    problems: dict[str, Counter] | None = None,
    planned: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """One check per selected shop from a run's crawl state and ingest results.

    ``state`` is the run's ``CrawlState``; ``saved`` counts offers now in the catalogue,
    ``discovered`` the product records the crawler extracted, ``problems`` rejected
    records and failed checks by reason, ``planned`` (refresh) the offers that were due.
    """
    problems = problems or {}
    rows = []
    for source in sources:
        key = source.key
        telemetry = state.telemetry.get(key) if getattr(state, "telemetry", None) else None
        crawl = telemetry.as_dict() if telemetry else {}
        statuses = {
            str(code): int(count)
            for code, count in (crawl.get("status_counts") or {}).items()
            if _STATUS_CODE.fullmatch(str(code))
        }
        stop = str(crawl.get("stopped") or "")[:MAX_STOP_REASON]
        network = sum(
            count
            for reason, count in (crawl.get("errors_by_reason") or {}).items()
            if str(reason).startswith("network:")
        )
        shop_saved = int(saved.get(key, 0))
        shop_problems = problems.get(key, Counter())
        shop_planned = planned.get(key, 0) if planned is not None else None
        rows.append(
            {
                "pipeline": pipeline_for(key),
                "command": command,
                "run_id": run_id,
                "source_key": key,
                "started_at": started.astimezone(UTC).isoformat(),
                "finished_at": finished.astimezone(UTC).isoformat(),
                "outcome": classify(
                    saved=shop_saved,
                    stop_reason=stop,
                    status_counts=statuses,
                    problems=sum(shop_problems.values()),
                    network_errors=network,
                    planned=shop_planned,
                ),
                "records_discovered": int(discovered.get(key, 0)),
                "records_saved": shop_saved,
                "status_counts": dict(sorted(statuses.items())[:MAX_STATUS_CODES]),
                "stop_reason": stop,
                "error_summary": _summary(
                    [str(error) for error in getattr(state, "errors", {}).get(key, [])],
                    shop_problems,
                    "no offers due" if shop_planned == 0 else "",
                ),
            }
        )
    return rows


def results_by_source(results: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, Counter]]:
    """Offers saved and records rejected (by reason) per shop, from ingest results."""
    saved: Counter = Counter()
    rejected: dict[str, Counter] = {}
    for result in results:
        key = result.get("source_key")
        if not key:
            continue
        if result.get("status") in SAVED_STATUSES:
            saved[key] += 1
        elif result.get("status") == "rejected":
            reason = f"rejected: {str(result.get('reason') or 'invalid')[:60]}"
            rejected.setdefault(key, Counter())[reason] += 1
    return dict(saved), rejected


# --------------------------------------------------------------------------- validation


class ShopCheckIn(BaseModel):
    """One check as the ingest API accepts it."""

    model_config = {"extra": "forbid"}

    pipeline: Literal["clothes", "deals"]
    command: Literal["discover", "refresh"]
    run_id: str = Field(min_length=1, max_length=64, pattern=_RUN_ID)
    source_key: str = Field(max_length=32)
    started_at: AwareDatetime
    finished_at: AwareDatetime
    outcome: Literal["ok", "partial", "blocked", "failed", "empty"]
    records_discovered: StrictInt = Field(ge=0, le=MAX_RECORDS)
    records_saved: StrictInt = Field(ge=0, le=MAX_RECORDS)
    status_counts: dict[str, StrictInt] = Field(default_factory=dict)
    stop_reason: str = Field(default="", max_length=MAX_STOP_REASON)
    error_summary: str = Field(default="", max_length=MAX_ERROR_SUMMARY)

    @field_validator("source_key")
    @classmethod
    def retailer(cls, value: str) -> str:
        if value not in SOURCES or value in NON_RETAIL_SOURCES:
            raise ValueError("source_key must name a configured retailer")
        return value

    @field_validator("status_counts")
    @classmethod
    def http_statuses(cls, value: dict[str, int]) -> dict[str, int]:
        if len(value) > MAX_STATUS_CODES:
            raise ValueError(f"at most {MAX_STATUS_CODES} status codes")
        for code, count in value.items():
            if not _STATUS_CODE.fullmatch(code) or not 0 <= count <= MAX_RECORDS:
                raise ValueError("status_counts maps HTTP status codes to counts")
        return value

    @model_validator(mode="after")
    def times(self) -> ShopCheckIn:
        if self.finished_at < self.started_at:
            raise ValueError("finished_at is before started_at")
        if self.finished_at > datetime.now(UTC) + FUTURE_TOLERANCE:
            raise ValueError("finished_at is in the future")
        return self


class ShopCheckBatch(BaseModel):
    model_config = {"extra": "forbid"}

    checks: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_CHECKS)


def _reason(exc: ValidationError) -> str:
    error = exc.errors()[0]
    where = ".".join(str(part) for part in error.get("loc", ())) or "check"
    return f"{where}: {error.get('msg', 'invalid')}"[:200]


# --------------------------------------------------------------------------- storage


def save_checks(database: Any, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and store each check on its own; a repeated (run, command, shop) replaces.

    Afterwards only the newest :data:`KEEP_PER_SHOP` checks of each shop are kept.
    """
    from django.apps import apps
    from django.db import transaction

    Check = apps.get_model("catalogue", "ShopCheck")
    results: list[dict[str, Any]] = []
    valid: list[tuple[int, ShopCheckIn]] = []
    for index, raw in enumerate(items):
        try:
            valid.append((index, ShopCheckIn.model_validate(raw)))
        except ValidationError as exc:
            key = raw.get("source_key") if isinstance(raw, dict) else None
            results.append(
                {
                    "index": index,
                    "source_key": key if key in SOURCES else None,
                    "status": "rejected",
                    "reason": _reason(exc),
                }
            )
    with transaction.atomic(using=database.alias):
        checks = Check.objects.using(database.alias)
        for index, check in valid:
            values = check.model_dump()
            identity = {name: values.pop(name) for name in ("run_id", "command", "source_key")}
            checks.update_or_create(**identity, defaults=values)
            results.append({"index": index, "source_key": check.source_key, "status": "saved"})
        for key in {check.source_key for _, check in valid}:
            stale = list(
                checks.filter(source_key=key)
                .order_by("-finished_at", "-id")
                .values_list("id", flat=True)[KEEP_PER_SHOP:]
            )
            if stale:
                checks.filter(id__in=stale).delete()
    return sorted(results, key=lambda result: result["index"])
