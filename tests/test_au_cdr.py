"""Offline tests for the CDR adapter (bankflux/sources/au_cdr.py)."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bankflux.http import Blocked, FetchError, Gone  # noqa: E402
from bankflux.model import validate  # noqa: E402
from bankflux.sources import au_cdr  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "au_cdr"
CBA = "https://api.commbank.com.au/public"
UBANK = "https://public.cdr-api.86400.com.au"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def brands():
    return {brand["brandName"]: brand for brand in load("register")["data"]}


def detail(name):
    return load(name)["data"]


class FakeFetch:
    """Serves fixtures by URL; values may be an exception (raised) or a callable(headers)."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def json(self, url, headers=None):
        self.calls.append((url, dict(headers or {})))
        if url not in self.routes:
            raise Gone(f"404 {url}")
        value = self.routes[url]
        if callable(value):
            value = value(headers or {})
        if isinstance(value, Exception):
            raise value
        return value


class FakeContext:
    def __init__(self, fetch, previous=None, quick=True):
        self.fetch, self.quick = fetch, quick
        self.previous = previous or {}
        self.removed, self.messages = set(), []

    def log(self, message):
        self.messages.append(message)

    def gone(self, offer_id):
        self.removed.add(offer_id)


class HelperTests(unittest.TestCase):
    def test_brand_names_are_cleaned(self):
        self.assertEqual(au_cdr.brand_name("ING BANK (Australia) Ltd"), "ING")
        self.assertEqual(au_cdr.brand_name("Macquarie Bank Limited"), "Macquarie Bank")
        self.assertEqual(au_cdr.brand_name("NATIONAL AUSTRALIA BANK"), "NAB")
        self.assertEqual(au_cdr.brand_name("CommBank"), "CommBank")

    def test_offer_id_is_slugged(self):
        self.assertEqual(au_cdr.offer_id("ING", "5DFD508B-E0C5_435c"), "au-cdr-ing-5dfd508b-e0c5-435c")
        self.assertLessEqual(len(au_cdr.offer_id("Bank", "x" * 300)), 150)

    def test_rates_and_durations(self):
        self.assertEqual(au_cdr.pct("0.0250"), 2.5)
        self.assertEqual(au_cdr.pct("2.5"), 2.5)
        self.assertEqual(au_cdr.months_of("P1Y"), 12)
        self.assertEqual(au_cdr.months_of("P6M"), 6)
        self.assertIsNone(au_cdr.months_of("monthly"))

    def test_fee_shapes_old_and_new(self):
        self.assertEqual(au_cdr.fee_amount({"fixedAmount": {"amount": "4.00"}}), 4.0)
        self.assertEqual(au_cdr.fee_amount({"amount": "5.00"}), 5.0)
        self.assertEqual(au_cdr.fee_rate({"rateBased": {"rate": "0.035"}}), 3.5)
        self.assertEqual(au_cdr.fee_rate({"transactionRate": "0.03"}), 3.0)
        self.assertEqual(au_cdr.fee_text({"amount": "0"}), "free")


class ExclusionTests(unittest.TestCase):
    def test_list_filter_keeps_personal_products(self):
        products = load("list_cba_accounts")["data"]["products"]
        kept = [product["name"] for product in products if not au_cdr.is_excluded(product)]
        self.assertIn("Smart Access", kept)
        self.assertIn("NetBank Saver", kept)
        for name in kept:
            self.assertNotRegex(name, r"(?i)business|offset|smsf|foreign currency|youth")

    def test_tailored_and_business_eligibility_are_skipped(self):
        self.assertTrue(au_cdr.is_excluded({"name": "Saver", "isTailored": True}))
        self.assertTrue(au_cdr.is_excluded({"name": "Saver", "eligibility": [{"eligibilityType": "BUSINESS"}]}))
        self.assertTrue(au_cdr.is_excluded({"name": "Saver", "applicationUri": "https://bank.example/business/saver"}))
        self.assertIsNone(au_cdr.map_product({**detail("cba_netbank_saver"), "isTailored": True}, brands()["CommBank"]))

    def test_quick_brand_pick(self):
        picked = [brand["brandName"] for brand in au_cdr.pick_brands(load("register")["data"], quick=True)]
        self.assertEqual(picked, ["CommBank", "Ubank", "ING BANK (Australia) Ltd"])
        everything = [brand["brandName"] for brand in au_cdr.pick_brands(load("register")["data"], quick=False)]
        self.assertNotIn("CBA - CommBiz", everything)


