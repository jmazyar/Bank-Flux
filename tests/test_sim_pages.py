"""Offline tests for the SIM page adapter, on trimmed copies of real pages."""

import json
import unittest
from pathlib import Path
from unittest import mock

from bankflux import CURATED
from bankflux.http import Blocked, Gone
from bankflux.model import normalise, validate
from bankflux.sources import sim_pages as S

FIXTURES = Path(__file__).parent / "fixtures" / "sim_pages"
REGISTRY = {page["url"]: page for page in json.loads((CURATED / "sim-pages.json").read_text("utf-8"))["pages"]}

PAGES = {
    "monpetitforfait": "https://www.monpetitforfait.com/comparateur-forfaits-mobiles",
    "giffgaff": "https://www.giffgaff.com/sim-only-deals",
    "visible": "https://www.visible.com/plans",
    "circles": "https://www.circles.life/sg/plans/",
    "lyca-ie": "https://www.lycamobile.ie/en/bundles/",
    "felix": "https://www.felixmobile.com.au/",
    "whistleout-au": "https://www.whistleout.com.au/MobilePhones/Search",
    "whistleout-ca": "https://www.whistleout.ca/CellPhones/Search",
    "glimp": "https://www.glimp.co.nz/mobile-plans/prepaid",
    "simde": "https://www.sim.de/",
    "o2": "https://www.o2online.de/tarife/",
    "blau": "https://www.blau.de/",
    "alditalk": "https://www.alditalk.de/",
    "klarmobil": "https://www.klarmobil.de/",
    "otelo": "https://www.otelo.de/handytarife",
}


def parse(name):
    page = REGISTRY[PAGES[name]]
    return {offer["id"]: offer for offer in S.parse_page(page, (FIXTURES / f"{name}.html").read_text("utf-8"))}


