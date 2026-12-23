"""Re-check one stale offer's product page while a shopper looks at it.

The catalogue is built ahead of time by the refresh workflow, so a price on screen
can be most of a day old. When search results show an offer last checked more than
``recheck_after()`` ago, the page asks the API to read that one product page again.
The answer goes through the refresh scheduler's own rules (``apply_batch``): a
changed price is stored with its history, and HTTP 404/410 starts the two-check
removal, so a shopper's re-check never hides an offer on one bad answer.

Limits keep a free 512 MB instance responsive and the shops unbothered: one
re-check at a time per process, a gap per shop, an hourly cap, a short timeout, a
page-size cap, and a pause after a failed page. Very large pages are cut down to
their head and JSON-LD before parsing. Only shops read over plain HTTP qualify;
shops that need a browser stay as the last refresh left them.
"""

from __future__ import annotations

import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from .crawl_state import product_key
from .image_fetch import _OPENER, RobotsRules, ascii_url, http_get
from .politeness import politeness_off
from .public_catalogue import public_offer
from .scheduler import apply_batch
from .schema import RawProductRecord
from .source_policy import SourcePolicy
from .sources import NON_RETAIL_SOURCES, SOURCES, USER_AGENT, Source, allowed_url
from .storage import Database
from .structured_data import extract

ENABLE_ENV = "FASHION_FINDER_LIVE_RECHECK"
AFTER_ENV = "FASHION_FINDER_RECHECK_AFTER_HOURS"
# The night's refresh reads every due offer once (.github/workflows), so during the day a
# shopper sees that price; a page is read again only later in the day, or when the refresh
# missed it. At 6 hours most results were read again half of each day, and each search set
# off re-checks that held one of the API's threads.
DEFAULT_AFTER_HOURS = 13.0
TIMEOUT_SECONDS = 8
MAX_PAGE_BYTES = 8 * 1024 * 1024
SLIM_OVER_BYTES = 1024 * 1024
HOST_GAP_SECONDS = 3.0
HOURLY_CAP = 120
FAILURE_PAUSE_SECONDS = 30 * 60

Page = tuple[str, bytes, Mapping[str, str]]  # final URL, body, lower-case headers


def enabled() -> bool:
    """On unless switched off; never for the synthetic demo catalogue."""
    return (
        os.environ.get(ENABLE_ENV, "1").strip() != "0"
        and os.environ.get("FASHION_FINDER_DEMO_MODE") != "1"
    )


def recheck_after() -> timedelta:
    """How old a check must be before a shopper's view reads the page again."""
    try:
        hours = float(os.environ.get(AFTER_ENV, DEFAULT_AFTER_HOURS))
    except ValueError:
        hours = DEFAULT_AFTER_HOURS
    return timedelta(hours=min(max(hours, 0.25), 72.0))


def fetch_page(url: str) -> Page:
    """One product page over HTTPS, following redirects only within the same site."""
    request = urllib.request.Request(
        ascii_url(url),
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "hu-HU,hu;q=0.9,en;q=0.5",
        },
    )
    with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
        body = response.read(MAX_PAGE_BYTES + 1)
        headers = {key.lower(): value for key, value in response.headers.items()}
        final = response.geturl()
    if len(body) > MAX_PAGE_BYTES:
        raise ValueError(f"page exceeds {MAX_PAGE_BYTES // (1024 * 1024)} MB")
    return final, body, headers


_HEAD_END = re.compile(rb"</head\s*>", re.IGNORECASE)
_JSON_LD = re.compile(
    rb"<script\b[^>]*application/ld\+json[^>]*>.*?</script\s*>", re.IGNORECASE | re.DOTALL
)


def slim_page(body: bytes) -> bytes:
    """A large page cut down to its head and its JSON-LD blocks.

    Some shops send pages of several megabytes (Sinsay: 4.6 MB, its product JSON-LD
    4.5 MB in). Parsing all of it would briefly take tens of megabytes on a 512 MB
    instance, while the head (robots, OpenGraph, embedded state) and the JSON-LD hold
    what a re-check reads. Smaller pages are parsed whole.
    """
    if len(body) <= SLIM_OVER_BYTES:
        return body
    end = _HEAD_END.search(body)
    head = body[: end.start()] if end else b"<html><head>"
    blocks = b"".join(match.group(0) for match in _JSON_LD.finditer(body))
    return head + blocks + b"</head><body></body></html>"