class MappingTests(unittest.TestCase):
    def map(self, name, brand="CommBank"):
        offer = au_cdr.map_product(detail(name), brands()[brand])
        self.assertIsNotNone(offer)
        return validate(offer)

    def test_checking_with_waivable_fee(self):
        offer = self.map("cba_smart_access")
        self.assertEqual(offer["category"], "checking")
        self.assertEqual(offer["id"], "au-cdr-commbank-33557e367d324529b38813adfc655b55")
        self.assertEqual(offer["provider"], "CommBank")
        self.assertEqual(offer["currency"], "AUD")
        self.assertEqual(offer["terms"]["fee"], 4.0)
        self.assertTrue(offer["terms"]["fee_waiver"])
        self.assertEqual(offer["terms"]["monthly_deposit"], 2000.0)
        self.assertEqual(offer["terms"]["foreign_payment"], "3.5%")
        self.assertIn("free", offer["terms"]["atm"])
        self.assertEqual(offer["evidence"]["fee"], "Account fee: A$4.00 per month")
        self.assertIn("waived", offer["note"])
        self.assertEqual(offer["source"]["kind"], "official")
        self.assertTrue(offer["source"]["url"].startswith(CBA + "/cds-au/v1/banking/products/"))

    def test_checking_without_fees(self):
        offer = self.map("ubank_spend", "Ubank")
        self.assertEqual(offer["category"], "checking")
        self.assertEqual(offer["terms"]["fee"], 0.0)
        self.assertEqual(offer["url"], "https://www.ubank.com.au/banking/transaction-account")

    def test_ing_everyday_has_no_fx_fee(self):
        offer = self.map("ing_orange_everyday", "ING BANK (Australia) Ltd")
        self.assertEqual(offer["provider"], "ING")
        self.assertEqual(offer["terms"]["fee"], 0.0)
        self.assertEqual(offer["terms"]["foreign_payment"], "0%")

    def test_savings_base_plus_bonus(self):
        offer = self.map("cba_goalsaver")
        self.assertEqual(offer["category"], "savings")
        self.assertEqual(offer["terms"]["ongoing"], 0.1)
        self.assertEqual(offer["terms"]["rate"], 5.5)
        self.assertTrue(offer["terms"]["access"])
        self.assertIn("bonus", offer["note"])

    def test_savings_tier_cap(self):
        offer = self.map("ing_savings_booster", "ING BANK (Australia) Ltd")
        self.assertEqual(offer["terms"]["rate"], 5.9)
        self.assertEqual(offer["terms"]["ongoing"], 2.75)
        self.assertEqual(offer["terms"]["promo_cap"], 500000.0)

    def test_savings_without_bonus_mentions_intro_rate(self):
        offer = self.map("cba_netbank_saver")
        self.assertEqual(offer["terms"]["rate"], 2.5)
        self.assertEqual(offer["terms"]["ongoing"], 2.5)
        self.assertIn("introductory", offer["note"])

    def test_savings_bonus_only(self):
        offer = self.map("ubank_save", "Ubank")
        self.assertEqual(offer["terms"]["rate"], 5.6)
        self.assertIsNone(offer["terms"]["ongoing"])

    def test_card(self):
        offer = self.map("cba_low_rate_card")
        self.assertEqual(offer["category"], "cards")
        self.assertEqual(offer["terms"]["annual_fee"], 72.0)  # A$6 a month
        self.assertEqual(offer["terms"]["apr"], 13.99)
        self.assertEqual(offer["terms"]["fx"], "3.5%")
        self.assertIn("21.99%", offer["terms"]["cash"])
        self.assertEqual(offer["terms"]["card_type"], "Mastercard")
        self.assertEqual(offer["evidence"]["fx"], "International transaction fee: 3.5%")

    def test_card_with_annual_fee(self):
        offer = self.map("ing_orange_one_rewards", "ING BANK (Australia) Ltd")
        self.assertEqual(offer["terms"]["annual_fee"], 149.0)
        self.assertEqual(offer["terms"]["apr"], 16.99)
        self.assertEqual(offer["terms"]["card_type"], "Visa")

    def test_all_fixture_ids_are_valid(self):
        for name, brand in [("cba_smart_access", "CommBank"), ("ubank_save", "Ubank"),
                            ("ing_orange_one_rewards", "ING BANK (Australia) Ltd")]:
            offer = self.map(name, brand)
            self.assertRegex(offer["id"], r"^au-cdr-[a-z0-9-]+$")


