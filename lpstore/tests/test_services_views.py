from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse

from lpstore import app_settings, services
from lpstore.models import EveType, LpCorporation, LpOffer, LpOfferValuation, MarketStat

JITA = app_settings.LPSTORE_MARKET_STATION_ID
TODAY = datetime.now(dt_timezone.utc).date()


class FakeEsi:
    """Stands in for EsiClient with a tiny universe: two LP stores, one corp without a store."""

    def __init__(self):
        self.offers = {
            1000001: [
                # 5000 LP + 1M ISK + 2 tags -> 10 implants
                {"offer_id": 1, "type_id": 100, "quantity": 10, "lp_cost": 5000, "isk_cost": 1_000_000,
                 "ak_cost": 0, "required_items": [{"type_id": 200, "quantity": 2}]},
                # blueprint copy, not on market
                {"offer_id": 2, "type_id": 300, "quantity": 1, "lp_cost": 100_000, "isk_cost": 50_000_000,
                 "required_items": []},
            ],
            1000002: [
                {"offer_id": 7, "type_id": 100, "quantity": 10, "lp_cost": 6000, "isk_cost": 1_000_000,
                 "required_items": []},
            ],
            1000003: [],
        }
        self.history_calls = []

    def npc_corporation_ids(self):
        return list(self.offers)

    def loyalty_offers(self, cid):
        return self.offers.get(cid, [])

    def corporation(self, cid):
        return {"name": f"Corp {cid}", "faction_id": 500001}

    def type_info(self, tid):
        data = {
            100: {"type_id": 100, "name": "Implant A", "group_id": 10, "market_group_id": 1, "published": True},
            200: {"type_id": 200, "name": "Tag", "group_id": 11, "market_group_id": 2, "published": True},
            300: {"type_id": 300, "name": "Ship Blueprint", "group_id": 12, "published": True},
        }
        return data.get(tid)

    def group_info(self, gid):
        return {"group_id": gid, "name": f"G{gid}", "category_id": 9 if gid == 12 else 20}

    def region_orders(self, region_id, workers=4):
        return iter([
            {"location_id": JITA, "type_id": 100, "is_buy_order": False, "price": 2_000_000.0, "volume_remain": 50},
            {"location_id": JITA, "type_id": 100, "is_buy_order": True, "price": 1_500_000.0, "volume_remain": 20},
            {"location_id": JITA, "type_id": 200, "is_buy_order": False, "price": 100_000.0, "volume_remain": 500},
            {"location_id": JITA, "type_id": 200, "is_buy_order": True, "price": 90_000.0, "volume_remain": 500},
            {"location_id": 123, "type_id": 100, "is_buy_order": True, "price": 9_000_000.0, "volume_remain": 1},
        ])

    def market_history(self, region_id, tid):
        self.history_calls.append(tid)
        return [
            {"date": (TODAY - timedelta(days=30)).isoformat(), "volume": 99999, "average": 1.0},
            {"date": (TODAY - timedelta(days=2)).isoformat(), "volume": 21, "average": 1_900_000.0},
            {"date": (TODAY - timedelta(days=1)).isoformat(), "volume": 49, "average": 1_950_000.0},
        ]


