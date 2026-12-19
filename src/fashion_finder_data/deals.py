"""Which offers are on sale, and by how much.

Two sources, the shop's own first:

* ``shop``: the product page shows a crossed-out regular price above the price. The
  collector stores it as ``original_price_amount``.
* ``tracked``: our own price history. The price dropped in the last 30 days and is
  below every price we saw in the 30 days before that drop. That is the reference the
  EU price-indication rules ask shops to use, so a price raised and then "cut" back to
  where it was does not count. The price before the drop must have held for a day:
  two readings that disagree minutes apart are a parsing difference, not a sale.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from typing import Any

from django.db.models import Count

from .storage import Database

WINDOW = timedelta(days=30)
MIN_HELD = timedelta(hours=24)
SHOP_MIN_PERCENT = 1
TRACKED_MIN_PERCENT = 5
# A bigger cut than this is far more often a parsing slip (a unit price, a bundle)
# than a real sale, so it is not shown as a deal.
MAX_PERCENT = 90


@dataclass(frozen=True)
class TrackedDrop:
    was: str
    since: str


def _money(value: Any) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return amount if amount.is_finite() and amount > 0 else None


def _percent(was: Decimal, price: Decimal) -> int:
    """Whole percent off, rounded down so a deal is never overstated."""
    return int(((was - price) * 100 / was).to_integral_value(rounding=ROUND_FLOOR))


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def deal_for(row: dict[str, Any], tracked: dict[int, TrackedDrop] | None = None) -> dict | None:
    """The deal to show for one offer row, or None when it is not on sale."""
    price = _money(row.get("price_amount"))
    if price is None:
        return None
    was = _money(row.get("original_price_amount"))
    if was is not None and was > price:
        percent = _percent(was, price)
        if SHOP_MIN_PERCENT <= percent <= MAX_PERCENT:
            return {"was": row["original_price_amount"], "percent": percent, "basis": "shop"}
    drop = tracked.get(row.get("id")) if tracked else None
    if drop is not None:
        was = _money(drop.was)
        if was is not None and was > price:
            percent = _percent(was, price)
            if TRACKED_MIN_PERCENT <= percent <= MAX_PERCENT:
                return {
                    "was": drop.was,
                    "percent": percent,
                    "basis": "tracked",
                    "since": drop.since,
                }
    return None


def drop_from_history(history: list[tuple[str, str]], now: datetime) -> TrackedDrop | None:
    """A price drop from one offer's observations, oldest first as (observed_at, price).

    The newest observation is the current price. It counts when it started within the
    last 30 days, the price before it held for at least a day, and it is lower than
    every price in force during the 30 days before it.
    """
    if len(history) < 2:
        return None
    started_text, current_text = history[-1]
    current = _money(current_text)
    started = _utc(started_text)
    if current is None or started > now or started < now - WINDOW:
        return None
    if started - _utc(history[-2][0]) < MIN_HELD:
        return None
    window_start = started - WINDOW
    before: list[tuple[str, Decimal]] = []
    in_force_at_start: tuple[str, Decimal] | None = None
    for observed_text, price_text in history[:-1]:
        price = _money(price_text)
        if price is None:
            continue
        if _utc(observed_text) <= window_start:
            in_force_at_start = (price_text, price)
        else:
            before.append((price_text, price))
    if in_force_at_start is not None:
        before.append(in_force_at_start)
    if not before:
        return None
    lowest_text, lowest = min(before, key=lambda item: item[1])
    if current >= lowest:
        return None
    return TrackedDrop(was=lowest_text, since=started_text)


def tracked_drops(
    engine: Database, *, now: datetime, offer_ids: Iterable[int] | None = None
) -> dict[int, TrackedDrop]:
    """Recent price drops by offer id, from the price history.

    Only offers whose history holds more than one price can have dropped, so the
    second query reads the few rows of those offers, not the whole history.
    """
    from .catalogue.models import PriceObservation

    observations = PriceObservation.objects.using(engine.alias).filter(currency="HUF")
    if offer_ids is not None:
        observations = observations.filter(offer_id__in=list(offer_ids))
    changed = [
        row["offer_id"]
        for row in observations.values("offer_id")
        .annotate(prices=Count("price_amount", distinct=True))
        .filter(prices__gt=1)
    ]
    histories: dict[int, list[tuple[str, str]]] = {}
    for start in range(0, len(changed), 500):
        rows = (
            observations.filter(offer_id__in=changed[start : start + 500])
            .order_by("offer_id", "observed_at", "id")
            .values_list("offer_id", "observed_at", "price_amount")
        )
        for offer_id, observed_at, price in rows:
            histories.setdefault(offer_id, []).append((observed_at, price))
    drops: dict[int, TrackedDrop] = {}
    for offer_id, history in histories.items():
        try:
            drop = drop_from_history(history, now)
        except ValueError:
            continue
        if drop is not None:
            drops[offer_id] = drop
    return drops