def savings_detail(name, variable="0.0425", bonus=None, card=False):
    rates = [{"depositRateType": "VARIABLE", "rate": variable}]
    if bonus:
        rates.append({"depositRateType": "BONUS", **bonus})
    return {
        "productId": "p1", "productCategory": "TRANS_AND_SAVINGS_ACCOUNTS", "name": name,
        "applicationUri": "https://bank.example/savings", "depositRates": rates,
        "features": [{"featureType": "CARD_ACCESS"}] if card else [],
    }


class FixTests(unittest.TestCase):
    BRAND = {"brandName": "Test Bank", "productBaseUri": "https://api.bank.example"}

    def card(self, fees):
        return validate(au_cdr.map_product({
            "productId": "c1", "productCategory": "CRED_AND_CHRG_CARDS", "name": "Gold Card",
            "applicationUri": "https://bank.example/card", "fees": fees,
        }, self.BRAND))

    def checking(self, fees):
        return validate(au_cdr.map_product({
            "productId": "a1", "productCategory": "TRANS_AND_SAVINGS_ACCOUNTS", "name": "Everyday Access",
            "applicationUri": "https://bank.example/everyday", "fees": fees,
        }, self.BRAND))

    def test_period_words(self):
        self.assertEqual(au_cdr.period_months("PAY YEARLY"), 12)
        self.assertEqual(au_cdr.period_months("ANNUALLY"), 12)
        self.assertEqual(au_cdr.period_months("MONTHLY"), 1)
        self.assertEqual(au_cdr.period_months("QUARTERLY"), 3)
        self.assertEqual(au_cdr.period_months("Half-yearly"), 6)
        self.assertEqual(au_cdr.period_months("P1Y"), 12)
        self.assertIsNone(au_cdr.period_months("ONCE-OFF"))

    def test_non_iso_yearly_period(self):
        offer = self.card([{"name": "Annual Fee", "feeType": "PERIODIC", "amount": "100.00",
                            "additionalValue": "PAY YEARLY"}])
        self.assertEqual(offer["terms"]["annual_fee"], 100.0)
        self.assertEqual(offer["evidence"]["annual_fee"], "Annual Fee: A$100.00 per year")

    def test_period_falls_back_on_fee_name(self):
        offer = self.card([{"name": "Annual Fee", "feeType": "PERIODIC", "amount": "45.00"}])
        self.assertEqual(offer["terms"]["annual_fee"], 45.0)
        offer = self.checking([{"name": "Monthly Account Keeping Fee", "feeType": "PERIODIC",
                                "amount": "5.00", "additionalValue": "ONCE-OFF"}])
        self.assertEqual(offer["terms"]["fee"], 5.0)

    def test_unreadable_period_is_unknown(self):
        offer = self.checking([{"name": "Account Service", "feeType": "PERIODIC", "amount": "6.00",
                                "additionalValue": "see website"}])
        self.assertIsNone(offer["terms"]["fee"])

    def test_dormant_and_inactive_fees_are_not_account_fees(self):
        for name in ("Dormant Account", "Inactive fee for accounts inactive 12 months", "Dormancy fee",
                     "Overdrawn Account Management Fee", "VISA_SERVICE_FEE", "BUSINESS_ACCOUNT_MONTHLY_FEE"):
            offer = self.checking([{"name": name, "feeType": "PERIODIC", "amount": "35.00", "additionalValue": "P1Y"}])
            self.assertEqual(offer["terms"]["fee"], 0.0, name)
        offer = self.card([{"name": "Dormant Account Fee", "feeType": "PERIODIC", "amount": "25.00",
                            "additionalValue": "P1Y"}])
        self.assertEqual(offer["terms"]["annual_fee"], 0.0)

    def test_saver_names_with_checking_words_are_savings(self):
        for name in ("Smart Saver Account", "Everyday Saver", "Revolut Instant Access Savings", "SMART SAVERS"):
            self.assertEqual(au_cdr.classify(savings_detail(name)), "savings", name)
        self.assertEqual(au_cdr.classify(savings_detail("Everyday Saver", card=True)), "checking")
        self.assertEqual(au_cdr.classify(savings_detail("Smart Access")), "checking")

    def test_category_change_keeps_id(self):
        offer = au_cdr.map_product(savings_detail("Smart Saver Account"), self.BRAND)
        self.assertEqual(offer["category"], "savings")
        self.assertEqual(offer["id"], "au-cdr-test-bank-p1")

    def test_bonus_described_as_total_rate(self):
        bonus = {"rate": "0.06", "additionalValue": "Bonus rate is the total rate payable for the first 12 months."}
        offer = validate(au_cdr.map_product(savings_detail("Salute Account", bonus=bonus), self.BRAND))
        self.assertEqual(offer["terms"]["rate"], 6.0)
        self.assertEqual(offer["terms"]["ongoing"], 4.25)
        self.assertEqual(offer["terms"]["promo_months"], 12)
        self.assertNotIn("needs", offer["note"])

    def test_bonus_duration_gives_promo_months(self):
        bonus = {"rate": "0.01", "additionalValue": "P4M"}
        offer = validate(au_cdr.map_product(savings_detail("Bonus Saver", "0.04", bonus), self.BRAND))
        self.assertEqual(offer["terms"]["rate"], 5.0)
        self.assertEqual(offer["terms"]["promo_months"], 4)

    def test_foreign_fee_ignores_unrelated_international_fees(self):
        unrelated = [
            {"name": "Emergency Overseas Replacement Card Fee", "feeType": "EVENT", "amount": "150.00"},
            {"name": "Paper Statement - International", "feeType": "EVENT", "amount": "5.00"},
            {"name": "Repurchase of Foreign Currency Documents on a Collection Basis", "feeType": "EVENT", "amount": "55"},
            {"name": "INTERNATIONAL_AM_ENQUIRY", "feeType": "EVENT", "amount": "1.00"},
            {"name": "Issue Card Or Pin Internationally By Registered Mail", "feeType": "EVENT", "amount": "15"},
            {"name": "VISAEMERGOVERSEAS", "feeType": "EVENT", "amount": "175"},
        ]
        self.assertNotIn("fx", self.card(unrelated)["terms"])
        offer = self.card(unrelated + [{"name": "Overseas fee", "feeType": "EVENT", "amount": "4.00"},
                                       {"name": "Currency Conversion", "feeType": "PURCHASE",
                                        "rateBased": {"rate": "0.03", "amountRange": {
                                            "feeMinimum": "0.01", "feeMaximum": "9999999.99"}}}])
        self.assertEqual(offer["terms"]["fx"], "3%")


