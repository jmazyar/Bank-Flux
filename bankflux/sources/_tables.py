"""HTML table reading for comparison pages.

`read_page(url, html)` returns a Page: the page's top-level tables as rows of cell
text, the opening text, JSON-LD documents, and for some well-known sites an extra
table rebuilt from the site's own layout with plain headings such as
["Provider", "Account", "Monthly fee"]. The generic reader in comparison_pages.py
then treats every table the same way.
"""

import json
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

HIDDEN = ("script", "style", "svg", "noscript", "template")
MAX_TABLES = 30
MAX_ROWS = 300
MAX_TEXT_PARTS = 4000


def normalize(value):
    return " ".join(str(value).split())


class Row(list):
    """Cell texts, plus the row's attributes, links and first-cell emphasis."""

    def __init__(self, cells=(), attrs=None, links=None, parts=None):
        super().__init__(cells)
        self.attrs = attrs or {}
        self.links = links or []          # [(absolute href, label, attrs)]
        self.parts = parts or {"strong": [], "small": []}


class Page:
    def __init__(self, url, tables, text, documents, layout=None):
        self.url = url
        self.tables = tables
        self.text = text
        self.documents = documents
        self.layout = layout


def canonical(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"


class TableParser(HTMLParser):
    """Top-level <table> rows; rows with colspan/rowspan or nested tables are dropped."""

    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.tables = []
        self.table = None
        self.table_depth = 0
        self.row = None
        self.cell = None
        self.row_spans = False
        self.text = []
        self.hidden = 0
        self.documents = []
        self.schema = None
        self.link = None
        self.part = None

    # -- parsing -------------------------------------------------------------
    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script" and (attributes.get("type") or "").lower() == "application/ld+json":
            self.schema = []
        if tag in HIDDEN:
            self.hidden += 1
        if tag == "table":
            self.table_depth += 1
            if self.table_depth == 1:
                self.table = []
            elif self.row is not None:
                self.row_spans = True
        elif self.table_depth != 1:
            return
        elif tag == "tr":
            self.row = Row(attrs=attributes)
            self.row_spans = False
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
            self.row_spans |= bool({"colspan", "rowspan"} & attributes.keys()
                                   and any(attributes.get(key) not in (None, "1")
                                           for key in ("colspan", "rowspan")))
        elif tag == "a" and self.row is not None and attributes.get("href"):
            self.link = [urljoin(self.url, attributes["href"]), [], attributes]
        elif tag in ("strong", "small", "b") and self.cell is not None and not self.row:
            self.part = "small" if tag == "small" else "strong"

    def handle_data(self, data):
        if self.schema is not None:
            if len(data) <= 256000:
                self.schema.append(data)
            return
        if self.hidden:
            return
        if len(self.text) < MAX_TEXT_PARTS:
            self.text.append(data)
        if self.table_depth == 1 and self.cell is not None:
            self.cell.append(data)
            if self.link is not None:
                self.link[1].append(data)
            if self.part:
                self.row.parts[self.part].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.schema is not None:
            self.read_schema("".join(self.schema))
            self.schema = None
        if tag in HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        if tag == "table" and self.table_depth:
            self.table_depth -= 1
            if not self.table_depth:
                if self.table and len(self.tables) < MAX_TABLES:
                    self.tables.append(self.table)
                self.table = self.row = self.cell = None
            return
        if self.table_depth != 1:
            return
        if tag == "a" and self.link is not None and self.row is not None:
            href, label, attributes = self.link
            self.row.links.append((href, normalize(" ".join(label)), attributes))
            self.link = None
        elif tag in ("strong", "small", "b"):
            self.part = None
        elif tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(normalize(" ".join(self.cell))[:500])
            self.cell = None
            self.part = None
        elif tag == "tr" and self.row is not None:
            self.end_row(self.row)
            if len(self.row) > 1 and not self.row_spans and len(self.table) < MAX_ROWS:
                self.table.append(self.row)
            self.row = self.cell = None

    def end_row(self, row):
        """Hook for site layouts."""

    def read_schema(self, raw):
        try:
            document = json.loads(raw)
        except ValueError:
            return
        stack = [document]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                if "@graph" in item:
                    stack.append(item["@graph"])
                self.documents.append(item)

    def page_text(self):
        return normalize(" ".join(self.text))[:16000]


# -- site layouts -------------------------------------------------------------
# Each returns rows with a plain heading row first, or [] when the page changed.

THEBANKS = "https://thebanks.eu/compare-banking-products/current-accounts/"
THEBANKS_CURRENCY = {
    "United-Kingdom": "GBP", "France": "EUR", "Germany": "EUR",
    "Ireland": "EUR", "Spain": "EUR", "Switzerland": "CHF",
}


class TheBanksParser(TableParser):
    """thebanks.eu lists each account in a details panel after a link to its bank."""

    def __init__(self, url, currency):
        super().__init__(url)
        self.currency = currency
        self.accounts = [Row(["Provider", "Account", "Monthly fee"])]
        self.bank = None
        self.bank_link = None
        self.panel_depth = 0
        self.panel_text = []
        self.table_start = 0

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href"):
            link = urlsplit(urljoin(self.url, attributes["href"]))
            if (link.hostname == "thebanks.eu" and re.fullmatch(r"/banks/\d+", link.path)
                    and link.fragment == "current_accounts"):
                self.bank_link = []
        if tag != "div":
            return
        if "prod-details-panel" in (attributes.get("class") or "").split():
            self.panel_depth = 1
            self.panel_text = []
            self.table_start = len(self.tables)
        elif self.panel_depth:
            self.panel_depth += 1

    def handle_data(self, data):
        super().handle_data(data)
        if self.hidden or self.schema is not None:
            return
        if self.bank_link is not None:
            self.bank_link.append(data)
        if self.panel_depth:
            self.panel_text.append(data)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "a" and self.bank_link is not None:
            label = normalize(" ".join(self.bank_link))
            if label:
                self.bank = label
            self.bank_link = None
        if tag == "div" and self.panel_depth:
            self.panel_depth -= 1
            if not self.panel_depth:
                self.record_account()

    def record_account(self):
        text = normalize(" ".join(self.panel_text))
        bank, self.bank = self.bank, None
        if not bank or not text.casefold().startswith("customer type personal account opening"):
            return
        match = re.search(r"\bCurrency (.{2,100}?) is a (?:single|multi)-currency account\b", text)
        fees = {row[1] for table in self.tables[self.table_start:] for row in table
                if len(row) == 2 and row[0] == "Monthly Fee"
                and re.fullmatch(rf"\d+(?:\.\d{{2}})? {self.currency}", row[1])}
        if match and len(fees) == 1:
            fee = fees.pop()
            if bank == "Allied Irish Banks, Plc" and match[1] == "Personal Current Account" and fee == "4.50 EUR":
                return  # The portal still lists AIB's former quarterly fee as monthly.
            self.accounts.append(Row([bank, match[1], fee]))

    def layout_table(self):
        return self.accounts


class BanksGuideParser(TableParser):
    """banks.guide marks provider, product and fee cells with attributes."""

    def __init__(self, url):
        super().__init__(url)
        self.accounts = [Row(["Provider", "Account", "Monthly fee", "Availability"])]
        self.details = {}
        self.field = None
        self.field_tag = None

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.table_depth != 1:
            return
        attributes = dict(attrs)
        if tag == "tr":
            self.details = {}
        path = urlsplit(attributes.get("href") or "").path
        if tag == "a" and path.startswith("/compare/current-accounts/"):
            field = "provider"
        elif tag == "span" and "ct-pn" in (attributes.get("class") or "").split():
            field = "product"
        elif tag == "td" and attributes.get("data-label") == "Monthly fee":
            field = "fee"
        elif tag == "td" and attributes.get("data-label") == "Available in":
            field = "availability"
        else:
            return
        self.field, self.field_tag = field, tag
        self.details[field] = []

    def handle_data(self, data):
        super().handle_data(data)
        if self.field and self.table_depth == 1 and not self.hidden and self.schema is None:
            self.details[self.field].append(data)

    def handle_endtag(self, tag):
        if tag == self.field_tag:
            self.field = self.field_tag = None
        if tag == "tr" and self.table_depth == 1 and not self.row_spans:
            if all(key in self.details for key in ("provider", "product", "fee")):
                row = [normalize(" ".join(self.details[key])) for key in ("provider", "product", "fee")]
                if re.fullmatch(r"£\d+(?:\.\d{2})?", row[2]):
                    availability = normalize(" ".join(self.details.get("availability", [])))
                    self.accounts.append(Row([*row, availability]))
        super().handle_endtag(tag)

    def layout_table(self):
        return self.accounts


def moneyvox_fees(parser, html):
    products = [Row(["Provider", "Account", "Monthly fee"])]
    for table in parser.tables:
        if table[0][:2] != ["Banque", "Frais de tenue de compte standard"]:
            continue
        for row in table[1:]:
            if len(row) != len(table[0]):
                continue
            bank, fee = row[:2]
            if fee.casefold() == "gratuit":
                products.append(Row([bank, "Standard current account", "Gratuit"]))
            elif match := re.fullmatch(r"(\d+(?:[.,]\d{1,2})?)\s*€\s*(?:/mois|par mois)", fee, re.I):
                products.append(Row([bank, "Standard current account", f"{match[1]} €"]))
    return products


def comparabanques_cards(parser, html):
    """The table of what each card costs when its free-card condition is not met."""
    products = [Row(["Provider", "Card", "Annual fee"])]
    for table in parser.tables:
        headers = table[0]
        if not headers or headers[0] != "Carte" or "Coût annuel sans la condition" not in headers:
            continue
        column = headers.index("Coût annuel sans la condition")
        for row in table[1:]:
            if len(row) != len(headers):
                continue
            card = re.fullmatch(r"(.+?) de (.+)", row[0])
            fee = re.fullmatch(r"(\d+(?:[.,]\d{1,2})?)\s*€\s*par an", row[column], re.I)
            if card and fee:
                products.append(Row([card[2], card[1], f"{fee[1]} €"], links=row.links))
    return products


def cards_ie(parser, html):
    visible = {}
    for table in parser.tables:
        if not table[0] or table[0][0] != "Card" or "Annual fee" not in table[0]:
            continue
        column = table[0].index("Annual fee")
        visible.update((row[0], row[column]) for row in table[1:] if len(row) == len(table[0]))
    products = [Row(["Provider", "Card", "Annual fee"])]
    for doc in parser.documents:
        if doc.get("@type") != "ItemList":
            continue
        for entry in doc.get("itemListElement", ()):
            item = entry.get("item", {}) if isinstance(entry, dict) else {}
            if (not isinstance(item, dict) or item.get("@type") != "FinancialProduct"
                    or item.get("category") != "Credit card"):
                continue
            provider = item.get("provider")
            name = item.get("name")
            bank = provider.get("name") if isinstance(provider, dict) else None
            region = item.get("areaServed")
            if not all(isinstance(value, str) and value for value in (bank, name)):
                continue
            if isinstance(region, dict) and region.get("name") == "Ireland" and (fee := visible.get(f"{name} {bank}")):
                products.append(Row([bank, name, fee]))
    return products


SAVER_EXCLUDED = re.compile(
    r"bonus|new customers?|no ongoing|memberships?|rate fixed|monthly limit|"
    r"on the first|balances? (?:above|over|of)|12 months|3 months", re.I)


def saver_ie(parser, html):
    accounts = [Row(["Provider", "Account", "AER", "Access"])]
    for table in parser.tables:
        savings = False
        for row in table:
            if len(row) < 3:
                continue
            label, rate, access = row[:3]
            if label == "Provider & account" and rate.startswith("AER") and access == "Term / access":
                savings = True
                continue
            product = next(((attrs.get("data-umami-event-provider"), attrs.get("data-umami-event-product"))
                            for _, _, attrs in row.links
                            if attrs.get("data-umami-event-provider") and attrs.get("data-umami-event-product")),
                           None)
            if (savings and product and re.fullmatch(r"\d+(?:\.\d{1,2})?%", rate)
                    and re.search(r"instant access", access, re.I) and not SAVER_EXCLUDED.search(label)):
                accounts.append(Row([*product, rate, access], links=row.links))
    return accounts


def interest_nz(parser, html):
    products = [Row(["Provider", "Account", "Interest rate", "Access"])]
    banks = {"ASB", "Co-operative Bank", "Heartland Bank", "Kiwibank"}
    for table in parser.tables:
        if table[0] != ["Institution", "Credit Rating", "Account type", "Minimum deposit $", "Interest rate %"]:
            continue
        institution = ""
        for row in table[1:]:
            if len(row) != 5:
                continue
            institution = row[0] or institution
            if (institution in banks and re.search(r"\bcall\b", row[2], re.I)
                    and row[3] in ("$0", "$1") and re.fullmatch(r"\d+(?:\.\d{1,2})?", row[4])):
                products.append(Row([institution, row[2], row[4] + "%", "On-call account; withdraw anytime"]))
    return products


def moneycompare_nz(parser, html):
    products = [Row(["Provider", "Account", "Monthly fee"])]
    for card in re.split(r'<div class="plans-single transaction-account">', html)[1:]:
        front = card.split('class="plans-single-footer"', 1)[0]
        provider = re.search(r'<a href="/company/[^"]+"[^>]*>\s*<img[^>]* alt="([^"]+)"', front)
        name = re.search(r'<a href="/plan/[^"]+"[^>]*>\s*([^<]+)</a>', front)
        fee = re.search(r'Account fee\s*</p>\s*<p[^>]*>\s*FREE\s*</p>', front)
        balance = re.search(r'Balance free month\s*</p>\s*<p[^>]*>\s*N/A\s*</p>', front)
        if provider and name and fee and balance:
            products.append(Row([unescape(provider[1]), unescape(name[1].strip()), "$0"]))
    return products


def finder_uk(parser, html):
    """Finder tables carry provider and product names as row attributes."""
    cards = [Row(["Provider", "Card", "Annual fee"])]
    fee_headers = {"Annual/monthly fee", "Annual/monthly fees"}
    for table in parser.tables:
        column = None
        for row in table:
            if row and row[0] == "Finder Score":
                columns = [index + 1 for index, cell in enumerate(row) if cell in fee_headers]
                column = columns[0] if len(columns) == 1 else None
                continue
            if column is None or column >= len(row) or row[column] != "£0":
                continue
            bank = row.attrs.get("data-provider-name") or ""
            name = row.attrs.get("data-product-name") or ""
            if bank and name and [bank, name, "£0"] not in cards:
                cards.append(Row([bank, name, "£0"], links=row.links))
    return cards


def usa_finance_guides(parser, html):
    """The card cell holds the card name in <strong> and the issuer in <small>."""
    cards = [Row(["Provider", "Card", "Annual fee"])]
    for table in parser.tables:
        count = 0
        for row in table:
            if row[:2] == ["Card", "Annual fee"]:
                count = len(row)
                continue
            if len(row) != count:
                continue
            bank = normalize(" ".join(row.parts["small"]))
            name = normalize(" ".join(row.parts["strong"]))
            if bank and name and [bank, name, row[1]] not in cards:
                cards.append(Row([bank, name, row[1]], links=row.links))
    return cards


LAYOUTS = {
    "https://www.moneyvox.fr/tarif-bancaire/comparatif/frais-tenue-compte-courant.php": moneyvox_fees,
    "https://cards.ie/credit-cards": cards_ie,
    "https://www.comparabanques.fr/index.php/carte-bancaire": comparabanques_cards,
    "https://saver.ie": saver_ie,
    "https://www.moneycompare.co.nz/compare/accounts-and-cards.transaction-accounts": moneycompare_nz,
    "https://www.interest.co.nz/saving/call-account": interest_nz,
    "https://www.finder.com/uk/credit-cards/no-annual-fee-credit-cards": finder_uk,
    "https://usafinanceguides.org/compare-credit-cards": usa_finance_guides,
}


def read_page(url, html):
    key = canonical(url)
    layout = None
    if key.startswith(THEBANKS) and key[len(THEBANKS):] in THEBANKS_CURRENCY:
        parser, layout = TheBanksParser(url, THEBANKS_CURRENCY[key[len(THEBANKS):]]), "thebanks"
    elif key == "https://www.banks.guide/compare/current-accounts":
        parser, layout = BanksGuideParser(url), "banks-guide"
    else:
        parser = TableParser(url)
    parser.feed(html)
    parser.close()
    tables = list(parser.tables)
    extra = None
    if hasattr(parser, "layout_table"):
        extra = parser.layout_table()
    elif key in LAYOUTS:
        layout = LAYOUTS[key].__name__
        extra = LAYOUTS[key](parser, html)
    if extra and len(extra) > 1:
        tables.append(extra)
    elif layout:
        tables = []  # the site layout no longer matches: read nothing rather than a wrong table
    return Page(url, tables, parser.page_text(), parser.documents, layout)
