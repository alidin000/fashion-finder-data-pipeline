"""The admin's Shop health table: every configured shop, its last checks and what changed.

One row per shop in ``source_definitions.toml`` (demo and practice sources aside), built
from the newest ``shop_check`` rows (``shop_checks``) and the catalogue as it is now.

A shop is judged by its newest check that reached it. A refresh records an ``empty``
"no offers due" check for every shop with nothing to re-check, without contacting it;
such checks are counted ("later idle checks") but would otherwise hide the morning's
``blocked`` result. "Previous" means the shop's previous check by the same command, because a discovery
run and a refresh run save very different numbers; the outcome markers fall back to the
check just before when the shop has none by that command yet.

Change markers:

- ``new``: the shop's first check;
- ``recovered``: saved offers again after a blocked or failed check;
- ``started failing``: failed after a check that saved offers;
- ``now blocked``: blocked, and the previous check was not;
- ``big drop``: not failed or blocked, but saved less than half as many offers as the
  previous check by the same command (when that one saved at least :data:`BIG_DROP_MIN`).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from django.db.models import Count, Q

from .deals import deal_for
from .shop_checks import GOOD_OUTCOMES, department_pipeline
from .sources import PRODUCTION_SOURCES
from .storage import Database

BIG_DROP_MIN = 10
FAILING_OUTCOMES = frozenset({"failed", "blocked"})


def reached_shop(check: Any) -> bool:
    """False for a check that never contacted the shop (a refresh with nothing due)."""
    return bool(
        check.outcome != "empty"
        or check.status_counts
        or check.stop_reason
        or check.records_discovered
        or check.records_saved
    )


def changes(latest: Any, previous: Any, before: Any = None) -> list[str]:
    """Change markers for a shop's latest check.

    ``previous`` is the previous check by the same command, ``before`` the check just
    before the latest one whatever its command (None: this is the first check).
    """
    if latest is None:
        return []
    if before is None:
        return ["new"]
    reference = previous or before
    markers = []
    if latest.outcome in GOOD_OUTCOMES and reference.outcome in FAILING_OUTCOMES:
        markers.append("recovered")
    if latest.outcome == "failed" and reference.outcome in GOOD_OUTCOMES:
        markers.append("started failing")
    if latest.outcome == "blocked" and reference.outcome != "blocked":
        markers.append("now blocked")
    if (
        previous is not None
        and latest.outcome not in FAILING_OUTCOMES  # already marked above
        and previous.records_saved >= BIG_DROP_MIN
        and latest.records_saved * 2 < previous.records_saved
    ):
        markers.append("big drop")
    return markers


def _offer_counts(database: Database) -> tuple[Counter, Counter]:
    """Offers a shopper can find now and, of them, deals by the shop's crossed-out price."""
    from .catalogue.models import RetailerOffer

    live = (
        RetailerOffer.objects.using(database.alias)
        .filter(status="active", price_amount__isnull=False)
        .exclude(availability_status="out_of_stock")
    )
    offers = Counter(
        {
            row["retailer__source_key"]: row["n"]
            for row in live.values("retailer__source_key").annotate(n=Count("id"))
        }
    )
    deals: Counter = Counter()
    rows = live.filter(Q(original_price_amount__isnull=False) & ~Q(original_price_amount=""))
    for row in rows.values("price_amount", "original_price_amount", "retailer__source_key"):
        if deal_for(row) is not None:
            deals[row["retailer__source_key"]] += 1
    return offers, deals


def shop_health(database: Database) -> list[dict[str, Any]]:
    """One row per configured shop, sorted by name."""
    from .catalogue.models import ShopCheck

    history: dict[str, list[ShopCheck]] = {}
    for check in ShopCheck.objects.using(database.alias).order_by("-finished_at", "-id"):
        history.setdefault(check.source_key, []).append(check)
    offers, deals = _offer_counts(database)
    rows = []
    for key, source in PRODUCTION_SOURCES.items():
        checks = history.get(key, [])
        judged = [check for check in checks if reached_shop(check)] or checks
        latest = judged[0] if judged else None
        previous = (
            next((check for check in judged[1:] if check.command == latest.command), None)
            if latest
            else None
        )
        rows.append(
            {
                "key": key,
                "name": source.display_name,
                "pipeline": department_pipeline(key),
                "department": source.department,
                "config_status": source.status,
                "latest": latest,
                "previous": previous,
                "checks": len(checks),
                # Newer checks that never reached the shop (refreshes with nothing due).
                "idle_after": checks.index(latest) if latest else 0,
                "offers": offers.get(key, 0),
                "deals": deals.get(key, 0),
                "changes": changes(latest, previous, judged[1] if len(judged) > 1 else None),
                "failing": latest is not None and latest.outcome in FAILING_OUTCOMES,
            }
        )
    return sorted(rows, key=lambda row: (row["name"].casefold(), row["key"]))


def summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Shops by last outcome, never checked, and changed."""
    counts = Counter(row["latest"].outcome if row["latest"] else "never" for row in rows)
    return {
        "shops": len(rows),
        "changed": sum(1 for row in rows if row["changes"]),
        **{outcome: counts.get(outcome, 0) for outcome in ("ok", "partial", "blocked")},
        **{outcome: counts.get(outcome, 0) for outcome in ("failed", "empty", "never")},
    }
