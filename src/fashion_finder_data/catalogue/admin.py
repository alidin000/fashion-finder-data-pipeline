from django.contrib import admin

from .models import CollectionRun, PriceObservation, Retailer, RetailerOffer, ShopCheck


@admin.register(Retailer)
class RetailerAdmin(admin.ModelAdmin):
    list_display = ("source_key", "market_code", "name", "enabled")
    list_filter = ("market_code", "enabled")
    search_fields = ("source_key", "name")
    readonly_fields = ("source_key", "market_code", "name", "enabled")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(RetailerOffer)
class RetailerOfferAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "retailer",
        "price_amount",
        "currency",
        "availability_status",
        "last_seen_at",
    )
    list_filter = ("retailer", "status", "availability_status", "category")
    search_fields = ("title", "source_product_id", "canonical_url")
    readonly_fields = tuple(field.name for field in RetailerOffer._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PriceObservation)
class PriceObservationAdmin(admin.ModelAdmin):
    list_display = ("offer", "price_amount", "currency", "observed_at")
    readonly_fields = tuple(field.name for field in PriceObservation._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CollectionRun)
class CollectionRunAdmin(admin.ModelAdmin):
    list_display = ("run_id", "source_key", "status", "started_at", "records_valid")
    list_filter = ("source_key", "status")
    readonly_fields = tuple(field.name for field in CollectionRun._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ShopCheck)
class ShopCheckAdmin(admin.ModelAdmin):
    """Read-only history behind the Shop health page (newest 30 checks per shop)."""

    list_display = (
        "finished_at",
        "source_key",
        "pipeline",
        "command",
        "outcome",
        "records_discovered",
        "records_saved",
        "stop_reason",
    )
    list_filter = ("outcome", "pipeline", "command")
    search_fields = ("source_key", "run_id", "stop_reason", "error_summary")
    date_hierarchy = "finished_at"
    readonly_fields = tuple(field.name for field in ShopCheck._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