class TextFacts(unittest.TestCase):
    def test_data(self):
        self.assertEqual(S.parse_data("25 GB, Unlimited Calls and Text"), (25.0, False))
        self.assertEqual(S.parse_data("100 Go"), (100.0, False))
        self.assertEqual(S.parse_data("250MB"), (0.25, False))
        self.assertEqual(S.parse_data("Illimitées"), (None, True))
        self.assertEqual(S.parse_data("Unlimitiert surfen und telefonieren innerhalb der Schweiz"), (None, True))
        self.assertEqual(S.parse_data("Unlimited data, talk, and text"), (None, True))
        self.assertEqual(S.parse_data("No"), (0.0, False))
        self.assertEqual(S.parse_data("5G 500GB $8.00/month."), (500.0, False))
        self.assertEqual(S.parse_data("Unlimited Calls and Text"), (None, None))

    def test_german_thousands_and_unlimited(self):
        self.assertEqual(S.parse_data("1.000 MB Datenvolumen"), (1.0, False))  # was 0.001 GB
        self.assertEqual(S.parse_data("1,5 GB"), (1.5, False))
        self.assertEqual(S.parse_data("Datenvolumen unbegrenzt"), (None, True))
        self.assertEqual(S.parse_minutes("1.000 Minuten in alle dt. Netze"), (1000, True))

    def test_minutes(self):
        self.assertEqual(S.parse_minutes("6 GB, Unlimited Calls and Text"), (None, True))
        self.assertEqual(S.parse_minutes("Illimités"), (None, True))
        self.assertEqual(S.parse_minutes("5GB 4G & 5G Data,1000 UK minutes,1000 UK texts"), (1000, True))
        self.assertEqual(S.parse_minutes("Deutschland Allnet-Flat Telefonie & SMS"), (None, True))
        self.assertEqual(S.parse_minutes("20 GB"), (None, False))

    def test_contract(self):
        self.assertEqual(S.parse_contract("giffgaff SIM - 6 GB for £8 - 18 Month Contract"), 18)
        self.assertEqual(S.parse_contract("Sans engagement"), 0)
        self.assertEqual(S.parse_contract("Laufzeit 24 Monate"), 24)
        self.assertEqual(S.parse_contract("giffgaff SIM - 2 GB for £6 - Monthly Rolling"), 0)
        self.assertEqual(S.parse_contract("Unlimited Data 12-Month Plan"), 12)
        self.assertIsNone(S.parse_contract("Allnet Flat 20 GB"))

    def test_contract_terms(self):
        self.assertEqual(S.parse_contract("1 Monat Laufzeit"), 0)  # as _term_months and the embedded reader say
        self.assertEqual(S.parse_contract("1 month contract"), 0)
        self.assertEqual(S.parse_contract("Forfait 24 mois d'engagement"), 24)
        self.assertEqual(S.parse_contract("12 meses de permanencia"), 12)

    def test_promo(self):
        self.assertEqual(S.parse_promo("12,99 €/mois pendant 12 mois puis 19,99 €/mois, sans engagement."), (12.99, 12, 19.99))
        self.assertEqual(S.parse_promo("Promo $10.99 for first month, then $18.00/month."), (10.99, 1, 18.0))
        self.assertEqual(S.parse_promo("$ 12 .00/mth for first 6 mths, then $23/mth"), (None, 6, 23.0))
        self.assertEqual(S.parse_promo("$ 30 .00 Per 1 Month Renewal $15/mth for first 3 mths"), (15.0, 3, None))
        self.assertEqual(S.parse_promo("17,99 €/mois, sans engagement"), (None, None, None))

    def test_promo_word_counts(self):
        self.assertEqual(S.parse_promo("$20/mth for the first three months, then $30/mth"), (20.0, 3, 30.0))
        self.assertEqual(S.parse_promo("$10 for first year, then $20"), (10.0, None, 20.0))

    def test_jsonld_billing_period(self):
        self.assertEqual(S._period({"unitText": "per 28 days"}), 28)  # was 30
        self.assertEqual(S._period({"billingDuration": "P28D"}), 28)
        self.assertEqual(S._period({"unitCode": "WEE", "billingDuration": 4}), 28)
        self.assertEqual(S._period({"unitCode": "MON", "billingDuration": {"value": 12, "unitCode": "MON"}}), 30)
        self.assertEqual(S._period({"unitText": "year"}), 365)

    def test_flags_and_roaming(self):
        self.assertTrue(S.parse_five_g("Technologie: 5G+"))
        self.assertFalse(S.parse_five_g("Technologie: 4G"))
        self.assertIsNone(S.parse_five_g("Allnet Flat"))
        self.assertTrue(S.parse_esim("Lyca Unlimited eSIM available"))
        self.assertEqual(S.parse_roaming("Data en UE: 40 Go EU"), "40 GB in the EU")
        self.assertEqual(S.parse_roaming("Unlimited National calls & text23GB EU, Ukraine & Moldova roaming data"), "23 GB in the EU")

    def test_select(self):
        data = {"a": {"b": [{"c": 1}, {"c": 2}]}}
        self.assertEqual(S.select(data, "a.b[*].c"), [1, 2])
        self.assertEqual(S.select(data, "a.b[1].c"), [2])
        self.assertEqual(S.select(data, "a.x[*]"), [])

    def test_offer_id(self):
        self.assertEqual(S.offer_id("UK", "giffgaff", "giffgaff SIM - 25 GB"), "sim-uk-giffgaff-sim-25-gb")
        self.assertEqual(S.offer_id("US", "Visible", "Visible+ Plan (Monthly)"), "sim-us-visible-plus-plan-monthly")
        self.assertLessEqual(len(S.offer_id("FR", "x" * 100, "y" * 100)), 150)