class GoneTests(unittest.TestCase):
    PREVIOUS = {
        "au-cdr-commbank-keep": {"provider": "CommBank"},
        "au-cdr-commbank-dropped": {"provider": "CommBank"},
        "au-cdr-ubank-1": {"provider": "Ubank"},
    }

    def test_failed_list_removes_nothing_not_even_404_details(self):
        removed = au_cdr.gone_ids(self.PREVIOUS, "CommBank", None, ["au-cdr-commbank-dropped", "au-cdr-commbank-new"])
        self.assertEqual(removed, set())

    def test_404_on_listed_product_removes_nothing(self):
        listed = {"au-cdr-commbank-keep", "au-cdr-commbank-dropped"}
        removed = au_cdr.gone_ids(self.PREVIOUS, "CommBank", listed, ["au-cdr-commbank-dropped"])
        self.assertEqual(removed, set())

    def test_mass_removal_is_held_back(self):
        previous = {f"au-cdr-bank-{n}": {"provider": "Bank"} for n in range(6)}
        ctx = FakeContext(FakeFetch({}), previous)
        self.assertEqual(au_cdr.safe_removals(ctx, "Bank", {"au-cdr-bank-1", "au-cdr-bank-2", "au-cdr-bank-3"}),
                         {"au-cdr-bank-1", "au-cdr-bank-2", "au-cdr-bank-3"})
        self.assertEqual(au_cdr.safe_removals(ctx, "Bank", {f"au-cdr-bank-{n}" for n in range(4)}), set())
        self.assertTrue(ctx.messages)

    def test_complete_list_removes_missing_products_of_that_brand_only(self):
        removed = au_cdr.gone_ids(self.PREVIOUS, "CommBank", {"au-cdr-commbank-keep"}, [])
        self.assertEqual(removed, {"au-cdr-commbank-dropped"})


