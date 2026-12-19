"""The shop filter lists shops by name, only those a search can show now."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from test_public_api import ApiRequester, add_offer

from fashion_finder_data.storage import open_database


def policies(tmp_path):
    path = tmp_path / "policies.json"
    approved = {
        "approval_status": "approved",
        "evidence_ref": "private approval record 1",
        "allow_public_listing": True,
        "freshness_hours": 24,
    }
    path.write_text(
        json.dumps(
            [
                {"source_key": "mohito", **approved},
                {"source_key": "reserved", **approved},
                {"source_key": "sinsay", **approved},
                {
                    **approved,
                    "source_key": "cropp",
                    "approval_status": "pending",
                    "allow_public_listing": False,
                },
            ]
        ),
        encoding="utf-8",
    )
    return path


def test_shops_are_named_counted_and_limited_to_what_search_can_show(tmp_path):
    path = tmp_path / "catalogue.sqlite3"
    database = open_database(path)
    now = datetime.now(UTC)
    add_offer(database, "1", "14990", now - timedelta(hours=2), source="mohito")
    add_offer(database, "2", "9990", now - timedelta(hours=3), source="mohito")
    add_offer(database, "3", "19990", now - timedelta(hours=2), source="reserved")
    add_offer(database, "4", "4990", now - timedelta(hours=30), source="reserved")  # too old
    add_offer(
        database,
        "5",
        "5990",
        now - timedelta(hours=1),
        source="sinsay",
        availability="out_of_stock",
    )
    add_offer(database, "6", "7990", now - timedelta(hours=1), source="cropp")  # not approved

    with ApiRequester(path, policies(tmp_path)) as api:
        response = api.get("/api/v1/shops")
        offer = api.get("/api/v1/offers/3").json()

    assert response.status_code == 200
    assert response.json()["shops"] == [
        {"key": "mohito", "name": "Mohito", "offers": 2},
        {"key": "reserved", "name": "Reserved", "offers": 1},
    ]
    assert offer["source_key"] == "reserved" and offer["source_name"] == "Reserved"
