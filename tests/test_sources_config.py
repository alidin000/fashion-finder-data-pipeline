"""Source definitions are validated config; new shops stay opt-in and unapproved."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fashion_finder_data.source_policy import load_policies
from fashion_finder_data.sources import (
    CRAWL_SOURCES,
    DEFAULT_COLLECT_SOURCES,
    SOURCES,
    contact_url,
    load_definitions,
    user_agent,
)

EXAMPLE_POLICIES = Path(__file__).parents[1] / "config" / "source-policies.example.json"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "sources.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_collect_all_runs_reviewed_and_best_effort_shops_only() -> None:
    assert {"reserved", "sinsay", "mohito", "house", "cropp"} <= set(DEFAULT_COLLECT_SOURCES)
    assert {"sportano", "ecipo", "modivo"} <= set(DEFAULT_COLLECT_SOURCES)
    for key, source in DEFAULT_COLLECT_SOURCES.items():
        assert source.status in {"reviewed", "auto"}, key
    # Shops that block the crawler stay listed for a later look but are not crawled
    # (owner decision, 2026-12-22); a shop that answers stays in, even if it yields little.
    blocking = {"zara", "hm", "pullandbear", "answear"}
    assert blocking <= set(SOURCES)
    assert all(SOURCES[key].status == "blocked" for key in blocking)
    assert not blocking & set(DEFAULT_COLLECT_SOURCES)
    assert "aboutyou" in DEFAULT_COLLECT_SOURCES
    assert set(CRAWL_SOURCES) >= set(DEFAULT_COLLECT_SOURCES)
    assert SOURCES["demo"].crawl_enabled is False


def test_every_new_source_has_a_pending_policy() -> None:
    policies = load_policies(EXAMPLE_POLICIES)
    for key in ("sportano", "ecipo", "modivo"):
        policy = policies[(key, "HU")]
        assert policy.approval_status == "pending"
        assert not (policy.allow_public_listing or policy.allow_image_processing)


def test_a_shop_with_structured_data_is_configuration_only(tmp_path) -> None:
    sources = load_definitions(
        write(
            tmp_path,
            """
[sources.exampleshop]
name = "Example"
host = "example-shop.hu"
status = "candidate"
market_paths = ["/"]
product_pattern = '^https://example-shop\\.hu/termek/'
sitemaps = ["https://example-shop.hu/sitemap.xml"]
sitemap_follow = "product"
extraction = { type_aliases = { "Termék" = "Product" }, title_suffix = '\\s*-\\s*Example$' }
refresh = { interval_hours = 24 }
""",
        )
    )
    shop = sources["exampleshop"]
    assert shop.crawl_enabled and not shop.collect_by_default
    assert shop.interval_hours == 24 and shop.refresh_strategy == "product"


@pytest.mark.parametrize(
    ("snippet", "message"),
    [
        ('host = "shop.hu"\nwhatever = 1', "unknown fields"),
        ('host = "shop.hu"\ncategory_url = "http://shop.hu/hu/c"', "https"),
        ('host = "shop.hu"\nsitemaps = ["https://evil.example/sitemap.xml"]', "own domain"),
        ('host = "shop.hu"\nmax_concurrency = 10', "max_concurrency"),
        ('host = "shop.hu"\nrefresh = { interval_hours = 0.1 }', "interval"),
        ('host = "shop.hu"\nproduct_pattern = "(["', "unterminated"),
        (
            'host = "shop.hu"\nextraction = { regular_price = [{ regular = "old" }] }',
            "one script_id, script_pattern or attribute",
        ),
        (
            'host = "shop.hu"\nextraction = { regular_price = [{ script_id = "a", old = "x" }] }',
            "regular_price entries take",
        ),
        (
            (
                'host = "shop.hu"\n'
                'extraction = { regular_price = [{ script_id = "a", regular = "b", decode = "xml" }] }'
            ),
            "decode",
        ),
        (
            (
                'host = "shop.hu"\n'
                'extraction = { regular_price = [{ script_id = "a", regular = "b", minor_units = 9 }] }'
            ),
            "minor_units",
        ),
        (
            (
                'host = "shop.hu"\nextraction = { regular_price = '
                '[{ script_id = "a", regular = "b", sku_attribute = "data-pid" }] }'
            ),
            "sku_attribute needs an attribute",
        ),
        (
            (
                'host = "shop.hu"\nextraction = { regular_price = '
                '[{ script_id = "a", regular = "b", when = true }] }'
            ),
            "when must be a path",
        ),
        (
            (
                'host = "shop.hu"\nextraction = { regular_price = '
                '[{ attribute = "x] | //y[@z", regular = "" }] }'
            ),
            "HTML attribute name",
        ),
    ],
)
def test_invalid_definitions_fail_loudly(tmp_path, snippet, message) -> None:
    with pytest.raises(Exception, match=message):
        load_definitions(write(tmp_path, f"[sources.shop]\n{snippet}\n"))


def test_user_agent_is_honest_and_contact_url_is_validated(monkeypatch) -> None:
    monkeypatch.setenv("FASHION_FINDER_CONTACT_URL", "https://fashion-finder.example/bot")
    assert user_agent() == "FashionFinderBot/0.1.0 (+https://fashion-finder.example/bot)"
    assert contact_url("mailto:owner@example.org") == "mailto:owner@example.org"
    for bad in ("http://plain.example", "javascript:alert(1)", "https://x.example/a (b)"):
        with pytest.raises(ValueError):
            user_agent(bad)
    assert json.loads(EXAMPLE_POLICIES.read_text())  # still valid JSON
