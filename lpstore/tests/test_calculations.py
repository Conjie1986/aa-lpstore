from datetime import date

from django.test import SimpleTestCase

from lpstore.calculations import Quote, aggregate_orders, required_items_cost, summarise_history, value_offer


class RequiredItemsTests(SimpleTestCase):
    def test_sums_on_sell_basis(self):
        quotes = {1: Quote(10.0, 8.0), 2: Quote(100.0, 90.0)}
        self.assertEqual(required_items_cost([(1, 5), (2, 2)], quotes, "sell"), (250.0, False))
        self.assertEqual(required_items_cost([(1, 5), (2, 2)], quotes, "buy"), (220.0, False))

    def test_missing_price_returns_none(self):
        quotes = {1: Quote(10.0, None)}
        self.assertEqual(required_items_cost([(1, 1)], quotes, "buy"), (None, True))
        self.assertEqual(required_items_cost([(2, 1)], quotes, "sell"), (None, True))

    def test_no_items_costs_nothing(self):
        self.assertEqual(required_items_cost([], {}, "sell"), (0.0, False))


class ValueOfferTests(SimpleTestCase):
    def test_both_bases(self):
        v = value_offer(
            quantity=10, lp_cost=1000, isk_cost=100_000, product=Quote(sell_min=50_000, buy_max=40_000),
            req_cost=50_000, sales_tax=0.05, broker_fee=0.02, volume_window=70, window_days=7,
        )
        # sell: 10 * 50k * 0.93 = 465k; minus 150k costs = 315k -> 315 ISK/LP
        self.assertAlmostEqual(v.revenue_sell, 465_000)
        self.assertAlmostEqual(v.isk_per_lp_sell, 315)
        # buy: 10 * 40k * 0.95 = 380k; minus 150k = 230k -> 230 ISK/LP
        self.assertAlmostEqual(v.isk_per_lp_buy, 230)
        self.assertAlmostEqual(v.avg_daily_volume, 10)
        self.assertAlmostEqual(v.days_to_sell, 1)
        self.assertFalse(v.missing_prices)

    def test_no_buy_orders(self):
        v = value_offer(quantity=1, lp_cost=100, isk_cost=0, product=Quote(sell_min=1000), req_cost=0,
                        sales_tax=0, broker_fee=0)
        self.assertIsNone(v.isk_per_lp_buy)
        self.assertEqual(v.isk_per_lp_sell, 10)
        self.assertIsNone(v.days_to_sell)

    def test_unpriced_required_items(self):
        v = value_offer(quantity=1, lp_cost=100, isk_cost=0, product=Quote(1000, 900), req_cost=None,
                        sales_tax=0, broker_fee=0)
        self.assertTrue(v.missing_prices)
        self.assertIsNone(v.isk_per_lp_buy)

    def test_zero_volume(self):
        v = value_offer(quantity=5, lp_cost=100, isk_cost=0, product=Quote(1, 1), req_cost=0,
                        sales_tax=0, broker_fee=0, volume_window=0)
        self.assertEqual(v.avg_daily_volume, 0)
        self.assertIsNone(v.days_to_sell)


class HistoryTests(SimpleTestCase):
    def test_only_counts_window(self):
        rows = [
            {"date": "2026-12-01", "volume": 1000, "average": 1.0},
            {"date": "2026-12-10", "volume": 10, "average": 100.0},
            {"date": "2026-12-16", "volume": 30, "average": 200.0},
        ]
        s = summarise_history(rows, date(2026, 12, 10))
        self.assertEqual(s["volume"], 40)
        self.assertEqual(s["isk_volume"], 7000.0)
        self.assertEqual(s["avg_price"], 175.0)
        self.assertEqual(s["trade_days"], 2)

    def test_empty(self):
        s = summarise_history([], date(2026, 12, 10))
        self.assertEqual(s["volume"], 0)
        self.assertIsNone(s["avg_price"])


class OrderAggregationTests(SimpleTestCase):
    def test_station_only(self):
        orders = [
            {"location_id": 1, "type_id": 5, "is_buy_order": False, "price": 10.0, "volume_remain": 3},
            {"location_id": 1, "type_id": 5, "is_buy_order": False, "price": 9.0, "volume_remain": 2},
            {"location_id": 1, "type_id": 5, "is_buy_order": True, "price": 7.0, "volume_remain": 4},
            {"location_id": 1, "type_id": 5, "is_buy_order": True, "price": 8.0, "volume_remain": 1},
            {"location_id": 2, "type_id": 5, "is_buy_order": True, "price": 99.0, "volume_remain": 1},
            {"location_id": 1, "type_id": 6, "is_buy_order": True, "price": 99.0, "volume_remain": 1},
        ]
        stats = aggregate_orders(orders, 1, {5})
        self.assertEqual(stats, {5: {"sell_min": 9.0, "sell_volume": 5, "buy_max": 8.0, "buy_volume": 5}})