class Gate:
    """One re-check at a time, a gap per shop, an hourly cap, a pause after failures."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        gap: float = HOST_GAP_SECONDS,
        cap: int = HOURLY_CAP,
        pause: float = FAILURE_PAUSE_SECONDS,
    ):
        self._clock = clock
        self._gap = gap
        self._cap = cap
        self._pause = pause
        self._running = threading.Lock()
        self._state = threading.Lock()
        self._last: dict[str, float] = {}
        self._recent: deque[float] = deque()
        self._failed: dict[int, float] = {}

    def paused(self, offer_id: int) -> bool:
        with self._state:
            failed = self._failed.get(offer_id)
            return failed is not None and self._clock() - failed < self._pause

    def enter(self, host: str) -> bool:
        """Take the single slot for ``host``; False means answer "busy" without fetching."""
        if not self._running.acquire(blocking=False):
            return False
        with self._state:
            now = self._clock()
            while self._recent and now - self._recent[0] >= 3600:
                self._recent.popleft()
            last = self._last.get(host)
            if len(self._recent) >= self._cap or (last is not None and now - last < self._gap):
                self._running.release()
                return False
            self._last[host] = now
            self._recent.append(now)
        return True

    def leave(self, offer_id: int, *, failed: bool) -> None:
        with self._state:
            if failed:
                self._failed[offer_id] = self._clock()
            else:
                self._failed.pop(offer_id, None)
        self._running.release()


GATE = Gate()
_ROBOTS = RobotsRules(lambda url: http_get(url))


def _utc(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _failure(offer: Mapping[str, Any], checked_at: datetime, reason: str, **extra: Any) -> dict:
    return {
        "type": "failure",
        "offer_id": offer["id"],
        "source_key": offer["source_key"],
        "checked_at": checked_at,
        "reason": reason[:200],
        **extra,
    }


def _charset(headers: Mapping[str, str]) -> str:
    for part in headers.get("content-type", "").split(";")[1:]:
        key, _, value = part.strip().partition("=")
        if key.lower() == "charset" and value:
            return value.strip("\"'")
    return "utf-8"


def _observe(
    source: Source, offer: Mapping[str, Any], fetch: Callable[[str], Page], checked_at: datetime
) -> dict | None:
    """The scheduler item for one read of the offer's page; None means store nothing."""
    url = offer["source_url"]
    try:
        final, body, headers = fetch(url)
    except urllib.error.HTTPError as exc:
        gone = exc.code in (404, 410)
        return _failure(offer, checked_at, f"HTTP {exc.code}", gone=gone, http_status=exc.code)
    except (OSError, ValueError) as exc:
        detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        return _failure(offer, checked_at, f"fetch failed: {detail}")
    if not allowed_url(source, final):
        return _failure(offer, checked_at, "redirected outside the Hungarian storefront")
    body = slim_page(body)
    try:
        text = body.decode(_charset(headers), "replace")
    except LookupError:
        text = body.decode("utf-8", "replace")
    result = extract(
        text,
        final,
        source,
        listing_category=source.category,
        robots_header=headers.get("x-robots-tag"),
    )
    polite = not politeness_off()
    if polite and result.robots & {"noai", "noindex"}:
        return None
    records = [
        RawProductRecord(
            source_key=source.key,
            source_url=final,
            fetched_at=checked_at,
            adapter_version=f"structured-{result.method or 'unknown'}-v1",
            product=product,
        )
        for product in result.products
    ]
    wanted = {product_key(url), product_key(final)}
    record = next(
        (item for item in records if product_key(str(item.product.get("url"))) in wanted),
        records[0] if len(records) == 1 else None,
    )
    if record is None:
        reason = result.rejected[0] if result.rejected else "no product on the page"
        return _failure(offer, checked_at, f"extraction: {reason}")
    if record.product.get("discontinued"):
        return _failure(offer, checked_at, "discontinued product", gone=True)
    if polite and "noimageai" in result.robots:
        record.product["images"] = []
    return {"type": "observation", "record": record, "offer_id": offer["id"]}


def recheck(
    database: Database,
    offer_id: int,
    policies: dict[tuple[str, str], SourcePolicy],
    *,
    now: datetime | None = None,
    fetch: Callable[[str], Page] | None = None,
    gate: Gate | None = None,
    robots: RobotsRules | None = None,
) -> dict[str, Any] | None:
    """Read a stale offer's page again; None when the offer is unknown or not shown.

    ``result`` is one of: fresh (checked recently, nothing fetched), updated,
    unchanged, unavailable (now sold out or hidden), gone (the page answered 404/410
    or the product is discontinued), failed, busy (limits reached, try later) and
    skipped (switched off, browser-only shop, robots rules). ``offer`` is what the
    shopper should see now; ``previous_price`` is set when the price changed.
    """
    current = now or datetime.now(UTC)
    fetch = fetch or fetch_page
    gate = gate or GATE
    robots = robots or _ROBOTS
    before = public_offer(database, offer_id, policies, now=current)
    if before is None:
        return None

    def answer(result: str, offer: dict | None = before, **extra: Any) -> dict[str, Any]:
        return {"result": result, "offer": offer, **extra}

    if not enabled():
        return answer("skipped", detail="live re-check is switched off")
    if before["last_checked_at"] and current - _utc(before["last_checked_at"]) < recheck_after():
        return answer("fresh")
    source = SOURCES.get(before["source_key"])
    if source is None or source.key in NON_RETAIL_SOURCES:
        return answer("skipped", detail="not a retailer offer")
    if source.rendering != "http":
        return answer("skipped", detail="this shop's pages need a browser")
    if not allowed_url(source, before["source_url"]):
        return answer("skipped", detail="the offer address is outside the shop")
    if gate.paused(offer_id):
        return answer("failed", detail="the last re-check failed; trying again later")
    if not gate.enter((urlsplit(before["source_url"]).hostname or "").lower()):
        return answer("busy")
    item: dict | None = None
    try:
        if not politeness_off() and not robots.allowed(before["source_url"]):
            return answer("skipped", detail="robots.txt disallows the page")
        item = _observe(source, before, fetch, current)
    finally:
        gate.leave(offer_id, failed=item is None or item["type"] == "failure")
    if item is None:
        return answer("skipped", detail="the page opts out (robots tags)")
    [applied] = apply_batch(database, [item], now=current)
    if item["type"] == "failure":
        if item.get("gone"):
            return answer("gone", offer=None, detail=item["reason"])
        return answer("failed", detail=item["reason"])
    if applied["status"] == "rejected":
        return answer("failed", detail=applied.get("reason"))
    after = public_offer(database, offer_id, policies, now=current)
    if after is None:
        return answer("unavailable", offer=None)
    if Decimal(after["price_amount"]) != Decimal(before["price_amount"]):
        return answer("updated", offer=after, previous_price=before["price_amount"])
    return answer("updated" if applied["status"] == "updated" else "unchanged", offer=after)
