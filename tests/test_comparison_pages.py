"""Offline tests for the comparison-pages source, on trimmed copies of real pages."""

import json
import unittest
from html import unescape
from pathlib import Path

from bankflux import model
from bankflux.http import Blocked, FetchError, Gone
from bankflux.sources import comparison_pages as cp
from bankflux.sources._tables import TableParser, normalize, read_page

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "comparison_pages"
HOMES = json.loads((ROOT / "curated" / "providers.json").read_text("utf-8"))
PROVIDERS = list(HOMES)

PAGES = {
    "mozo-cards.html": ("AU", "https://www.mozo.com.au/credit-cards"),
    "canrates-cards.html": ("CA", "https://canrates.ca/credit-cards"),
    "saver-ie.html": ("IE", "https://saver.ie/"),
    "detective-banque-livrets.html": (
        "FR", "https://www.detective-banque.fr/comparatif-de-livrets-depargne-trouver-la-meilleure-offre-en-ligne/"),
    "banks-guide.html": ("UK", "https://www.banks.guide/compare/current-accounts/"),
    "moneyvox-fees.html": ("FR", "https://www.moneyvox.fr/tarif-bancaire/comparatif/frais-tenue-compte-courant.php"),
    "finanztip-tagesgeld.html": ("DE", "https://www.finanztip.de/tagesgeld/"),
    "cnbc-savings.html": ("US", "https://www.cnbc.com/select/best-high-yield-savings-accounts-by-big-banks/"),
    "finder-uk-cards.html": ("UK", "https://www.finder.com/uk/credit-cards/no-annual-fee-credit-cards"),
    "comparabanques-cards.html": ("FR", "https://www.comparabanques.fr/index.php/carte-bancaire"),
    "usafinanceguides-cards.html": ("US", "https://usafinanceguides.org/compare-credit-cards/"),
    "switcher-ie.html": ("IE", "https://switcher.ie/current-accounts/"),
}


def html(name):
    return (FIXTURES / name).read_text("utf-8")


def offers(name, url=None, country=None):
    page_country, page_url = PAGES[name]
    return list(cp.page_offers(url or page_url, html(name), country or page_country, PROVIDERS, HOMES))


def by_id(items):
    return {offer["id"]: offer for offer in items}


