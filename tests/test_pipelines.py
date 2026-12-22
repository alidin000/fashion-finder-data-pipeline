"""The clothes and deals pipelines split the scheduled shops between them."""

from __future__ import annotations

import pytest

from fashion_finder_data import collection
from fashion_finder_data.cli import main
from fashion_finder_data.sources import (
    DEFAULT_COLLECT_SOURCES,
    PIPELINES,
    default_sources,
    pipeline_of,
)


def test_each_scheduled_shop_runs_in_exactly_one_pipeline():
    shares = {
        pipeline: {source.key for source in default_sources(pipeline)} for pipeline in PIPELINES
    }
    assert shares["clothes"] and shares["deals"]
    assert not shares["clothes"] & shares["deals"]
    assert shares["clothes"] | shares["deals"] == set(DEFAULT_COLLECT_SOURCES)
    assert {source.key for source in default_sources()} == set(DEFAULT_COLLECT_SOURCES)


def test_clothing_shops_go_to_clothes_and_marketplaces_to_deals():
    # Reserved sells clothing only; eMAG is a marketplace (mixed), IKEA sells home goods.
    assert pipeline_of(DEFAULT_COLLECT_SOURCES["reserved"]) == "clothes"
    assert pipeline_of(DEFAULT_COLLECT_SOURCES["emag"]) == "deals"
    assert pipeline_of(DEFAULT_COLLECT_SOURCES["ikea"]) == "deals"


@pytest.mark.parametrize("pipeline", PIPELINES)
def test_refresh_with_a_pipeline_checks_only_that_pipelines_shops(pipeline, monkeypatch, tmp_path):
    seen: list[str] = []

    def fake_refresh(args, backend, selected):
        seen.extend(source.key for source in selected)
        return {"sources": {}}

    monkeypatch.delenv("FASHION_FINDER_API_URL", raising=False)
    monkeypatch.setattr(collection, "run_refresh", fake_refresh)
    monkeypatch.setattr(collection, "publish", lambda report, title: None)
    assert main(["--data-dir", str(tmp_path), "refresh", "--pipeline", pipeline]) == 0
    assert seen == [source.key for source in default_sources(pipeline)]


def test_an_unknown_pipeline_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        main(["--data-dir", str(tmp_path), "collect", "all", "--pipeline", "toys"])
