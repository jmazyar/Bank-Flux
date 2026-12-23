"""Offline tests for the Open Banking PCA adapter (bankflux/sources/uk_openbanking.py)."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bankflux.http import Blocked, FetchError  # noqa: E402
from bankflux.model import validate  # noqa: E402
from bankflux.sources import uk_openbanking as uk  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "uk_openbanking"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def offers_by_name(name):
    offers, listed = uk.map_response(load(name))
    return {offer["name"]: offer for offer in offers}, listed


class FakeFetch:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def json(self, url, headers=None):
        self.calls.append((url, headers))
        value = self.routes[url]
        if isinstance(value, Exception):
            raise value
        return value


class FakeContext:
    def __init__(self, fetch, endpoints, previous=None):
        self.fetch, self.quick = fetch, True
        self.previous = previous or {}
        self.endpoints = endpoints
        self.removed, self.messages = set(), []

    def curated(self, name):
        assert name == "uk-openbanking.json"
        return {"endpoints": self.endpoints}

    def log(self, message):
        self.messages.append(message)

    def gone(self, offer_id):
        self.removed.add(offer_id)


class MappingTests(unittest.TestCase):
    def test_natwest_monthly_fee_and_fx(self):
        offers, _ = offers_by_name("natwest")
        reward = validate(offers["Reward"])
        self.assertEqual(reward["id"], "uk-openbanking-natwest-qa")
        self.assertEqual(reward["provider"], "NatWest")
        self.assertEqual(reward["country"], "UK")
        self.assertEqual(reward["currency"], "GBP")
        self.assertEqual(reward["terms"]["fee"], 2.0)
        self.assertEqual(reward["terms"]["foreign_payment"], "2.75%")
        self.assertIn("£2.00", reward["evidence"]["fee"])
        self.assertTrue(reward["url"].startswith("https://"))
        self.assertEqual(reward["source"]["kind"], "official")

    def test_shared_identification_gets_the_name(self):
        offers, listed = offers_by_name("natwest")
        self.assertEqual(offers["Graduate Account"]["id"], "uk-openbanking-natwest-17-graduate-account")
        self.assertEqual(offers["Student Account"]["id"], "uk-openbanking-natwest-17-student-account")
        self.assertIn("students", offers["Student Account"]["note"])
        # Not on sale: not offered, but still counted as listed (so it is never retired by mistake).
        self.assertNotIn("Black Account", offers)
        self.assertEqual(len(listed["NatWest"]), 4)
        self.assertEqual(len(offers), 3)

    def test_existing_ids_keep_their_form(self):
        # "17" used to be the Student Account alone; the Graduate Account now shares it.
        previous = {"uk-openbanking-natwest-17": {"provider": "NatWest", "name": "Student Account"}}
        offers, listed = uk.map_response(load("natwest"), previous=previous)
        ids = {offer["name"]: offer["id"] for offer in offers}
        self.assertEqual(ids["Student Account"], "uk-openbanking-natwest-17")
        self.assertEqual(ids["Graduate Account"], "uk-openbanking-natwest-17-graduate-account")
        self.assertIn("uk-openbanking-natwest-17", listed["NatWest"])

    def test_broken_lists_do_not_retire_a_brand(self):
        previous = {f"uk-openbanking-bank-{n}": {"provider": "Bank"} for n in range(4)}
        self.assertEqual(uk.gone_ids(previous, {"Bank": set()}, {"Bank"}), set())
        self.assertEqual(uk.gone_ids(previous, {"Bank": {"uk-openbanking-bank-0"}}, {"Bank"}), set())
        two_left = {"uk-openbanking-bank-0", "uk-openbanking-bank-1"}
        self.assertEqual(uk.gone_ids(previous, {"Bank": two_left}, {"Bank"}),
                         {"uk-openbanking-bank-2", "uk-openbanking-bank-3"})

    def test_hsbc_response_holds_two_brands(self):
        offers, listed = offers_by_name("hsbc")
        self.assertEqual(set(listed), {"HSBC UK", "first direct"})
        first = validate(offers["1st Account"])
        self.assertEqual(first["provider"], "first direct")
        self.assertEqual(first["terms"]["fee"], 0.0)
        self.assertEqual(first["terms"]["foreign_payment"], "0%")
        bank = validate(offers["Bank Account"])
        self.assertEqual(bank["terms"]["overdraft_rate"], 39.9)
        self.assertEqual(bank["terms"]["atm"], "Cash abroad: 2.75% + 2% fee")

    def test_nationwide_brand_object_and_fee(self):
        offers, listed = offers_by_name("nationwide")
        self.assertEqual(set(listed), {"Nationwide"})
        plus = validate(offers["FlexPlus"])
        self.assertEqual(plus["terms"]["fee"], 18.0)
        self.assertEqual(plus["evidence"]["fee"], "£18 monthly account fee: £18.00")
        self.assertEqual(plus["terms"]["atm"], "Cash abroad: no non-sterling fee")
        self.assertEqual(validate(offers["FlexDirect"])["terms"]["fee"], 0.0)

    def test_santander_ids_and_overdraft(self):
        offers, _ = offers_by_name("santander")
        edge = validate(offers["Santander Edge Current Account"])
        self.assertEqual(edge["provider"], "Santander")
        self.assertEqual(edge["id"], "uk-openbanking-santander-3007520000001")
        self.assertEqual(edge["terms"]["fee"], 3.0)
        self.assertEqual(edge["terms"]["foreign_payment"], "0%")
        self.assertEqual(edge["terms"]["overdraft_rate"], 39.94)

    def test_monthly_maximum_charge_is_not_a_fee(self):
        offers, _ = offers_by_name("danske")
        standard = validate(offers["Danske Standard"])
        self.assertEqual(standard["provider"], "Danske Bank")
        self.assertEqual(standard["terms"]["fee"], 0.0)
        self.assertEqual(validate(offers["Danske Reward"])["terms"]["fee"], 2.0)

    def test_out_of_scope_products(self):
        self.assertIsNone(uk.map_product({"Name": "X", "OnSaleIndicator": False}, "NatWest"))
        self.assertIsNone(uk.map_product({"Name": "Ulster North PCA Payment Tariffs"}, "Ulster Bank"))
        self.assertIsNone(uk.map_product({"Name": "No URL", "PCAMarketingState": [{"CoreProduct": {}}]}, "NatWest"))

    def test_fee_frequency_conversion(self):
        fee, _ = uk.monthly_fee([{"FeeType": "ServiceCAccountFee", "FeeAmount": "30", "ApplicationFrequency": "Quarterly"}])
        self.assertEqual(fee, 10.0)
        self.assertEqual(uk.monthly_fee([]), (0.0, None))


class CollectTests(unittest.TestCase):
    ENDPOINTS = [
        {"name": "NatWest", "url": "https://natwest.example/pca", "active": True},
        {"name": "Lloyds", "url": "https://lloyds.example/pca", "active": True},
        {"name": "Nationwide", "url": "https://nationwide.example/pca", "active": True},
        {"name": "HSBC", "url": "https://hsbc.example/pca", "accept": "*/*", "active": True},
        {"name": "Old", "url": "https://old.example/pca", "active": False},
    ]

    def test_one_endpoint_failing_does_not_stop_the_rest(self):
        previous = {
            "uk-openbanking-natwest-qa": {"provider": "NatWest"},
            "uk-openbanking-natwest-withdrawn": {"provider": "NatWest"},
            "uk-openbanking-lloyds-bank-classic": {"provider": "Lloyds Bank"},
            "uk-openbanking-hsbc-uk-bankacc": {"provider": "HSBC UK"},
        }
        fetch = FakeFetch({
            "https://natwest.example/pca": load("natwest"),
            "https://lloyds.example/pca": Blocked("403 lloyds"),
            "https://nationwide.example/pca": load("nationwide"),
            "https://hsbc.example/pca": FetchError("503 hsbc"),
        })
        ctx = FakeContext(fetch, self.ENDPOINTS, previous)
        offers = list(uk.collect(ctx))
        providers = {offer["provider"] for offer in offers}
        self.assertEqual(providers, {"NatWest", "Nationwide"})
        self.assertEqual(ctx.removed, {"uk-openbanking-natwest-withdrawn"})
        self.assertNotIn("https://old.example/pca", [url for url, _ in fetch.calls])
        self.assertIn(("https://hsbc.example/pca", {"Accept": "*/*"}), fetch.calls)
        for offer in offers:
            validate(offer)
        self.assertEqual(len({offer["id"] for offer in offers}), len(offers))

    def test_all_blocked_raises(self):
        endpoints = [entry for entry in self.ENDPOINTS[:2]]
        fetch = FakeFetch({entry["url"]: Blocked("403") for entry in endpoints})
        with self.assertRaises(Blocked):
            list(uk.collect(FakeContext(fetch, endpoints)))

    def test_curated_file_lists_working_endpoints(self):
        path = Path(__file__).resolve().parent.parent / "curated" / "uk-openbanking.json"
        endpoints = json.loads(path.read_text("utf-8"))["endpoints"]
        active = [entry for entry in endpoints if entry.get("active")]
        self.assertGreaterEqual(len(active), 5)
        for entry in endpoints:
            self.assertTrue(entry["url"].startswith("https://"))


if __name__ == "__main__":
    unittest.main()
