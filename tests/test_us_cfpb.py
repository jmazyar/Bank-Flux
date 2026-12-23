"""Offline tests for the CFPB TCCP adapter (bankflux/sources/us_cfpb.py)."""

import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bankflux.model import validate  # noqa: E402
from bankflux.sources import us_cfpb  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "us_cfpb"

WORKBOOK = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<sheets><sheet name="TCCP" sheetId="1" r:id="rId7"/></sheets></workbook>'
)
WORKBOOK_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId7" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
    'Target="worksheets/data.xml"/></Relationships>'
)


def make_xlsx(with_workbook=True):
    """Zip the fixture XML into an in-memory xlsx."""
    buffer = io.BytesIO()
    sheet = (FIXTURES / "sheet1.xml").read_bytes()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/sharedStrings.xml", (FIXTURES / "sharedStrings.xml").read_bytes())
        if with_workbook:
            archive.writestr("xl/workbook.xml", WORKBOOK)
            archive.writestr("xl/_rels/workbook.xml.rels", WORKBOOK_RELS)
            archive.writestr("xl/worksheets/data.xml", sheet)
        else:
            archive.writestr("xl/worksheets/sheet1.xml", sheet)
    return buffer.getvalue()


class ParseTest(unittest.TestCase):
    def test_rows_keyed_by_header(self):
        rows = us_cfpb.parse_xlsx(make_xlsx())
        self.assertEqual(len(rows), 4)
        first = rows[0]
        self.assertEqual(first["institution name"], "Capital One, National Association")
        self.assertEqual(first["product name"], "Quicksilver Rewards for Students")
        self.assertEqual(float(first["purchase apr median"]), 0.2449)
        # $ and % columns must not collide
        self.assertEqual(rows[1]["cash advance fee usd"], "10")
        self.assertEqual(float(rows[1]["cash advance fee pct"]), 0.05)

    def test_inline_strings_and_fallback_sheet_path(self):
        rows = us_cfpb.parse_xlsx(make_xlsx(with_workbook=False))
        self.assertEqual(rows[2]["institution name"], "TINY TOWN FEDERAL CREDIT UNION")
        self.assertEqual(rows[2]["foreign transaction fee pct"], "1.0000000000000001E-2")

    def test_missing_header_raises(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("xl/worksheets/sheet1.xml",
                             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                             '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>x</t></is></c></row>'
                             '</sheetData></worksheet>')
        with self.assertRaises(ValueError):
            us_cfpb.parse_xlsx(buffer.getvalue())


class MapTest(unittest.TestCase):
    def setUp(self):
        self.rows = us_cfpb.parse_xlsx(make_xlsx())

    def test_big_issuer_card(self):
        offer = us_cfpb.map_row(self.rows[0], "2025-12-31")
        self.assertEqual(offer["id"], "us-cfpb-capital-one-quicksilver-rewards-for-students")
        self.assertEqual(offer["provider"], "Capital One")
        self.assertEqual(offer["currency"], "USD")
        self.assertEqual(offer["url"], "https://www.capitalone.com/credit-cards/quicksilver-student/")
        terms = offer["terms"]
        self.assertEqual(terms["annual_fee"], 0.0)
        self.assertEqual(terms["apr"], 24.49)
        self.assertEqual(terms["fx"], "None")
        self.assertEqual(terms["cash"], "APR 29.49%, fee 5% (min $5)")
        self.assertEqual(terms["rewards"], "Cash back rewards")
        self.assertEqual(terms["card_type"], "Student")
        self.assertEqual(terms["intro_apr_months"], 6)
        self.assertIn("CFPB survey as of 2025-12-31", offer["note"])
        self.assertIn("median purchase APR", offer["note"])
        self.assertIn("19.24-28.24%", offer["note"])
        validate(offer)

    def test_credit_union_secured_card(self):
        offer = us_cfpb.map_row(self.rows[2], "2025-12-31")
        self.assertEqual(offer["provider"], "Tiny Town Federal Credit Union")
        self.assertEqual(offer["name"], "Platinum Secured Visa")
        self.assertEqual(offer["url"], "https://www.tinytown.org")
        terms = offer["terms"]
        self.assertEqual(terms["annual_fee"], 25.0)
        self.assertEqual(terms["apr"], 17.99)  # no median: lowest reported APR
        self.assertIn("lowest purchase APR", offer["note"])
        self.assertIn("membership", offer["note"])
        self.assertEqual(terms["fx"], "1%")
        self.assertEqual(terms["cash"], "Not offered")  # 0% advance APR is ignored
        self.assertEqual(terms["rewards"], "Points on every purchase")
        self.assertEqual(terms["card_type"], "Visa, Secured")
        validate(offer)

    def test_build_offers_national_only_unique_ids(self):
        offers = us_cfpb.build_offers(self.rows, "2025-12-31")
        ids = [offer["id"] for offer in offers]
        self.assertEqual(len(offers), 3)  # the Regional plan is dropped
        self.assertEqual(len(set(ids)), 3)
        self.assertIn("us-cfpb-capital-one-quicksilver-rewards-for-students-2", ids)
        for offer in offers:
            self.assertRegex(offer["id"], r"^[a-z0-9-]{1,150}$")
            validate(offer)

    def test_duplicate_suffixes_do_not_follow_sheet_order(self):
        def ids(rows):
            return {offer["id"]: offer["terms"] for offer in us_cfpb.build_offers(rows, "2025-12-31")}
        self.assertEqual(ids(self.rows), ids(list(reversed(self.rows))))


class HelperTest(unittest.TestCase):
    def test_provider_casing(self):
        self.assertEqual(us_cfpb.clean_provider("Jpmorgan Chase Bank, National Association"), "Chase")
        self.assertEqual(us_cfpb.clean_provider("Pnc Bank, National Association"), "PNC Bank")
        self.assertEqual(us_cfpb.clean_provider("Georgia'S Own Credit Union"), "Georgia's Own Credit Union")
        self.assertEqual(us_cfpb.clean_provider("Credit Union For All, The"), "The Credit Union for All")
        self.assertEqual(us_cfpb.clean_provider("Bank Of America, National Association"), "Bank of America")

    def test_find_latest(self):
        html = """
          <a href="https://files.consumerfinance.gov/f/documents/cfpb_tccp-data_2023-07-01_2023_12-31.xlsx">a</a>
          <a href="https://files.consumerfinance.gov/f/documents/cfpb_tccp-data_2025-12-31.xlsx">b</a>
          <a href="/f/documents/cfpb_tccp-data_2024-12-31_uYJ9Krf.xlsx">c</a>
          <a href="https://files.consumerfinance.gov/f/documents/cfpb_tccp-survey-user-guide_2026-11.pdf">d</a>
        """
        date, url = us_cfpb.find_latest(html)
        self.assertEqual(date, "2025-12-31")
        self.assertEqual(url, "https://files.consumerfinance.gov/f/documents/cfpb_tccp-data_2025-12-31.xlsx")
        self.assertEqual(us_cfpb.survey_date_from("x/cfpb_tccp-data_2022-07-01_2022_12-31.xlsx"), "2022-12-31")
        self.assertEqual(us_cfpb.find_latest("<p>nothing</p>"), (None, None))


if __name__ == "__main__":
    unittest.main()