@override_settings()
class ServiceTests(TestCase):
    def setUp(self):
        self.esi = FakeEsi()
        patcher = mock.patch.multiple(app_settings, LPSTORE_SALES_TAX=0.0, LPSTORE_BROKER_FEE=0.0,
                                      LPSTORE_HISTORY_REQUESTS_PER_SECOND=0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def refresh(self):
        return services.full_refresh(client=self.esi)

    def test_full_refresh(self):
        result = self.refresh()
        self.assertEqual(result["stores"], 2)
        self.assertEqual(LpCorporation.objects.count(), 2)
        self.assertEqual(LpOffer.objects.count(), 3)
        self.assertTrue(EveType.objects.get(type_id=300).is_blueprint)
        self.assertFalse(EveType.objects.get(type_id=300).on_market)

        stat = MarketStat.objects.get(type_id=100)
        self.assertEqual(stat.sell_min, 2_000_000.0)
        self.assertEqual(stat.buy_max, 1_500_000.0)  # the off-station 9M buy order is ignored
        self.assertEqual(stat.volume_7d, 70)
        self.assertEqual(stat.trade_days_7d, 2)
        # history is only fetched for market products, not for required items or BPCs
        self.assertEqual(self.esi.history_calls, [100])

        v = LpOfferValuation.objects.get(offer__offer_id=1)
        # buy: 10 * 1.5M = 15M - 1M - 2 * 100k = 13.8M / 5000 LP = 2760 ISK/LP
        self.assertAlmostEqual(v.isk_per_lp_buy, 2760)
        # sell: 10 * 2M = 20M - 1.2M = 18.8M / 5000 = 3760 ISK/LP
        self.assertAlmostEqual(v.isk_per_lp_sell, 3760)
        self.assertAlmostEqual(v.days_to_sell, 1.0)
        self.assertEqual(v.corporation_name, "Corp 1000001")

        bpc = LpOfferValuation.objects.get(offer__offer_id=2)
        self.assertTrue(bpc.is_blueprint)
        self.assertIsNone(bpc.isk_per_lp_buy)

    def test_second_refresh_updates_and_removes(self):
        self.refresh()
        self.esi.offers[1000001] = [dict(self.esi.offers[1000001][0], lp_cost=4000)]
        self.esi.offers[1000002] = []
        self.refresh()
        self.assertEqual(list(LpCorporation.objects.values_list("corporation_id", flat=True)), [1000001])
        self.assertEqual(LpOffer.objects.get(offer_id=1).lp_cost, 4000)
        self.assertEqual(LpOffer.objects.count(), 1)
        # history is fresh, so it is not fetched again on the same day
        self.assertEqual(self.esi.history_calls, [100])

    def test_empty_esi_answer_keeps_data(self):
        self.refresh()
        self.esi.offers = {k: [] for k in self.esi.offers}
        services.sync_lp_stores(self.esi)
        self.assertEqual(LpOffer.objects.count(), 3)

    def test_history_rollover(self):
        noon = datetime(2026, 12, 17, 12, 0, tzinfo=dt_timezone.utc)
        early = datetime(2026, 12, 17, 9, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(services.last_history_rollover(noon).date(), date(2026, 12, 17))
        self.assertEqual(services.last_history_rollover(early).date(), date(2026, 12, 16))


class ViewTests(TestCase):
    def setUp(self):
        with mock.patch.object(app_settings, "LPSTORE_HISTORY_REQUESTS_PER_SECOND", 0):
            services.full_refresh(client=FakeEsi())
        self.user = User.objects.create_user("pilot", password="x")

    def login(self, with_perm=True):
        if with_perm:
            self.user.user_permissions.add(Permission.objects.get(codename="basic_access"))
        self.client.force_login(self.user)

    def test_requires_permission(self):
        self.login(with_perm=False)
        self.assertEqual(self.client.get(reverse("lpstore:index")).status_code, 302)

    def test_index_ranks_offers(self):
        self.login()
        resp = self.client.get(reverse("lpstore:index"))
        self.assertEqual(resp.status_code, 200)
        rows = resp.context["rows"]
        self.assertEqual([r.offer.offer_id for r in rows], [1, 7])  # BPC hidden by default
        self.assertContains(resp, "Implant A")

    def test_index_filters(self):
        self.login()
        corp = LpCorporation.objects.get(corporation_id=1000002)
        resp = self.client.get(reverse("lpstore:index"), {"corporation": corp.pk, "basis": "sell", "min_volume": 10})
        self.assertEqual([r.offer.offer_id for r in resp.context["rows"]], [7])
        resp = self.client.get(reverse("lpstore:index"), {"min_volume": 1000})
        self.assertEqual(resp.context["rows"], [])
        resp = self.client.get(reverse("lpstore:index"), {"include_blueprints": "on", "include_unpriced": "on"})
        self.assertEqual(len(resp.context["rows"]), 3)

    def test_stores_page(self):
        self.login()
        resp = self.client.get(reverse("lpstore:stores"), {"min_volume": 0, "max_days": 0})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["rows"][0]["corporation_id"], 1000001)

    def test_offer_page(self):
        self.login()
        offer = LpOffer.objects.get(offer_id=1)
        resp = self.client.get(reverse("lpstore:offer", args=[offer.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Tag")
        self.assertContains(resp, "Corp 1000002")  # same item in the other store