class FixturePages(unittest.TestCase):
    def test_every_offer_is_valid_and_quotes_the_page(self):
        for name, (country, url) in PAGES.items():
            raw = TableParser(url)
            raw.feed(cp.fix_cp1252(html(name)))
            cells = {cell for table in raw.tables for row in table for cell in row}
            text = normalize(unescape(cp.fix_cp1252(html(name))))
            for offer in offers(name):
                with self.subTest(page=name, offer=offer["id"]):
                    model.validate(offer)
                    self.assertTrue(offer["id"].startswith(f"cmp-{country.lower()}-{offer['category']}-"))
                    self.assertEqual(offer["source"], {"id": "comparison-pages", "kind": "comparison", "url": url})
                    self.assertEqual(offer["currency"], cp.MARKETS[country]["currency"])
                    self.assertTrue(offer["note"].startswith(f"Terms reported by {cp.site_name(url)}"))
                    self.assertTrue(offer["note"].endswith("Check the provider before applying."))
                    self.assertLessEqual(set(offer["terms"]), set(model.TERMS[offer["category"]]))
                    self.assertEqual(set(offer["evidence"]), set(offer["terms"]))
                    for term, quote in offer["evidence"].items():
                        heading, _, cell = quote.partition(" | ")
                        if term == "access" and not cell:
                            continue  # opening-text excerpt
                        self.assertTrue(cell in cells or cell in text, (term, quote))

    def test_card_table_with_purchase_rate_and_foreign_fee(self):
        found = by_id(offers("canrates-cards.html"))
        card = found["cmp-ca-cards-bank-of-montreal-bmo-eclipse-visa-infinite-privilege-card"]
        self.assertEqual(card["provider"], "Bank of Montreal")
        self.assertEqual(card["terms"], {"annual_fee": 599.0, "apr": 21.99, "fx": "2.5%*"})
        self.assertEqual(card["evidence"]["annual_fee"], "Annual fee | $599")
        self.assertEqual(card["evidence"]["apr"], "Purchase rate | 21.99%")
        self.assertEqual(card["url"], "https://canrates.ca/credit-cards")
        self.assertEqual(len(found), 5)

    def test_provider_and_product_columns(self):
        found = by_id(offers("mozo-cards.html"))
        self.assertIn("cmp-au-cards-american-express-american-express-qantas-business-rewards-card", found)
        kogan = found["cmp-au-cards-kogan-money-kogan-money-credit-card-balance-transfer-offer"]
        self.assertEqual(kogan["terms"], {"annual_fee": 0.0, "apr": 21.99})
        self.assertEqual(kogan["evidence"]["apr"], "Purchase rate | 21.99% p.a.")

    def test_provider_only_column_keeps_known_provider_as_name(self):
        found = by_id(offers("switcher-ie.html"))
        self.assertEqual(found["cmp-ie-checking-aib-aib"]["terms"], {"fee": 6.0})
        self.assertEqual(found["cmp-ie-checking-aib-aib"]["evidence"], {"fee": "Cost per month | €6.00"})

    def test_savings_need_easy_access(self):
        found = offers("saver-ie.html")
        self.assertEqual([offer["id"] for offer in found], ["cmp-ie-savings-raisin-bluor-bank-demand-deposit"])
        offer = found[0]
        self.assertEqual(offer["terms"]["rate"], 2.25)
        self.assertIs(offer["terms"]["access"], True)
        self.assertTrue(offer["evidence"]["access"].startswith("Access | Instant access"))
        self.assertIn("Fixed", html("saver-ie.html"))  # fixed-term rows were present and skipped

    def test_livrets_count_as_easy_access(self):
        found = by_id(offers("detective-banque-livrets.html"))
        offer = found["cmp-fr-savings-fortuneo-fortuneo-livret"]
        self.assertEqual(offer["terms"], {"rate": 1.8, "access": True})
        self.assertEqual(offer["evidence"]["rate"], "Taux de base | 1,80 %")  # not the boosted rate

    def test_tagesgeld_access_only_on_a_tagesgeld_page(self):
        found = by_id(offers("finanztip-tagesgeld.html"))
        offer = found["cmp-de-savings-ayvens-bank-savings-account"]
        self.assertEqual(offer["terms"], {"rate": 2.3, "access": True})
        self.assertIn("Tagesgeld", offer["evidence"]["access"])
        self.assertEqual(offers("finanztip-tagesgeld.html", url="https://www.finanztip.de/sparen/"), [])

    def test_savings_accounts_in_a_fee_table_are_not_checking(self):
        found = by_id(offers("cnbc-savings.html"))
        self.assertEqual(list(found), ["cmp-us-checking-sofi-sofi-checking-and-savings"])
        self.assertNotIn("atm", found["cmp-us-checking-sofi-sofi-checking-and-savings"]["terms"])

    def test_banks_guide_layout_and_availability(self):
        found = by_id(offers("banks-guide.html"))
        offer = found["cmp-uk-checking-aib-bank-classic-account"]
        self.assertEqual((offer["provider"], offer["name"]), ("AIB Bank", "Classic Account"))
        self.assertEqual(offer["evidence"], {"fee": "Monthly fee | £0"})
        self.assertIn("Northern Ireland", offer["note"])

    def test_moneyvox_layout_reads_cp1252(self):
        self.assertIn("\x80", html("moneyvox-fees.html"))
        self.assertEqual(cp.fix_cp1252("30 \x80 (2,50 \x80 par mois)"), "30 € (2,50 € par mois)")
        found = by_id(offers("moneyvox-fees.html"))
        offer = found["cmp-fr-checking-boursobank-standard-current-account"]
        self.assertEqual(offer["terms"], {"fee": 0})
        self.assertEqual(offer["evidence"], {"fee": "Monthly fee | Gratuit"})

    def test_layout_that_stops_matching_reads_nothing(self):
        page = read_page("https://www.finder.com/uk/credit-cards/no-annual-fee-credit-cards",
                         "<table><tr><th>Bank</th><th>Account</th><th>Monthly fee</th></tr>"
                         "<tr><td>Wrong</td><td>Table</td><td>£1</td></tr></table>")
        self.assertEqual(page.tables, [])

    def test_comparabanques_reads_the_cost_without_the_condition(self):
        found = by_id(offers("comparabanques-cards.html"))
        self.assertEqual(found["cmp-fr-cards-fortuneo-fosfo"]["terms"], {"annual_fee": 36.0})
        self.assertEqual(found["cmp-fr-cards-fortuneo-world-elite"]["terms"], {"annual_fee": 200.0})
        self.assertEqual(len(found), 7)

    def test_finder_uses_row_attributes(self):
        found = by_id(offers("finder-uk-cards.html"))
        self.assertIn("cmp-uk-cards-118-118-money-118-118-money-guaranteed-rate-card", found)
        self.assertIn("cmp-uk-cards-m-s-bank-m-s-bank-transfer-plus-credit-card", found)

    def test_usafinanceguides_reads_issuer_from_small_text(self):
        found = by_id(offers("usafinanceguides-cards.html"))
        offer = found["cmp-us-cards-american-express-schwab-investor-card-from-american-express"]
        self.assertEqual(offer["terms"], {"annual_fee": 0.0})


