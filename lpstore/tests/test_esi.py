from unittest import mock

from django.test import SimpleTestCase

from lpstore.esi import EsiClient, EsiError


def response(status, data=None, headers=None):
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = data
    resp.headers = headers or {}
    resp.text = ""
    return resp


class EsiClientTests(SimpleTestCase):
    def make(self, *responses):
        session = mock.Mock()
        session.headers = {}
        session.request.side_effect = list(responses)
        sleeps = []
        return EsiClient(session=session, sleep=sleeps.append), session, sleeps

    def test_sends_compatibility_date_and_user_agent(self):
        client, session, _ = self.make(response(200, [1, 2]))
        self.assertEqual(client.npc_corporation_ids(), [1, 2])
        self.assertIn("X-Compatibility-Date", session.headers)
        self.assertIn("User-Agent", session.headers)

    def test_retries_after_rate_limit(self):
        client, _, sleeps = self.make(response(429, headers={"Retry-After": "7"}), response(200, []))
        self.assertEqual(client.loyalty_offers(1), [])
        self.assertEqual(sleeps, [7])

    def test_missing_store_is_empty(self):
        client, _, _ = self.make(response(404))
        self.assertEqual(client.loyalty_offers(1), [])

    def test_pauses_when_tokens_low(self):
        client, _, sleeps = self.make(response(200, [], {"X-Ratelimit-Remaining": "10"}))
        client.market_history(10000002, 34)
        self.assertEqual(sleeps, [60])

    def test_client_error_raises(self):
        client, _, _ = self.make(response(403))
        with self.assertRaises(EsiError):
            client.corporation(1)

    def test_paged_orders(self):
        client, _, _ = self.make(
            response(200, [{"order_id": 1}], {"X-Pages": "3"}),
            response(200, [{"order_id": 2}], {"X-Pages": "3"}),
            response(200, [{"order_id": 3}], {"X-Pages": "3"}),
        )
        ids = sorted(o["order_id"] for o in client.region_orders(10000002, workers=1))
        self.assertEqual(ids, [1, 2, 3])
