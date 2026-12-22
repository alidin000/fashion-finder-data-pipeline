"""Django's managed schema matches the existing SQLite catalogue tables."""

from django.db import models


class Retailer(models.Model):
    source_key = models.CharField(max_length=255)
    market_code = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    enabled = models.BooleanField(default=True)

    class Meta:
        db_table = "retailer"
        constraints = (
            models.UniqueConstraint(
                fields=["source_key", "market_code"], name="retailer_source_market"
            ),
        )

    def __str__(self):
        return f"{self.source_key} ({self.market_code})"


class RetailerOffer(models.Model):
    retailer = models.ForeignKey(Retailer, on_delete=models.PROTECT, db_column="retailer_id")
    source_product_id = models.CharField(max_length=255, null=True, blank=True)
    source_url = models.TextField()
    canonical_url = models.TextField()
    title = models.TextField()
    brand = models.CharField(max_length=255, null=True, blank=True)
    category = models.CharField(max_length=255, null=True, blank=True)
    source_category = models.CharField(max_length=255, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    price_amount = models.CharField(max_length=255, null=True, blank=True)
    currency = models.CharField(max_length=255, null=True, blank=True)
    original_price_amount = models.CharField(max_length=255, null=True, blank=True)
    image_urls = models.TextField()
    colour_names = models.TextField()
    size_options = models.TextField()
    availability_status = models.CharField(max_length=255)
    source_fetched_at = models.CharField(max_length=255)
    created_at = models.CharField(max_length=255)
    updated_at = models.CharField(max_length=255)
    last_seen_at = models.CharField(max_length=255)
    status = models.CharField(max_length=255, default="active")
    # Refresh scheduling (migration 0004). Discovery finds offers; refresh re-checks
    # them from `refresh_url` (or `source_url`) when `next_refresh_at` is due.
    last_checked_at = models.DateTimeField(null=True, blank=True)
    next_refresh_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_error = models.CharField(max_length=255, null=True, blank=True)
    failure_count = models.PositiveIntegerField(default=0)
    gone_checks = models.PositiveIntegerField(default=0)
    missing_since = models.DateTimeField(null=True, blank=True)
    refresh_url = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "retailer_offer"
        constraints = (
            models.UniqueConstraint(
                fields=["retailer", "source_product_id"], name="offer_retailer_product"
            ),
            models.UniqueConstraint(
                fields=["retailer", "canonical_url"], name="offer_retailer_url"
            ),
        )
        indexes = (
            models.Index(
                fields=["retailer", "status", "currency", "category"],
                name="offer_public_filter_idx",
            ),
            models.Index(fields=["retailer", "next_refresh_at"], name="offer_refresh_due_idx"),
        )

    def __str__(self):
        return self.title


class OfferSearch(models.Model):
    """What an offer's text says, worked out once for the search (``prepared``).

    The searchable words, who the offer is for and what kind of item its words name
    depend only on its text and on the reading rules. A SQLite trigger deletes the row
    when the text changes, and ``rules`` names the rules it was read with, so a stale
    row is never used. It is part of the public snapshot, so a woken instance does not
    have to read every offer's text again.
    """

    offer_id = models.IntegerField(primary_key=True)
    rules = models.CharField(max_length=16)
    # Folded words of text_match.SEARCH_FIELDS, space separated, and where each field ends.
    words = models.TextField()
    bounds = models.CharField(max_length=64)
    genders = models.CharField(max_length=64)
    unisex = models.BooleanField()
    # departments.department_for(row, "mixed"): used for marketplaces only.
    kind = models.CharField(max_length=16)

    class Meta:
        db_table = "offer_search"


class OfferChange(models.Model):
    """One changed offer, logged by SQLite triggers (migration 0006).

    The search keeps the catalogue in memory and reads only the offers logged after the
    last change it saw. Every writer is covered, the ingest API, live re-checks and the
    command line alike, because the database itself writes the log.
    """

    seq = models.AutoField(primary_key=True)
    offer_id = models.IntegerField()

    class Meta:
        db_table = "offer_change"


class PriceObservation(models.Model):
    offer = models.ForeignKey(RetailerOffer, on_delete=models.PROTECT, db_column="offer_id")
    price_amount = models.CharField(max_length=255)
    currency = models.CharField(max_length=255)
    observed_at = models.CharField(max_length=255)
    source_fetched_at = models.CharField(max_length=255)

    class Meta:
        db_table = "price_observation"


class CollectionRun(models.Model):
    run_id = models.CharField(max_length=255, primary_key=True)
    source_key = models.CharField(max_length=255)
    market_code = models.CharField(max_length=255)
    started_at = models.CharField(max_length=255)
    finished_at = models.CharField(max_length=255)
    status = models.CharField(max_length=255)
    records_discovered = models.IntegerField()
    records_parsed = models.IntegerField()
    records_seen = models.IntegerField()
    records_valid = models.IntegerField()
    records_rejected = models.IntegerField()
    records_upserted = models.IntegerField()
    records_deduplicated = models.IntegerField()
    error_summary = models.TextField()
    completeness = models.TextField()
    adapter_version = models.CharField(max_length=255)

    class Meta:
        db_table = "collection_run"


class DailyMetric(models.Model):
    day = models.DateField()
    event_type = models.CharField(max_length=20)
    source_key = models.CharField(max_length=32, default="")
    search_type = models.CharField(max_length=10)
    filtered = models.BooleanField(default=False)
    result_bucket = models.CharField(max_length=10, default="")
    error_code = models.CharField(max_length=20, default="")
    count = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "daily_metric"
        constraints = (
            models.UniqueConstraint(
                fields=[
                    "day",
                    "event_type",
                    "source_key",
                    "search_type",
                    "filtered",
                    "result_bucket",
                    "error_code",
                ],
                name="daily_metric_dimensions",
            ),
        )


class ShopCheck(models.Model):
    """One shop in one crawl run: how it answered and what it saved (``shop_checks``).

    The CLI sends a row for every selected shop, also for shops that saved nothing, so
    the admin's Shop health page can show which shops changed or can no longer be read.
    The table is part of the public snapshot: it holds counts and reasons, never secrets.
    """

    PIPELINES = (("clothes", "Clothes"), ("deals", "Deals"))
    COMMANDS = (("discover", "Discover"), ("refresh", "Refresh"))
    OUTCOMES = (
        ("ok", "OK"),
        ("partial", "Partial"),
        ("blocked", "Blocked"),
        ("failed", "Failed"),
        ("empty", "Empty"),
    )

    pipeline = models.CharField(max_length=16, choices=PIPELINES)
    command = models.CharField(max_length=16, choices=COMMANDS)
    run_id = models.CharField(max_length=64)
    source_key = models.CharField(max_length=32)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField()
    outcome = models.CharField(max_length=16, choices=OUTCOMES)
    records_discovered = models.PositiveIntegerField(default=0)
    records_saved = models.PositiveIntegerField(default=0)
    # HTTP status code (as text) -> responses, e.g. {"200": 41, "403": 3}.
    status_counts = models.JSONField(default=dict, blank=True)
    stop_reason = models.CharField(max_length=200, blank=True, default="")
    error_summary = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "shop_check"
        ordering = ("-finished_at", "-id")
        constraints = (
            models.UniqueConstraint(
                fields=["run_id", "command", "source_key"], name="shop_check_run_shop"
            ),
        )
        indexes = (
            models.Index(fields=["source_key", "finished_at"], name="shop_check_shop_time_idx"),
        )

    def __str__(self):
        return f"{self.source_key} {self.command} {self.outcome} ({self.run_id})"
