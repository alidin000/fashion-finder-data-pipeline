# Additive: the search's prepared text facts, and a change log SQLite keeps itself.
# ruff: noqa: RUF012

from django.db import migrations, models

# Columns the search reads. A change to any of them logs the offer in offer_change, so
# the in-memory catalogue (fashion_finder_data.prepared) reads it again. Bookkeeping
# columns such as last_seen_at or next_refresh_at change on every crawl and are left out.
SEARCHED = (
    "retailer_id",
    "source_product_id",
    "source_url",
    "title",
    "brand",
    "category",
    "source_category",
    "description",
    "price_amount",
    "currency",
    "original_price_amount",
    "image_urls",
    "colour_names",
    "size_options",
    "availability_status",
    "source_fetched_at",
    "status",
)
# Columns the stored text facts (offer_search) are read from.
TEXT = (
    "title",
    "brand",
    "description",
    "category",
    "source_category",
    "colour_names",
    "source_url",
)


def _changed(columns: tuple[str, ...]) -> str:
    return " OR ".join(f"OLD.{column} IS NOT NEW.{column}" for column in columns)


TRIGGERS = [
    """
    CREATE TRIGGER offer_change_insert AFTER INSERT ON retailer_offer
    BEGIN
        INSERT INTO offer_change (offer_id) VALUES (NEW.id);
    END
    """,
    f"""
    CREATE TRIGGER offer_change_update AFTER UPDATE ON retailer_offer
    WHEN {_changed(SEARCHED)}
    BEGIN
        INSERT INTO offer_change (offer_id) VALUES (NEW.id);
    END
    """,
    f"""
    CREATE TRIGGER offer_search_stale AFTER UPDATE ON retailer_offer
    WHEN {_changed(TEXT)}
    BEGIN
        DELETE FROM offer_search WHERE offer_id = NEW.id;
    END
    """,
    """
    CREATE TRIGGER offer_change_delete AFTER DELETE ON retailer_offer
    BEGIN
        INSERT INTO offer_change (offer_id) VALUES (OLD.id);
        DELETE FROM offer_search WHERE offer_id = OLD.id;
    END
    """,
    # A new price reading can make a tracked price drop (deals.tracked_drops).
    """
    CREATE TRIGGER offer_change_price AFTER INSERT ON price_observation
    BEGIN
        INSERT INTO offer_change (offer_id) VALUES (NEW.offer_id);
    END
    """,
    """
    CREATE TRIGGER offer_change_retailer AFTER UPDATE ON retailer
    WHEN OLD.source_key IS NOT NEW.source_key OR OLD.market_code IS NOT NEW.market_code
    BEGIN
        INSERT INTO offer_change (offer_id)
        SELECT id FROM retailer_offer WHERE retailer_id = NEW.id;
    END
    """,
]
NAMES = (
    "offer_change_insert",
    "offer_change_update",
    "offer_search_stale",
    "offer_change_delete",
    "offer_change_price",
    "offer_change_retailer",
)


class Migration(migrations.Migration):
    dependencies = [
        ("catalogue", "0005_shop_check_history"),
    ]

    operations = [
        migrations.CreateModel(
            name="OfferChange",
            fields=[
                ("seq", models.AutoField(primary_key=True, serialize=False)),
                ("offer_id", models.IntegerField()),
            ],
            options={
                "db_table": "offer_change",
            },
        ),
        migrations.CreateModel(
            name="OfferSearch",
            fields=[
                ("offer_id", models.IntegerField(primary_key=True, serialize=False)),
                ("rules", models.CharField(max_length=16)),
                ("words", models.TextField()),
                ("bounds", models.CharField(max_length=64)),
                ("genders", models.CharField(max_length=64)),
                ("unisex", models.BooleanField()),
                ("kind", models.CharField(max_length=16)),
            ],
            options={
                "db_table": "offer_search",
            },
        ),
        migrations.RunSQL(
            sql=TRIGGERS,
            reverse_sql=[f"DROP TRIGGER IF EXISTS {name}" for name in NAMES],
        ),
    ]
