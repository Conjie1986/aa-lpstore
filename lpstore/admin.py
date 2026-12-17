from django.contrib import admin

from .models import EveType, LpCorporation, LpOfferValuation, MarketStat


@admin.register(LpCorporation)
class LpCorporationAdmin(admin.ModelAdmin):
    list_display = ("name", "corporation_id", "faction_id", "offer_count", "offers_updated_at")
    search_fields = ("name",)


@admin.register(EveType)
class EveTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "type_id", "category_id", "market_group_id")
    search_fields = ("name",)


@admin.register(MarketStat)
class MarketStatAdmin(admin.ModelAdmin):
    list_display = ("type_id", "sell_min", "buy_max", "volume_7d", "orders_updated_at", "history_updated_at")


@admin.register(LpOfferValuation)
class LpOfferValuationAdmin(admin.ModelAdmin):
    list_display = ("item_name", "corporation_name", "lp_cost", "isk_per_lp_buy", "isk_per_lp_sell", "volume_7d")
    list_filter = ("corporation_name", "is_blueprint", "on_market")
    search_fields = ("item_name", "corporation_name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