class Rules(unittest.TestCase):
    def test_offer_id_matches_snapshot_format(self):
        self.assertEqual(cp.offer_id("UK", "checking", "AIB Bank", "Classic Account"),
                         "cmp-uk-checking-aib-bank-classic-account")
        self.assertEqual(cp.offer_id("FR", "savings", "BforBank", "BforBank Bfor+ 🏆"),
                         "cmp-fr-savings-bforbank-bforbank-bfor")
        long = cp.offer_id("US", "cards", "X" * 80, "y" * 80)
        self.assertLessEqual(len(long), 150)
        self.assertFalse(long.endswith("-"))

    def test_headings(self):
        self.assertEqual(cp.heading_field("Annual fee"), "cards")
        self.assertEqual(cp.heading_field("Monthly fee ↑"), "checking")
        self.assertEqual(cp.heading_field("Max rate"), None)
        self.assertEqual(cp.heading_field("Taux boosté"), None)
        self.assertEqual(cp.heading_field("Provider & account"), "product")
        self.assertIsNone(cp.table_columns(["Provider", "Annual fee", "$5"]))
        self.assertEqual(cp.table_columns(["Card", "Provider", "Annual fee", "Purchase rate"])[1], "cards")

    def test_cell_values(self):
        self.assertEqual(cp.cell_value("$0", "cards", "CAD"), 0.0)
        self.assertEqual(cp.cell_value("4,50 €", "checking", "EUR"), 4.5)
        self.assertEqual(cp.cell_value("Gratuit", "checking", "EUR"), 0)
        self.assertEqual(cp.cell_value("2.10% AER", "savings", "EUR"), 2.1)
        self.assertIsNone(cp.cell_value("$0 first year ($87 after)", "cards", "AUD"))
        self.assertIsNone(cp.cell_value("£5", "checking", "EUR"))
        self.assertIsNone(cp.extra_value("19.49%–29.24%", "Purchase APR", "percent"))
        self.assertEqual(cp.extra_value("29.1% APR variable", "Representative APR", "percent"), 29.1)

    def test_split_product(self):
        providers = ["American Express", "AIB", "Bank of Ireland"]
        self.assertEqual(cp.split_product("AIB - Click Visa", providers), ("AIB", "Click Visa"))
        self.assertEqual(cp.split_product("SimplyCash Card from American Express", providers),
                         ("American Express", "SimplyCash Card from American Express"))
        self.assertEqual(cp.split_product("British Airways American Express Credit Card", providers),
                         ("American Express", "British Airways American Express Credit Card"))
        self.assertEqual(cp.split_product("Platinum Card AIB", providers), None)
        self.assertEqual(cp.split_product("Zed Saver", providers, {"zed saver": "Zed Bank"}), ("Zed Bank", "Zed Saver"))

    def test_notice_and_fixed_savings_are_skipped(self):
        page = """<table><tr><th>Provider</th><th>Account</th><th>AER</th><th>Access</th></tr>
        <tr><td>Bank A</td><td>Easy Saver</td><td>3.10%</td><td>Instant access</td></tr>
        <tr><td>Bank B</td><td>95 Day Notice</td><td>4.00%</td><td>Instant access after notice</td></tr>
        <tr><td>Bank C</td><td>Saver</td><td>3.00%</td><td>Branch only</td></tr></table>"""
        found = list(cp.page_offers("https://example.org/savings", page, "UK", [], {}))
        self.assertEqual([offer["id"] for offer in found], ["cmp-uk-savings-bank-a-easy-saver"])
        self.assertEqual(found[0]["evidence"]["access"], "Access | Instant access")
        self.assertNotIn("withdrawals", found[0]["terms"])  # an access column is not a withdrawal limit
        self.assertEqual(found[0]["note"], "Terms reported by example.org. Check the provider before applying.")

    def test_promotional_and_waived_figures_are_skipped(self):
        page = """<table><tr><th>Provider</th><th>Card</th><th>Annual fee (first year)</th></tr>
        <tr><td>Bank A</td><td>Gold</td><td>$0</td></tr></table>"""
        self.assertEqual(list(cp.page_offers("https://example.org/", page, "US", [], {})), [])

    def test_provider_link_replaces_page_url(self):
        homes = {"Bank A": {"home": "https://www.bank-a.example/"}}
        page = """<table><tr><th>Provider</th><th>Account</th><th>Monthly fee</th></tr>
        <tr><td>Bank A</td><td><a href="https://bank-a.example/accounts/basic">Basic</a></td><td>£0</td></tr>
        <tr><td>Bank A</td><td><a href="/go/bank-a-plus">Plus</a></td><td>£3</td></tr></table>"""
        found = by_id(cp.page_offers("https://compare.example/accounts", page, "UK", list(homes), homes))
        self.assertEqual(found["cmp-uk-checking-bank-a-basic"]["url"], "https://bank-a.example/accounts/basic")
        self.assertEqual(found["cmp-uk-checking-bank-a-plus"]["url"], "https://compare.example/accounts")

    def test_json_ld_savings_need_access_evidence(self):
        items = [
            {"@type": "ListItem", "item": {"@type": "BankAccount", "name": "Instant Access Saver",
                                           "provider": {"name": "Bank A"},
                                           "interestRate": {"@type": "QuantitativeValue", "value": 4.1}}},
            {"@type": "ListItem", "item": {"@type": "BankAccount", "name": "Bonus Saver",
                                           "provider": {"name": "Bank B"}, "interestRate": 5.0}},
        ]
        page = ('<script type="application/ld+json">'
                + json.dumps({"@context": "https://schema.org", "@type": "ItemList", "itemListElement": items})
                + "</script><p>Savings rates</p>")
        found = list(cp.page_offers("https://example.org/savings", page, "UK", [], {}))
        self.assertEqual([offer["id"] for offer in found], ["cmp-uk-savings-bank-a-instant-access-saver"])
        self.assertEqual(found[0]["evidence"]["rate"], "interestRate | 4.1")

    def test_nested_tables_and_spans_are_ignored(self):
        page = read_page("https://example.org/", """<table><tr><th>Provider</th><th>Account</th></tr>
            <tr><td colspan="2">Sponsored</td></tr><tr><td>A</td><td><table><tr><td>x</td><td>y</td></tr></table></td></tr>
            <tr><td>B</td><td>Basic</td></tr></table>""")
        self.assertEqual([list(row) for row in page.tables[0]], [["Provider", "Account"], ["B", "Basic"]])


