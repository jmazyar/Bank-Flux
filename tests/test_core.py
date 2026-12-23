import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from bankflux.model import Invalid, effective_monthly, normalise, number, validate
from bankflux.store import Store
from bankflux.sources.official_pages import missing_phrases, page_text


def offer(**changes):
    base = {
        "id": "test-de-checking-bank-giro", "country": "DE", "category": "checking",
        "provider": "Bank", "name": "Giro", "url": "https://bank.example/giro",
        "currency": "EUR", "terms": {"fee": 4.9}, "source": {"id": "test", "kind": "provider"},
    }
    base.update(changes)
    return base


class ModelTest(unittest.TestCase):
    def test_fee_inclusive_apr_is_dropped_not_the_card(self):
        card = offer(category="cards", terms={"annual_fee": 650, "apr": 685.3})
        self.assertEqual(validate(card)["terms"], {"annual_fee": 650})

    def test_number(self):
        self.assertEqual(number("4,90 €"), 4.9)
        self.assertEqual(number("£1,234"), 1234)
        self.assertEqual(number("1.234,50"), 1234.5)
        self.assertEqual(number("1.1E-2"), 0.011)
        self.assertIsNone(number("nan"))
        self.assertIsNone(number("free"))

    def test_effective_monthly_counts_promo_and_setup(self):
        terms = {"monthly": 5, "promo_months": 6, "price_after_promo": 10, "setup_fee": 24, "contract_months": 24}
        self.assertEqual(effective_monthly(terms), round((5 * 6 + 10 * 18 + 24) / 24, 2))

    def test_effective_monthly_scales_28_day_billing(self):
        self.assertAlmostEqual(effective_monthly({"monthly": 28, "period_days": 28}), 30.44, places=2)

    def test_esim_price_per_gb(self):
        result = normalise(offer(category="esim", currency="USD", terms={"price": 10.8, "data_gb": 5}), {"USD": 1.08})
        self.assertEqual(result["terms"]["price_eur"], 10.0)
        self.assertEqual(result["terms"]["price_per_gb_eur"], 2.0)

    def test_validate_drops_unknown_terms_and_rejects_bad_values(self):
        clean = validate(offer(terms={"fee": 1, "made_up": 3}))
        self.assertEqual(clean["terms"], {"fee": 1})
        with self.assertRaises(Invalid):
            validate(offer(id="Bad Id"))
        with self.assertRaises(Invalid):
            validate(offer(category="savings", terms={"rate": 40}))


class StoreTest(unittest.TestCase):
    def test_merge_never_deletes_without_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.merge([offer(), offer(id="test-de-checking-other", name="Other")], stamp="2026-01-01T00:00:00+00:00")
            # Next run returns only one offer: the other must stay untouched.
            counts, _ = store.merge([offer(terms={"fee": 5.9})], stamp="2026-01-02T00:00:00+00:00")
            self.assertEqual(counts["changed"], 1)
            other = store.offers["test-de-checking-other"]
            self.assertEqual(other["last_confirmed"], "2026-01-01T00:00:00+00:00")
            changed = store.offers["test-de-checking-bank-giro"]
            self.assertEqual(changed["first_seen"], "2026-01-01T00:00:00+00:00")
            self.assertEqual(changed["last_changed"], "2026-01-02T00:00:00+00:00")
            # Only an explicit confirmation removes an offer.
            counts, _ = store.merge([], gone=["test-de-checking-other"])
            self.assertEqual(counts["removed"], 1)
            store.save()
            saved = json.loads((Path(folder) / "checking" / "DE.json").read_text())
            self.assertEqual([item["id"] for item in saved["offers"]], ["test-de-checking-bank-giro"])

    def test_unchanged_offer_keeps_last_changed(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.merge([offer()], stamp="2026-01-01T00:00:00+00:00")
            counts, _ = store.merge([offer()], stamp="2026-01-05T00:00:00+00:00")
            self.assertEqual(counts["confirmed"], 1)
            saved = store.offers["test-de-checking-bank-giro"]
            self.assertEqual(saved["last_changed"], "2026-01-01T00:00:00+00:00")
            self.assertEqual(saved["last_confirmed"], "2026-01-05T00:00:00+00:00")


class OfficialPagesTest(unittest.TestCase):
    def test_phrases_are_matched_on_visible_text(self):
        text = page_text("<html><script>no monthly fee</script><p>No&nbsp;monthly   <b>fee</b> at all</p></html>")
        self.assertEqual(missing_phrases(text, ["No monthly fee"]), [])
        self.assertEqual(missing_phrases(page_text("<script>no monthly fee</script>"), ["No monthly fee"]), ["No monthly fee"])


class SiteTest(unittest.TestCase):
    def test_build_writes_pages(self):
        from bankflux.site.build import build
        with tempfile.TemporaryDirectory() as folder:
            out = build(Path(folder) / "dist")
            self.assertTrue((out / "index.html").is_file())
            self.assertTrue((out / "de" / "accounts" / "index.html").is_file())
            self.assertTrue((out / "esim" / "jp" / "index.html").is_file())
            self.assertIn("<urlset", (out / "sitemap.xml").read_text())
            self.assertIn("Data last updated", (out / "index.html").read_text())
            out = build(out)  # a folder it made itself may be rebuilt

    def test_build_refuses_foreign_folders(self):
        from bankflux.site.build import prepare
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "notes.txt").write_text("keep me")
            with self.assertRaises(SystemExit):
                prepare(folder)
            self.assertTrue((Path(folder) / "notes.txt").is_file())

    def test_comparison_copies_of_official_offers_are_hidden(self):
        from bankflux.site.build import without_duplicates
        official = offer(id="uk-openbanking-hsbc-1", provider="HSBC UK", name="Bank Account",
                         source={"id": "uk", "kind": "official"})
        copy = offer(id="cmp-uk-checking-hsbc", provider="HSBC UK", name="HSBC UK Bank Account",
                     source={"id": "cmp", "kind": "comparison"})
        other = offer(id="cmp-uk-checking-hsbc-premier", provider="HSBC UK", name="Premier Account",
                      source={"id": "cmp", "kind": "comparison"})
        kept = [item["id"] for item in without_duplicates([official, copy, other])]
        self.assertEqual(kept, ["uk-openbanking-hsbc-1", "cmp-uk-checking-hsbc-premier"])

    def test_provider_logos_need_an_exact_name(self):
        from bankflux.site.providers import key
        self.assertEqual(key("Heartland Bank"), key("Heartland"))
        self.assertEqual(key("HSBC UK Bank plc"), key("hsbc uk"))
        self.assertNotEqual(key("First Direct"), key("First National Bank of Omaha"))

    def test_text_numbers_rank_and_links_are_checked(self):
        from bankflux.site.offers import SORTS, card
        offer = {"id": "x-1", "country": "UK", "category": "cards", "provider": "P", "name": "N",
                 "url": "https://example.com/", "currency": "GBP", "terms": {"apr": "29.9% variable"},
                 "source": {"id": "s", "kind": "comparison", "url": "javascript:alert(1)"},
                 "references": [{"label": "Bad", "url": "javascript:alert(1)"}]}
        self.assertEqual(SORTS["cards"][1][2](offer), 29.9)
        html = card(offer, {}, datetime.now(timezone.utc), "")
        self.assertNotIn("javascript:", html)
        self.assertIn('data-s-apr="29.9"', html)
        clean = validate(offer)
        self.assertNotIn("references", clean)
        self.assertNotIn("url", clean["source"])


if __name__ == "__main__":
    unittest.main()