class CollectTests(unittest.TestCase):
    def routes(self, card_list):
        register = load("register")
        register["data"] = [brand for brand in register["data"] if brand["brandName"] in ("CommBank", "Ubank")]
        ubank_list = load("list_ubank_accounts")

        def version_6_only(body):
            return lambda headers: body if headers.get("x-v") == "6" else FetchError("406 detail", 406)

        return {
            au_cdr.REGISTER: register,
            au_cdr.list_url(CBA, "TRANS_AND_SAVINGS_ACCOUNTS"): load("list_cba_accounts"),
            au_cdr.list_url(CBA, "CRED_AND_CHRG_CARDS"): card_list,
            au_cdr.list_url(UBANK, "TRANS_AND_SAVINGS_ACCOUNTS"): ubank_list,
            au_cdr.list_url(UBANK, "CRED_AND_CHRG_CARDS"): {"data": {"products": []}, "links": {}},
            au_cdr.detail_url(CBA, "33557e367d324529b38813adfc655b55"): version_6_only(load("cba_smart_access")),
            au_cdr.detail_url(CBA, "ad22b1f0967349e8a5d586afe7f0d845"): load("cba_netbank_saver"),
            au_cdr.detail_url(CBA, "72f214498c7f47a98fe59b794e7c01ab"): load("cba_goalsaver"),
            au_cdr.detail_url(CBA, "5921439d2525442da3841a25572a740e"): FetchError("500 detail", 500),
            au_cdr.detail_url(UBANK, "1"): load("ubank_save"),
            au_cdr.detail_url(UBANK, "2"): load("ubank_spend"),
            # Ubank product 14 has no route: the fake answers 404 (Gone).
        }

    def test_collect_maps_and_retires_safely(self):
        previous = {
            "au-cdr-commbank-retired-product": {"provider": "CommBank"},
            "au-cdr-ubank-retired-product": {"provider": "Ubank"},
            "au-cdr-ubank-14": {"provider": "Ubank"},
            "au-cdr-westpac-australia-1": {"provider": "Westpac Australia"},
        }
        fetch = FakeFetch(self.routes(card_list=Blocked("403 cards")))
        ctx = FakeContext(fetch, previous)
        offers = list(au_cdr.collect(ctx))
        ids = {offer["id"] for offer in offers}
        self.assertIn("au-cdr-commbank-33557e367d324529b38813adfc655b55", ids)
        self.assertIn("au-cdr-ubank-1", ids)
        self.assertEqual({offer["category"] for offer in offers}, {"checking", "savings"})
        for offer in offers:
            validate(offer)
        # CommBank's card list failed: nothing of CommBank may be removed.
        # Ubank's lists loaded: a product missing from them is removed; product 14 is still
        # listed, so the 404 on its detail page is not proof that it is gone.
        self.assertEqual(ctx.removed, {"au-cdr-ubank-retired-product"})
        self.assertTrue(any("14 not found" in message for message in ctx.messages))
        # The detail call retried once with the older x-v after a 406, then kept using it.
        smart = [headers["x-v"] for url, headers in fetch.calls if url.endswith("33557e367d324529b38813adfc655b55")]
        self.assertEqual(smart, ["7", "6"])
        saver = [headers["x-v"] for url, headers in fetch.calls if url.endswith("ad22b1f0967349e8a5d586afe7f0d845")]
        self.assertEqual(saver, ["6"])

    def test_empty_or_odd_list_removes_nothing(self):
        previous = {"au-cdr-ubank-1": {"provider": "Ubank"}, "au-cdr-ubank-2": {"provider": "Ubank"},
                    "au-cdr-ubank-3": {"provider": "Ubank"}}
        for body in ({"data": {"products": []}, "links": {}}, {"data": {}}, {"error": "maintenance"}, []):
            routes = self.routes(card_list={"data": {"products": []}, "links": {}})
            routes[au_cdr.list_url(UBANK, "TRANS_AND_SAVINGS_ACCOUNTS")] = body
            ctx = FakeContext(FakeFetch(routes), previous)
            list(au_cdr.collect(ctx))
            self.assertEqual(ctx.removed, set(), body)

    def test_quick_mode_limits_requests(self):
        fetch = FakeFetch(self.routes(card_list={"data": {"products": []}, "links": {}}))
        list(au_cdr.collect(FakeContext(fetch)))
        self.assertLessEqual(len(fetch.calls), 40)


if __name__ == "__main__":
    unittest.main()
