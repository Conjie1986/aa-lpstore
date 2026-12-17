from django import forms
from django.contrib.auth.decorators import login_required, permission_required
from django.db.models import F, Max, Q
from django.shortcuts import get_object_or_404, render

from . import app_settings
from .models import EveType, LpCorporation, LpOffer, LpOfferValuation, MarketStat

PERMISSION = "lpstore.basic_access"


class OfferFilterForm(forms.Form):
    BASIS_CHOICES = (
        ("buy", "Sell into Jita buy orders (instant)"),
        ("sell", "List as Jita sell order (patient)"),
    )
    LIMIT_CHOICES = ((100, "100"), (250, "250"), (500, "500"), (1000, "1000"), (2000, "2000"))

    corporation = forms.ModelChoiceField(
        queryset=LpCorporation.objects.all(), required=False, empty_label="All LP stores"
    )
    q = forms.CharField(required=False, label="Item name")
    basis = forms.ChoiceField(choices=BASIS_CHOICES, required=False, initial="buy", label="Rank by")
    min_volume = forms.IntegerField(required=False, min_value=0, label="Min. 7-day volume")
    max_days = forms.FloatField(required=False, min_value=0, label="Max. days to sell one redemption")
    min_isk_per_lp = forms.FloatField(required=False, label="Min. ISK/LP")
    include_blueprints = forms.BooleanField(required=False, label="Include blueprint copies")
    include_unpriced = forms.BooleanField(required=False, label="Include offers without prices")
    limit = forms.TypedChoiceField(choices=LIMIT_CHOICES, coerce=int, required=False, initial=500)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            css = "form-check-input" if isinstance(field, forms.BooleanField) else "form-control form-control-sm"
            if isinstance(field.widget, forms.Select):
                css = "form-select form-select-sm"
            field.widget.attrs["class"] = css


def _apply_filters(qs, data):
    basis = data.get("basis") or "buy"
    metric = f"isk_per_lp_{basis}"
    if data.get("corporation"):
        qs = qs.filter(corporation_id=data["corporation"].corporation_id)
    if data.get("q"):
        qs = qs.filter(item_name__icontains=data["q"])
    if data.get("min_volume"):
        qs = qs.filter(volume_7d__gte=data["min_volume"])
    if data.get("max_days") is not None:
        qs = qs.filter(days_to_sell__lte=data["max_days"])
    if data.get("min_isk_per_lp") is not None:
        qs = qs.filter(**{f"{metric}__gte": data["min_isk_per_lp"]})
    if not data.get("include_blueprints"):
        qs = qs.filter(is_blueprint=False)
    if not data.get("include_unpriced"):
        qs = qs.filter(**{f"{metric}__isnull": False})
    return qs, metric


def _freshness():
    return {
        "offers": LpCorporation.objects.aggregate(t=Max("offers_updated_at"))["t"],
        "orders": MarketStat.objects.aggregate(t=Max("orders_updated_at"))["t"],
        "history": MarketStat.objects.aggregate(t=Max("history_updated_at"))["t"],
        "valuations": LpOfferValuation.objects.aggregate(t=Max("computed_at"))["t"],
    }


def _fee_context():
    return {
        "sales_tax_pct": app_settings.LPSTORE_SALES_TAX * 100,
        "broker_fee_pct": app_settings.LPSTORE_BROKER_FEE * 100,
        "required_basis": app_settings.LPSTORE_REQUIRED_ITEMS_PRICE,
        "history_days": app_settings.LPSTORE_HISTORY_DAYS,
    }


@login_required
@permission_required(PERMISSION)
def index(request):
    form = OfferFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {"basis": "buy"}
    qs, metric = _apply_filters(LpOfferValuation.objects.all(), data)
    limit = min(data.get("limit") or 500, app_settings.LPSTORE_MAX_ROWS)
    total = qs.count()
    rows = list(qs.order_by(F(metric).desc(nulls_last=True), "lp_cost")[:limit])
    context = {
        "form": form,
        "rows": rows,
        "total": total,
        "limit": limit,
        "basis": data.get("basis") or "buy",
        "freshness": _freshness(),
        **_fee_context(),
    }
    return render(request, "lpstore/index.html", context)


@login_required
@permission_required(PERMISSION)
def stores(request):
    """Best offer per LP store, for choosing which corporation to earn LP with."""
    try:
        min_volume = max(0, int(request.GET.get("min_volume", 10)))
    except ValueError:
        min_volume = 10
    try:
        max_days = float(request.GET.get("max_days", 3))
    except ValueError:
        max_days = 3.0

    eligible = LpOfferValuation.objects.filter(is_blueprint=False, volume_7d__gte=min_volume)
    if max_days > 0:
        eligible = eligible.filter(days_to_sell__lte=max_days)

    best = {}
    for basis in ("buy", "sell"):
        metric = f"isk_per_lp_{basis}"
        for row in eligible.filter(**{f"{metric}__isnull": False}).order_by("corporation_id", F(metric).desc()):
            entry = best.setdefault(row.corporation_id, {"corporation_id": row.corporation_id, "name": row.corporation_name})
            if basis not in entry:
                entry[basis] = row
    counts = dict(LpCorporation.objects.values_list("corporation_id", "offer_count"))
    rows = []
    for entry in best.values():
        entry["offer_count"] = counts.get(entry["corporation_id"], 0)
        rows.append(entry)
    rows.sort(key=lambda e: (e["buy"].isk_per_lp_buy if e.get("buy") else float("-inf")), reverse=True)

    context = {
        "rows": rows,
        "min_volume": min_volume,
        "max_days": max_days,
        "store_count": LpCorporation.objects.count(),
        "freshness": _freshness(),
        **_fee_context(),
    }
    return render(request, "lpstore/stores.html", context)


@login_required
@permission_required(PERMISSION)
def offer_detail(request, offer_pk):
    offer = get_object_or_404(LpOffer.objects.select_related("corporation"), pk=offer_pk)
    valuation = LpOfferValuation.objects.filter(offer=offer).first()
    items = list(offer.required_items.all())
    type_ids = [offer.type_id] + [i.type_id for i in items]
    names = dict(EveType.objects.filter(type_id__in=type_ids).values_list("type_id", "name"))
    stats = {s.type_id: s for s in MarketStat.objects.filter(type_id__in=type_ids)}
    basis = app_settings.LPSTORE_REQUIRED_ITEMS_PRICE

    required = []
    for item in items:
        stat = stats.get(item.type_id)
        unit = None
        if stat:
            unit = stat.sell_min if basis == "sell" else stat.buy_max
        required.append(
            {
                "type_id": item.type_id,
                "name": names.get(item.type_id, item.type_id),
                "quantity": item.quantity,
                "stat": stat,
                "unit": unit,
                "line": unit * item.quantity if unit is not None else None,
            }
        )

    other_stores = (
        LpOfferValuation.objects.filter(type_id=offer.type_id)
        .exclude(offer=offer)
        .filter(Q(isk_per_lp_buy__isnull=False) | Q(isk_per_lp_sell__isnull=False))
        .order_by(F("isk_per_lp_buy").desc(nulls_last=True))[:15]
    )
    context = {
        "offer": offer,
        "valuation": valuation,
        "product_name": names.get(offer.type_id, offer.type_id),
        "product_stat": stats.get(offer.type_id),
        "required": required,
        "other_stores": other_stores,
        **_fee_context(),
    }
    return render(request, "lpstore/offer.html", context)
