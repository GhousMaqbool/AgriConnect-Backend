from django.contrib import admin

from .models import Commodity, Mandi, MarketPrice


@admin.register(Commodity)
class CommodityAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "code",
        "name",
        "local_name",
        "amis_commodity_id",
        "is_active",
        "updated_at",
    )

    list_filter = (
        "is_active",
    )

    search_fields = (
        "code",
        "name",
        "local_name",
    )

    ordering = (
        "name",
    )


@admin.register(Mandi)
class MandiAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "district",
        "province",
        "is_active",
    )

    list_filter = (
        "province",
        "is_active",
    )

    search_fields = (
        "name",
        "district",
        "province",
    )

    ordering = (
        "name",
    )


@admin.register(MarketPrice)
class MarketPriceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "commodity",
        "mandi",
        "price_date",
        "minimum_price",
        "maximum_price",
        "average_price",
        "arrival_quantity",
        "source",
        "scraped_at",
    )

    list_filter = (
        "commodity",
        "source",
        "price_date",
        "mandi__province",
    )

    search_fields = (
        "commodity__name",
        "commodity__code",
        "mandi__name",
        "mandi__district",
    )

    date_hierarchy = "price_date"

    ordering = (
        "-price_date",
        "commodity__name",
        "mandi__name",
    )

    readonly_fields = (
        "scraped_at",
        "raw_data",
    )