class Pages(unittest.TestCase):
    def assertValid(self, offers):
        self.assertTrue(offers)
        for offer in offers.values():
            validate(normalise(json.loads(json.dumps(offer))))
            self.assertRegex(offer["id"], r"^sim-[a-z]{2}-[a-z0-9-]+$")
            self.assertEqual(offer["category"], "sim")
            self.assertEqual(offer["source"]["id"], "sim-pages")

    def test_monpetitforfait_jsonld(self):
        offers = parse("monpetitforfait")
        self.assertValid(offers)
        self.assertNotIn("sim-fr-lycamobile-forfait-lyca-150-go", offers)  # Lyca FR comes from its own page
        free = offers["sim-fr-free-mobile-forfait-free-120-go"]
        self.assertEqual(free["provider"], "Free mobile")
        self.assertEqual(free["source"]["kind"], "comparison")
        terms = free["terms"]
        self.assertEqual((terms["monthly"], terms["promo_months"], terms["price_after_promo"]), (12.99, 12, 19.99))
        self.assertEqual((terms["data_gb"], terms["contract_months"], terms["five_g"]), (120.0, 0, True))
        self.assertEqual(terms["roaming"], "30 GB in the EU")
        auchan = offers["sim-fr-auchan-telecom-130-go"]["terms"]
        self.assertEqual((auchan["monthly"], auchan["promo_months"]), (8.99, 0))  # strikethrough price ignored
        nrj = offers["sim-fr-nrj-mobile-5g-illimitee"]["terms"]
        self.assertTrue(nrj["unlimited"])
        self.assertIsNone(nrj["data_gb"])

    def test_giffgaff_related_products(self):
        offers = parse("giffgaff")
        self.assertValid(offers)
        self.assertEqual(len(offers), 4)  # the main product repeats a related one
        contract = offers["sim-uk-giffgaff-sim-25-gb-for-10-18-month-contract"]
        self.assertEqual(contract["url"], "https://www.giffgaff.com/sim-only-deals/10pound-contract-plan")
        self.assertEqual((contract["terms"]["contract_months"], contract["terms"]["data_gb"]), (18, 25.0))
        payg = offers["sim-uk-giffgaff-sim-1-gb-for-6-payg"]["terms"]
        self.assertEqual((payg["prepaid"], payg["contract_months"]), (True, 0))

    def test_visible_offer_catalog(self):
        offers = parse("visible")
        self.assertValid(offers)
        monthly = offers["sim-us-visible-plus-plan-monthly"]["terms"]
        self.assertEqual((monthly["monthly"], monthly["period_days"], monthly["unlimited"]), (35.0, 30, True))
        annual = offers["sim-us-visible-plan-annual"]["terms"]
        self.assertEqual((annual["monthly"], annual["period_days"]), (275.0, 365))

    def test_circles_promo_from_description(self):
        offers = parse("circles")
        self.assertValid(offers)
        plus = offers["sim-sg-circles-life-circles-plus"]
        self.assertEqual(plus["currency"], "SGD")
        self.assertEqual((plus["terms"]["monthly"], plus["terms"]["promo_months"], plus["terms"]["price_after_promo"]), (10.99, 1, 18.0))
        self.assertEqual(offers["sim-sg-circles-life-circles-core"]["terms"]["data_gb"], 500.0)

    def test_lyca_nextdata(self):
        offers = parse("lyca-ie")
        self.assertValid(offers)
        plan = offers["sim-ie-lyca-mobile-ireland-plus"]["terms"]
        self.assertEqual((plan["monthly"], plan["period_days"], plan["data_gb"]), (9.0, 28, 30.0))
        self.assertEqual((plan["prepaid"], plan["contract_months"]), (True, 0))
        self.assertTrue(offers["sim-ie-lyca-mobile-lyca-unlimited"]["terms"]["unlimited"])

    def test_felix_nextdata_promo(self):
        offers = parse("felix")
        self.assertValid(offers)
        offer = offers["sim-au-felix-mobile-25gb"]
        self.assertEqual((offer["terms"]["monthly"], offer["terms"]["promo_months"], offer["terms"]["price_after_promo"]), (15.0, 3, 30.0))
        self.assertIn("FELIX50", offer["note"])
        self.assertEqual(offer["url"], "https://felixmobile.com.au/plan/25gb-mobile-plan")

    def test_whistleout_au(self):
        offers = parse("whistleout-au")
        self.assertValid(offers)
        self.assertFalse([key for key in offers if "aldi" in key])  # starter packs are one-off prices
        self.assertFalse([key for key in offers if "felix" in key])  # felix comes from its own page
        spintel = offers["sim-au-spintel-23-mobile-plan"]["terms"]
        self.assertEqual((spintel["monthly"], spintel["promo_months"], spintel["price_after_promo"]), (12.0, 6, 23.0))
        onepass = offers["sim-au-onepass-mobile-28day-plan-15gb"]["terms"]
        self.assertEqual((onepass["period_days"], onepass["prepaid"], onepass["price_after_promo"]), (28, True, 25.0))

    def test_whistleout_ca(self):
        offers = parse("whistleout-ca")
        self.assertValid(offers)
        self.assertEqual(len(offers), 2)  # the repeated row is dropped
        fizz = offers["sim-ca-fizz-unlimited-alberta-minutes-custom-plan"]
        self.assertEqual(fizz["name"], "Unlimited Minutes Plan (Alberta)")
        self.assertEqual((fizz["terms"]["setup_fee"], fizz["terms"]["data_gb"], fizz["terms"]["contract_months"]), (15.0, 0.0, 0))
        self.assertIn("sales tax", fizz["note"])
        fido = offers["sim-ca-fido-30-unlimited-talk-text-plan-qc"]
        self.assertEqual(fido["terms"]["contract_months"], 24)
        self.assertIn("Auto-Pay", fido["note"])

    def test_glimp_cards(self):
        offers = parse("glimp")
        self.assertValid(offers)
        plan = offers["sim-nz-2degrees-8-pay-monthly"]
        self.assertEqual((plan["terms"]["monthly"], plan["terms"]["data_gb"], plan["terms"]["minutes"]), (7.74, 0.15, 100))
        self.assertIn("31-day", plan["note"])

    def test_tarifbox_terms(self):
        offers = parse("simde")
        self.assertValid(offers)
        self.assertEqual(len(offers), 4)
        long = offers["sim-de-sim-de-allnet-flat-20-plus-5-gb-24m"]["terms"]
        self.assertEqual((long["monthly"], long["contract_months"], long["setup_fee"]), (6.99, 24, 0.0))
        self.assertEqual((long["data_gb"], long["five_g"], long["esim"]), (25.0, True, True))
        flex = offers["sim-de-sim-de-allnet-flat-20-plus-5-gb-0m"]["terms"]
        self.assertEqual((flex["contract_months"], flex["setup_fee"]), (0, 9.99))
        unlimited = offers["sim-de-sim-de-unlimited-1-gb-on-demand-40-gb-24m"]
        self.assertEqual((unlimited["terms"]["unlimited"], unlimited["terms"]["data_gb"]), (True, None))
        self.assertIn("40 GB high-speed", unlimited["note"])

    def test_telefonica_o2(self):
        offers = parse("o2")
        self.assertValid(offers)
        s = offers["sim-de-o2-mobile-s-24m"]["terms"]
        self.assertEqual((s["monthly"], s["contract_months"], s["setup_fee"], s["data_gb"]), (19.99, 24, 39.99, 15.0))
        self.assertEqual(offers["sim-de-o2-mobile-s-flex-0m"]["terms"]["contract_months"], 0)
        promo = offers["sim-de-o2-mobile-on-demand-m-24m"]["terms"]  # slashed price ignored
        self.assertEqual((promo["monthly"], promo["promo_months"], promo["price_after_promo"]), (20.99, 24, 29.99))
        self.assertIsNone(promo["setup_fee"])  # the fee is shown struck through

    def test_telefonica_blau(self):
        offers = parse("blau")
        self.assertValid(offers)
        flex = offers["sim-de-blau-allnet-s-flex-0m"]
        self.assertEqual(flex["terms"]["data_gb"], 20.0)  # 'Statt 15 GB 20 GB'
        self.assertEqual((flex["terms"]["contract_months"], flex["terms"]["setup_fee"]), (0, 0.0))
        self.assertEqual(flex["url"], "https://www.blau.de/e-shop/tarif/blau-allnet-s-flex")
        self.assertEqual(offers["sim-de-blau-allnet-s-24m"]["terms"]["contract_months"], 24)

    def test_alditalk_prepaid(self):
        offers = parse("alditalk")
        self.assertValid(offers)
        s = offers["sim-de-aldi-talk-tarif-s"]
        self.assertEqual((s["terms"]["monthly"], s["terms"]["period_days"], s["terms"]["prepaid"]), (9.99, 28, True))
        self.assertEqual((s["terms"]["unlimited"], s["terms"]["setup_fee"], s["terms"]["five_g"]), (True, 0.99, True))
        self.assertIn("25 GB", s["note"])

    def test_klarmobil_tabs(self):
        offers = parse("klarmobil")
        self.assertValid(offers)
        long = offers["sim-de-klarmobil-allnet-flat-20-gb-24m"]["terms"]
        self.assertEqual((long["monthly"], long["contract_months"], long["data_gb"], long["setup_fee"]), (9.99, 24, 20.0, 0.0))
        self.assertIn("21.99", offers["sim-de-klarmobil-allnet-flat-20-gb-24m"]["note"])
        self.assertEqual(offers["sim-de-klarmobil-allnet-flat-20-gb-0m"]["terms"]["contract_months"], 0)

    def test_otelo_state_in_cents(self):
        offers = parse("otelo")
        self.assertValid(offers)
        self.assertFalse([key for key in offers if "young" in key])
        classic = offers["sim-de-otelo-allnet-flat-classic"]
        self.assertEqual((classic["terms"]["monthly"], classic["terms"]["setup_fee"], classic["terms"]["contract_months"]), (19.99, 39.99, 24))
        self.assertEqual((classic["terms"]["data_gb"], classic["terms"]["five_g"]), (50.0, True))
        self.assertEqual(classic["url"], "https://www.otelo.de/handytarife/smartphone-tarife/allnet-flat-classic")

    def test_german_text(self):
        self.assertEqual(S._euro("0,– € Bereitstellungspreis"), 0.0)
        self.assertEqual(S._euro("9,99 €"), 9.99)
        self.assertEqual(S._euro("9.99 €"), 9.99)  # was 99.0
        self.assertEqual(S._euro("1.234,50 €"), 1234.5)  # was 234.5
        self.assertEqual(S._euro("ab 19,9 €"), 19.9)
        self.assertEqual(S._term_months("24 Monate"), 24)
        self.assertEqual(S._term_months("1 Monat"), 0)
        self.assertEqual(S._term_months("Monatlich kündbar"), 0)
        self.assertEqual(S.select({"a": {"x": {"b": 1}, "y": {"b": 2}}}, "a[*].b"), [1, 2])

    def test_glimp_scales_data_of_long_plans(self):
        offers = parse("glimp")
        kogan = offers["sim-nz-kogan-bigger-365d"]  # 150 GB for 365 days at a 30-day equivalent price
        self.assertEqual((kogan["terms"]["monthly"], kogan["terms"]["data_gb"]), (20.0, 12.33))
        self.assertIn("150 GB per 365 days", kogan["note"])
        self.assertEqual(offers["sim-nz-2degrees-8-pay-monthly"]["terms"]["data_gb"], 0.15)  # 31 days: as stated

    def test_embedded_period_units(self):
        plans = [{"name": "Four weeks", "price": 10, "validity": 4, "validityUnit": "weeks"},
                 {"name": "Two years", "price": 100, "validity": 2, "validityUnit": "years"}]
        page = '<script id="__NEXT_DATA__">%s</script>' % json.dumps({"plans": plans})
        spec = {"path": "plans[*]", "fields": {"name": "name", "price": "price", "period": "validity",
                                               "period_unit": "validityUnit"}}
        self.assertEqual([plan["period_days"] for plan in S.extract_embedded(page, spec)], [28, 730])

    def test_whistleout_weekly_renewal(self):
        row = ('<div class="results-item" data-supplier="Tester" data-product-name="Four Weekly" '
               'data-total-price="$20 Per 4 Week Renewal" data-data="10GB"> Prepaid (Tester) </div>')
        plans = S.extract_whistleout(row, "https://www.whistleout.com.au/MobilePhones/Search")
        self.assertEqual([(plan["price"], plan["period_days"], plan["prepaid"]) for plan in plans], [(20.0, 28, True)])

    def test_alditalk_on_demand_near_the_top(self):
        # the "unlimited on demand" line sits before the first tariff, less than 3000 characters into the page
        page = ('<p>Unendlich oft 1 GB nachbuchen</p><div id="PlusTarifSGB">25 GB</div>'
                '<div id="PlusTarifS"><span itemprop="price" content="9.99"></span> / 4 Wochen</div>' + " " * 5000)
        plan, = S.extract_alditalk(page, "https://www.alditalk.de/")
        self.assertEqual((plan["data_text"], plan["period_days"]), ("unlimited data", 28))

    def test_ids_do_not_depend_on_page_order(self):
        page = {"country": "DE", "url": "https://example.de/", "method": "html", "cards": "test",
                "kind": "provider", "provider": "Tester"}
        flex = {"name": "Allnet", "price": 9.99, "contract_months": 0}
        long = {"name": "Allnet", "price": 7.99, "contract_months": 24}

        def ids(plans):
            with mock.patch.dict(S.CARD_PARSERS, {"test": lambda html, url: [dict(plan) for plan in plans]}):
                return {offer["id"]: offer["terms"]["monthly"] for offer in S.parse_page(page, "")}

        self.assertEqual(ids([flex, long]), {"sim-de-tester-allnet-0m": 9.99, "sim-de-tester-allnet-24m": 7.99})
        self.assertEqual(ids([long, flex]), ids([flex, long]))
        self.assertEqual(ids([long]), {"sim-de-tester-allnet": 7.99})

    def test_registry(self):
        for page in REGISTRY.values():
            self.assertIn(page["country"], {"AU", "CA", "CH", "DE", "ES", "FR", "HK", "IE", "NZ", "SG", "UK", "US"})
            self.assertIn(page["method"], ("jsonld", "nextdata", "html"))
            if page.get("status", "active") == "active":
                self.assertIn(page.get("kind"), ("provider", "comparison"))


