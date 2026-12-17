from django.db import models

BLUEPRINT_CATEGORY_ID = 9


class General(models.Model):
    """Holds the app permission only. No table is created."""

    class Meta:
        managed = False
        default_permissions = ()
        permissions = (("basic_access", "Can access the LP Store Analyzer"),)


class EveGroup(models.Model):
    group_id = models.PositiveIntegerField(primary_key=True)
    name = models.CharField(max_length=255, default="")
    category_id = models.PositiveIntegerField(null=True, blank=True)

    def __str__(self):
        return self.name or str(self.group_id)


class EveType(models.Model):
    """Cached subset of /universe/types/{type_id}."""

    type_id = models.PositiveIntegerField(primary_key=True)
    name = models.CharField(max_length=255, db_index=True)
    group_id = models.PositiveIntegerField(null=True, blank=True)
    category_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    # Only present for types that can be traded on the market.
    market_group_id = models.PositiveIntegerField(null=True, blank=True)
    published = models.BooleanField(default=True)
    packaged_volume = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    @property
    def is_blueprint(self) -> bool:
        return self.category_id == BLUEPRINT_CATEGORY_ID

    @property
    def on_market(self) -> bool:
        return self.market_group_id is not None


class LpCorporation(models.Model):
    """An NPC corporation that has an LP store."""

    corporation_id = models.PositiveIntegerField(primary_key=True)
    name = models.CharField(max_length=255, default="")
    faction_id = models.PositiveIntegerField(null=True, blank=True)
    offer_count = models.PositiveIntegerField(default=0)
    offers_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name or str(self.corporation_id)


class LpOffer(models.Model):
    corporation = models.ForeignKey(LpCorporation, on_delete=models.CASCADE, related_name="offers")
    offer_id = models.BigIntegerField()
    type_id = models.PositiveIntegerField(db_index=True)
    quantity = models.BigIntegerField()
    lp_cost = models.BigIntegerField()
    isk_cost = models.BigIntegerField()
    ak_cost = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["corporation", "offer_id"], name="lpstore_unique_corp_offer"),
        ]

    def __str__(self):
        return f"{self.corporation_id}:{self.offer_id}"


class LpOfferRequiredItem(models.Model):
    offer = models.ForeignKey(LpOffer, on_delete=models.CASCADE, related_name="required_items")
    type_id = models.PositiveIntegerField(db_index=True)
    quantity = models.BigIntegerField()

    def __str__(self):
        return f"{self.quantity}x {self.type_id}"


class MarketStat(models.Model):
    """Jita order book snapshot plus the regional volume over the history window."""

    type_id = models.PositiveIntegerField(primary_key=True)

    sell_min = models.FloatField(null=True, blank=True)
    sell_volume = models.BigIntegerField(default=0)
    buy_max = models.FloatField(null=True, blank=True)
    buy_volume = models.BigIntegerField(default=0)
    orders_updated_at = models.DateTimeField(null=True, blank=True)

    volume_7d = models.BigIntegerField(null=True, blank=True)
    isk_volume_7d = models.FloatField(null=True, blank=True)
    avg_price_7d = models.FloatField(null=True, blank=True)
    trade_days_7d = models.PositiveSmallIntegerField(null=True, blank=True)
    history_updated_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return str(self.type_id)


class LpOfferValuation(models.Model):
    """Pre-computed profit figures for one offer, rebuilt after each market refresh."""

    offer = models.OneToOneField(LpOffer, on_delete=models.CASCADE, primary_key=True, related_name="valuation")
    corporation_id = models.PositiveIntegerField(db_index=True)
    corporation_name = models.CharField(max_length=255)
    type_id = models.PositiveIntegerField()
    item_name = models.CharField(max_length=255, db_index=True)
    quantity = models.BigIntegerField()
    lp_cost = models.BigIntegerField()
    isk_cost = models.BigIntegerField()

    is_blueprint = models.BooleanField(default=False)
    on_market = models.BooleanField(default=True)
    missing_prices = models.BooleanField(default=False)

    required_items_cost = models.FloatField(null=True, blank=True)
    product_sell_min = models.FloatField(null=True, blank=True)
    product_buy_max = models.FloatField(null=True, blank=True)

    # Net revenue after fees; "sell" = list a Jita sell order, "buy" = dump into Jita buy orders.
    revenue_sell = models.FloatField(null=True, blank=True)
    revenue_buy = models.FloatField(null=True, blank=True)
    profit_sell = models.FloatField(null=True, blank=True)
    profit_buy = models.FloatField(null=True, blank=True)
    isk_per_lp_sell = models.FloatField(null=True, blank=True, db_index=True)
    isk_per_lp_buy = models.FloatField(null=True, blank=True, db_index=True)

    volume_7d = models.BigIntegerField(null=True, blank=True, db_index=True)
    isk_volume_7d = models.FloatField(null=True, blank=True)
    avg_daily_volume = models.FloatField(null=True, blank=True)
    days_to_sell = models.FloatField(null=True, blank=True)

    computed_at = models.DateTimeField()

    def __str__(self):
        return f"{self.corporation_name}: {self.quantity}x {self.item_name}"
