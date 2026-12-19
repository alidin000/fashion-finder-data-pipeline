"""Open mode switches the publication gate off for every source, and only while it is set."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fashion_finder_data.public_catalogue import search_public_catalogue
from fashion_finder_data.schema import RetailerOffer, utc_now
from fashion_finder_data.source_policy import POLICY_MODE_ENV, load_policies
from fashion_finder_data.storage import open_database, upsert_offer

HOSTED_POLICY = Path(__file__).resolve().parents[1] / "config/source-policies.render-listing.json"


def _search(database) -> list[str]:
    items = search_public_catalogue(database, load_policies(HOSTED_POLICY), query="dzseki")
    return [item["title"] for item in items["items"]]


def test_open_mode_lists_a_shop_the_policy_file_does_not_name(tmp_path, monkeypatch) -> None:
    database = open_database(tmp_path / "fashion_finder.sqlite")
    url = "https://sportano.hu/p/teli-dzseki-123"
    upsert_offer(
        database,
        RetailerOffer(
            source_key="sportano",
            source_url=url,
            canonical_url=url,
            source_product_id="123",
            title="Téli dzseki",
            price_amount=Decimal(29055),
            currency="HUF",
            image_urls=["https://sportano.hu/img/123.jpg"],
            availability_status="in_stock",
            source_fetched_at=utc_now(),
        ),
    )

    monkeypatch.delenv(POLICY_MODE_ENV, raising=False)
    assert _search(database) == []  # the hosted file names only the five LPP shops

    monkeypatch.setenv(POLICY_MODE_ENV, "open")
    assert _search(database) == ["Téli dzseki"]

    monkeypatch.setenv(POLICY_MODE_ENV, "")
    assert _search(database) == []  # unsetting the switch restores the gate
