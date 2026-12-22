# Additive: one row per shop per crawl run for the admin's Shop health page.
# ruff: noqa: RUF012

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalogue", "0004_offer_refresh_schedule"),
    ]

    operations = [
        migrations.CreateModel(
            name="ShopCheck",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "pipeline",
                    models.CharField(
                        choices=[("clothes", "Clothes"), ("deals", "Deals")],
                        max_length=16,
                    ),
                ),
                (
                    "command",
                    models.CharField(
                        choices=[("discover", "Discover"), ("refresh", "Refresh")],
                        max_length=16,
                    ),
                ),
                ("run_id", models.CharField(max_length=64)),
                ("source_key", models.CharField(max_length=32)),
                ("started_at", models.DateTimeField()),
                ("finished_at", models.DateTimeField()),
                (
                    "outcome",
                    models.CharField(
                        choices=[
                            ("ok", "OK"),
                            ("partial", "Partial"),
                            ("blocked", "Blocked"),
                            ("failed", "Failed"),
                            ("empty", "Empty"),
                        ],
                        max_length=16,
                    ),
                ),
                ("records_discovered", models.PositiveIntegerField(default=0)),
                ("records_saved", models.PositiveIntegerField(default=0)),
                ("status_counts", models.JSONField(blank=True, default=dict)),
                (
                    "stop_reason",
                    models.CharField(blank=True, default="", max_length=200),
                ),
                (
                    "error_summary",
                    models.CharField(blank=True, default="", max_length=300),
                ),
            ],
            options={
                "db_table": "shop_check",
                "ordering": ("-finished_at", "-id"),
                "indexes": [
                    models.Index(
                        fields=["source_key", "finished_at"],
                        name="shop_check_shop_time_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("run_id", "command", "source_key"),
                        name="shop_check_run_shop",
                    )
                ],
            },
        ),
    ]