class FakeFetch:
    def __init__(self, pages):
        self.pages = pages

    def text(self, url):
        result = self.pages[url]
        if isinstance(result, Exception):
            raise result
        return result


class FakeCtx:
    def __init__(self, registry, pages, previous=None, quick=False):
        self.fetch = FakeFetch(pages)
        self.quick = quick
        self.previous = previous or {}
        self.removed, self.logs = set(), []
        self._registry = registry

    def log(self, message):
        self.logs.append(message)

    def gone(self, offer_id):
        self.removed.add(offer_id)

    def curated(self, name):
        return self._registry


class Collect(unittest.TestCase):
    def setUp(self):
        self.felix = REGISTRY[PAGES["felix"]]
        self.lyca = REGISTRY[PAGES["lyca-ie"]]
        self.felix_html = (FIXTURES / "felix.html").read_text("utf-8")
        self.old = {"sim-au-felix-mobile-old": {"source": {"url": self.felix["url"]}},
                    "sim-au-felix-mobile-25gb": {"source": {"url": self.felix["url"]}}}

    def test_gone_only_when_the_plan_page_answers_404(self):
        source = {"url": self.felix["url"]}
        old = {"sim-au-felix-mobile-25gb": {"source": source},
               "sim-au-felix-mobile-old": {"url": "https://felixmobile.com.au/plan/old", "source": source},
               "sim-au-felix-mobile-moved": {"url": "https://felixmobile.com.au/plan/moved", "source": source}}
        pages = {self.felix["url"]: self.felix_html, "https://felixmobile.com.au/plan/old": Gone("404"),
                 "https://felixmobile.com.au/plan/moved": "<html>still sold</html>"}
        ctx = FakeCtx({"pages": [self.felix]}, pages, previous=old)
        offers = list(S.collect(ctx))
        self.assertEqual(len(offers), 2)
        self.assertEqual(ctx.removed, {"sim-au-felix-mobile-old"})

    def test_missing_plans_are_kept_without_confirmation(self):
        # previously every plan missing from a page was retired, even on comparison pages
        ctx = FakeCtx({"pages": [self.felix]}, {self.felix["url"]: self.felix_html}, previous=self.old)  # no plan page
        self.assertEqual(len(list(S.collect(ctx))), 2)
        self.assertEqual(ctx.removed, set())
        listed = {"sim-au-felix-mobile-old": {"url": self.felix["url"], "source": {"url": self.felix["url"]}}}
        ctx = FakeCtx({"pages": [self.felix]}, {self.felix["url"]: self.felix_html}, previous=listed)
        self.assertEqual(len(list(S.collect(ctx))), 2)
        self.assertEqual(ctx.removed, set())
        comparison = dict(self.felix, kind="comparison")
        old = {"sim-au-felix-mobile-old": {"url": "https://felixmobile.com.au/plan/old", "source": {"url": self.felix["url"]}}}
        pages = {self.felix["url"]: self.felix_html, "https://felixmobile.com.au/plan/old": Gone("404")}
        ctx = FakeCtx({"pages": [comparison]}, pages, previous=old)
        list(S.collect(ctx))
        self.assertEqual(ctx.removed, set())

    def test_unexpected_fetch_error_does_not_fail_the_source(self):
        pages = {self.felix["url"]: ValueError("bad gzip"), self.lyca["url"]: (FIXTURES / "lyca-ie.html").read_text("utf-8")}
        ctx = FakeCtx({"pages": [self.felix, self.lyca]}, pages)
        self.assertEqual(len(list(S.collect(ctx))), 4)

    def test_no_gone_when_page_moved_or_empty(self):
        ctx = FakeCtx({"pages": [self.felix]}, {self.felix["url"]: Gone("404")}, previous=self.old)
        self.assertEqual(list(S.collect(ctx)), [])
        self.assertEqual(ctx.removed, set())
        ctx = FakeCtx({"pages": [self.felix]}, {self.felix["url"]: "<html></html>"}, previous=self.old)
        self.assertEqual(list(S.collect(ctx)), [])
        self.assertEqual(ctx.removed, set())

    def test_one_blocked_page_does_not_fail_the_source(self):
        pages = {self.felix["url"]: Blocked("403"), self.lyca["url"]: (FIXTURES / "lyca-ie.html").read_text("utf-8")}
        ctx = FakeCtx({"pages": [self.felix, self.lyca]}, pages)
        self.assertEqual(len(list(S.collect(ctx))), 4)

    def test_all_blocked_raises(self):
        ctx = FakeCtx({"pages": [self.felix]}, {self.felix["url"]: Blocked("403")})
        with self.assertRaises(Blocked):
            list(S.collect(ctx))

    def test_inactive_pages_are_skipped(self):
        skipped = dict(self.felix, status="blocked")
        ctx = FakeCtx({"pages": [skipped]}, {})
        self.assertEqual(list(S.collect(ctx)), [])


if __name__ == "__main__":
    unittest.main()