class FakeFetch:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def text(self, url):
        self.calls.append(url)
        result = self.pages[url]
        if isinstance(result, Exception):
            raise result
        return result


class FakeContext:
    def __init__(self, pages, curated_pages, quick=False, previous=None):
        self.fetch = FakeFetch(pages)
        self.quick = quick
        self.previous = previous or {}
        self.curated_pages = curated_pages
        self.logs = []
        self.removed = []

    def log(self, message):
        self.logs.append(message)

    def gone(self, offer_id):
        self.removed.append(offer_id)

    def curated(self, name):
        return self.curated_pages if name == "comparison-pages.json" else HOMES


class Collect(unittest.TestCase):
    def test_failing_pages_do_not_stop_the_source(self):
        ie_cards = "https://saver.ie/"
        pages = {
            "https://switcher.ie/current-accounts/": html("switcher-ie.html"),
            "https://thebanks.eu/compare-banking-products/current-accounts/Ireland": Blocked("403"),
            "https://example.org/gone": Gone("404"),
            "https://example.org/broken": FetchError("timeout"),
            ie_cards: html("saver-ie.html"),
        }
        ctx = FakeContext(pages, {"IE": list(pages)})
        found = list(cp.collect(ctx))
        self.assertEqual(len(found), 5)
        self.assertEqual(ctx.removed, [])
        self.assertEqual(len(ctx.fetch.calls), 5)
        self.assertTrue(any("blocked" in line for line in ctx.logs))

    def test_all_blocked_raises_blocked(self):
        pages = {"https://a.example/": Blocked("403"), "https://b.example/": Blocked("challenge")}
        with self.assertRaises(Blocked):
            list(cp.collect(FakeContext(pages, {"UK": list(pages)})))

    def test_nothing_readable_raises_fetch_error(self):
        pages = {"https://a.example/": Blocked("403"), "https://b.example/": FetchError("timeout")}
        with self.assertRaises(FetchError):
            list(cp.collect(FakeContext(pages, {"UK": list(pages)})))

    def test_quick_reads_first_page_of_three_countries(self):
        curated = {code: [f"https://{code.lower()}.example/1", f"https://{code.lower()}.example/2"]
                   for code in ("AU", "CA", "CH", "DE")}
        pages = {url: "<p>no tables</p>" for urls in curated.values() for url in urls}
        ctx = FakeContext(pages, curated, quick=True)
        self.assertEqual(list(cp.collect(ctx)), [])
        self.assertEqual(ctx.fetch.calls, ["https://au.example/1", "https://ca.example/1", "https://ch.example/1"])

    def test_duplicate_ids_across_pages_are_yielded_once(self):
        url = "https://switcher.ie/current-accounts/"
        pages = {url: html("switcher-ie.html"), url + "?copy": html("switcher-ie.html")}
        found = list(cp.collect(FakeContext(pages, {"IE": list(pages)})))
        self.assertEqual(len(found), len({offer["id"] for offer in found}))

    def test_offers_are_retired_only_by_their_page(self):
        good, failing, dropped = "https://switcher.ie/current-accounts/", "https://a.example/", "https://old.example/"
        known = {offer["id"] for offer in cp.collect(FakeContext({good: html("switcher-ie.html")}, {"IE": [good]}))}

        def old(offer_id, url):
            return {offer_id: {"id": offer_id, "source": {"url": url}}}
        previous = {**{offer_id: {"id": offer_id, "source": {"url": good}} for offer_id in known},
                    **old("cmp-ie-checking-junk-row", good), **old("cmp-ie-checking-kept", failing),
                    **old("cmp-ch-savings-orphan", dropped)}
        pages = {good: html("switcher-ie.html"), failing: FetchError("timeout")}
        ctx = FakeContext(pages, {"IE": [good, failing]}, previous=previous)
        list(cp.collect(ctx))
        self.assertEqual(sorted(ctx.removed), ["cmp-ch-savings-orphan", "cmp-ie-checking-junk-row"])

    def test_a_page_with_far_fewer_rows_retires_nothing(self):
        url = "https://switcher.ie/current-accounts/"
        previous = {f"cmp-ie-checking-x-{n}": {"id": f"cmp-ie-checking-x-{n}", "source": {"url": url}} for n in range(20)}
        ctx = FakeContext({url: html("switcher-ie.html")}, {"IE": [url]}, previous=previous)
        list(cp.collect(ctx))
        self.assertEqual(ctx.removed, [])


if __name__ == "__main__":
    unittest.main()
