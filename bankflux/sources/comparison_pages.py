"""Product tables on independent comparison sites (curated/comparison-pages.json).

Each page's tables are read
row by row: a heading row decides the category (annual fee -> cards, savings
rate -> savings, monthly fee -> checking) and which columns hold the provider,
the product and other terms. Every number is kept with the heading and the cell
it came from. Savings rows are kept only with easy-access evidence.

The page is the source of its offers, so offers are retired only by the page
itself: a row the page no longer shows (when the page was read normally), or
every row of a page that was taken off the curated list. A page that fails,
is blocked or suddenly shows far fewer rows retires nothing.
"""

import re
from urllib.parse import urlsplit

from .. import model
from ..http import Blocked, FetchError
from ..markets import MARKETS
from ._tables import normalize, read_page

SOURCE = {
    "id": "comparison-pages",
    "kind": "comparison",
    "title": "Independent comparison sites",
    "homepage": None,
    "licence": "Facts (fees and rates) quoted from public comparison tables, with a link to each page.",
    "categories": ["checking", "savings", "cards"],
    "countries": sorted(MARKETS),
}

SITE_NAMES = {
    "banks.guide": "banks.guide", "bonkers.ie": "Bonkers.ie", "canrates.ca": "CanRates",
    "cards.ie": "Cards.ie", "ccpc.ie": "the CCPC", "cnbc.com": "CNBC Select",
    "comparabanques.fr": "Comparabanques", "detective-banque.fr": "Détective Banque",
    "finanzfluss.de": "Finanzfluss",
    "finanztip.de": "Finanztip", "finder.com": "Finder", "finder.com.au": "Finder",
    "helpmycash.com": "HelpMyCash", "interest.co.nz": "interest.co.nz",
    "moneycompare.co.nz": "MoneyCompare", "moneyhub.co.nz": "MoneyHub",
    "moneyland.ch": "moneyland.ch", "moneysavingexpert.com": "MoneySavingExpert",
    "moneysense.ca": "MoneySense", "moneysmart.hk": "MoneySmart", "moneysmart.sg": "MoneySmart",
    "moneyvox.fr": "Moneyvox", "moneyweek.com": "MoneyWeek", "mozo.com.au": "Mozo",
    "ratehub.ca": "Ratehub", "saver.ie": "Saver.ie",
    "switcher.ie": "Switcher.ie", "thebanks.eu": "TheBanks.eu",
    "usafinanceguides.org": "USA Finance Guides",
}

KEY_TERM = {"checking": "fee", "cards": "annual_fee", "savings": "rate"}
KEY_LABELS = {
    "checking": re.compile(r"monthly|per month|pro monat|monatlich|mensuel|mensual|mensile|月費|月费", re.I),
    "cards": re.compile(r"annual|per year|jahresgebühr|jährlich|annuel|anual|annuale|年費|年费", re.I),
    "savings": re.compile(r"apy|interest|aer|\brates?\b|zins|taux|interés|\btae\b|tasso|利率", re.I),
}
NOT_STANDARD = re.compile(r"promo|first year|introductory|waiv|up to|bis zu", re.I)

TABLE_HEADERS = {
    "bank": {"bank", "bank name", "provider", "issuer", "anbieter", "banque", "banco", "entidad", "banca",
             "銀行", "银行", "發卡機構", "发卡机构"},
    "name": {"product", "product name", "account", "account name", "card", "card name", "produkt", "konto",
             "karte", "produit", "compte", "carte", "producto", "cuenta", "tarjeta", "prodotto", "conto", "carta",
             "產品", "产品", "戶口", "账户", "信用卡"},
    "checking": {"monthly fee", "monthly account fee", "monatliche gebühr", "frais mensuels", "cuota mensual",
                 "canone mensile", "月費", "月费"},
    "cards": {"annual fee", "annual card fee", "jahresgebühr", "cotisation annuelle", "cuota anual",
              "canone annuale", "年費", "年费"},
    "savings": {"apy", "aer", "standard apy", "interest rate", "standard interest rate", "zinssatz",
                "taux d'intérêt", "tipo de interés", "tasso di interesse", "利率"},
    "availability": {"availability"},
    "access": {"access", "withdrawals", "withdrawal access", "verfügbarkeit", "retraits", "retiros", "prelievi",
               "提款", "取款"},
}
TABLE_COLUMN_TYPES = {heading: field for field, headings in TABLE_HEADERS.items() for heading in headings}

EASY_ACCESS = re.compile(
    r"easy.access|instant.access|withdraw(?:al|als)? any ?time|no withdrawal (?:limits|restrictions|penalt)|"
    r"jederzeit|täglich verfügbar|täglich fällig|disponible à tout moment|prelievi in qualsiasi momento|隨時提款|随时取款",
    re.I,
)
# Product types that are instant-access by definition (call money, French passbook savings, on-call
# accounts), and withdrawal columns that state no limit. Accepted from the table itself, never from menus.
ACCESS_EVIDENCE = re.compile(
    EASY_ACCESS.pattern + r"|\btagesgeld|\blivrets?\b|on.call|call account|demand deposit|"
    r"withdraw[^|]*\|\s*(?:unlimited|no limit|none)", re.I)
URL_ACCESS_TERMS = {"tagesgeld": re.compile(r"\btagesgeld", re.I), "easy-access": EASY_ACCESS,
                    "instant-access": EASY_ACCESS}
HEADING_EXCLUDED = re.compile(
    r"highest|\bmax|bonus|promo|intro|tfsa|\bup to\b|bis zu|top.?\d|above|einlagensicherung|\bnet\b|netto|"
    r"after|below|rating|score|insurance|minimum|anzahl|eligib|tax|máx|boost|sur \d+ an|fin promo|"
    r"\bfirst\b|1er|jusqu", re.I)
HEADING_PATTERNS = (
    ("product", re.compile(r"(?:provider|bank|anbieter|banque|banco)\s*(?:&|and|und|et|y|/)\s*"
                           r"(?:account|product|produkt|konto|card|compte|cuenta)|bank account|"
                           r"(?:livret|compte|account|card|carte|cuenta)\s*/\s*(?:banque|bank|banco)", re.I), "full"),
    ("bank", re.compile(r"bank(?:/institution)?|brand|provider|issuer|institution|anbieter|banque|établissement|"
                        r"banco|entidad|banca|銀行|银行|發卡機構|发卡机构", re.I), "full"),
    ("name", re.compile(r"(?:[\w-]+ ){0,2}(?:product|account|card|credit card|konto|karte|kreditkarte|produit|compte|"
                        r"carte|livret|producto|cuenta|tarjeta|prodotto|conto|carta|sparkonto|tagesgeldkonto)"
                        r"(?: name| type| remunerada| de ahorro| épargne| d'épargne)?|產品|产品|戶口|账户|信用卡", re.I),
     "full"),
    ("availability", re.compile(r"availab", re.I), "search"),
    ("access", re.compile(r"\baccess\b|withdraw|verfügbar|retrait|retiro|prelievi|提款|取款", re.I), "search"),
    ("savings", re.compile(r"\brates?\b|interest|\baer\b|\bapy\b|zins|taux|tipo|\btae\b|tasso|rendimiento|利率", re.I),
     "search"),
    ("cards", re.compile(r"annual|jahresgebühr|jahresgebuehr|cotisation|cuota anual|canone annuale|年費|年费", re.I),
     "search"),
    ("checking", re.compile(r"monthly|per month|monatlich|frais mensuels|cuota mensual|canone mensile|月費|月费", re.I),
     "search"),
)
VALUE_CELL = re.compile(r"\d+(?:[.,]\d+)?\s*%|[$€£]\s*\d|\d\s*(?:€|EUR|CHF|USD|GBP)", re.I)
PRODUCT_WORDS = re.compile(r"\b(?:card|karte|visa|mastercard|amex|gold|platinum|account|konto|compte|cuenta|saver|"
                           r"savings|rewards?|cash ?back|miles)\b", re.I)
NOT_EASY_ACCESS = re.compile(r"fixed|notice|bond|certificate|term deposit|festgeld|kündigung|à terme|plazo fijo|"
                             r"vincolat|定期", re.I)
# Savings products listed in a fee table are not current accounts.
SAVINGS_PRODUCT = re.compile(r"sav(?:e|er|ings?)\b|\bisa\b|épargne|livret|ahorro|tagesgeld|sparkonto|hisa", re.I)
CHECKING_PRODUCT = re.compile(r"check|chequ|current|giro|courant|corriente|everyday|transaction", re.I)
GENERIC_NAMES = {"checking": "Current account", "cards": "Credit card", "savings": "Savings account"}
FREE_WORDS = {"free", "no fee", "no annual fee", "no monthly fee", "none", "kostenlos", "gebührenfrei", "gratuit",
              "sans frais"}

# Optional terms read from other columns of the same row: (term, heading pattern, kind).
FOREIGN = r"foreign|\bfx\b|abroad|non-sterling|fremdwähr|ausland|hors zone|étranger|extranjero"
EXTRA_TERMS = {
    "cards": (
        ("apr", re.compile(r"\bapr\b|purchase (?:rate|interest)|sollzins|effektiver jahreszins|\btaeg\b|\btae\b|"
                           r"interest rate|taux", re.I), "percent"),
        ("cash", re.compile(r"cash advance|cash withdrawal|abheben|bargeld|retrait", re.I), "text"),
        ("fx", re.compile(FOREIGN, re.I), "text"),
        ("rewards", re.compile(r"reward|cash ?back|earn|points|miles|prämie|avios", re.I), "text"),
        ("card_type", re.compile(r"network|card type|kartentyp|type de carte", re.I), "text"),
    ),
    "checking": (
        ("foreign_payment", re.compile(FOREIGN, re.I), "text"),
        ("atm", re.compile(r"\batm\b|cash withdrawal|geldautomat|bargeld|abheben|retrait|retiro", re.I), "text"),
        ("debit_cost", re.compile(r"debit ?card|girocard|carte bancaire|tarjeta de d[ée]bito", re.I), "text"),
    ),
    "savings": (
        ("withdrawals", re.compile(r"withdraw|limit|retrait|prelievi|entnahme", re.I), "text"),
    ),
}
EXTRA_EXCLUDED = re.compile(r"intro|promo|bonus|welcome|sign.?up|balance transfer|\bmax|first year|up to|bis zu|"
                            r"minimum|income|score|rating|eligib|\?", re.I)
EMPTY_CELLS = {"", "-", "–", "—", "n/a", "na", "not specified", "?", "x", "unknown"}
SCHEMA_PRODUCTS = {"BankAccount", "DepositAccount", "FinancialProduct", "CreditCard", "PaymentCard", "Product",
                   "LoanOrCredit"}


def site_name(url):
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return SITE_NAMES.get(host, host)


def fix_cp1252(text):
    """Pages served as latin-1 are really windows-1252, as browsers assume: map C1 controls back."""
    if not re.search("[\x80-\x9f]", text):
        return text
    return re.sub("[\x80-\x9f]", lambda match: bytes([ord(match.group())]).decode("cp1252", "replace"), text)


# -- headings -------------------------------------------------------------------
def heading_field(cell):
    text = " ".join(cell.replace("\xad", "").replace("\u200b", "").split()).casefold().strip(" :*↑↓↕")
    if field := TABLE_COLUMN_TYPES.get(text):
        return field
    if not text or len(text) > 60 or HEADING_EXCLUDED.search(text):
        return None
    for field, pattern, mode in HEADING_PATTERNS:
        if pattern.fullmatch(text) if mode == "full" else pattern.search(text):
            return field
    return None


def table_columns(row):
    """Column positions and the category when `row` is a heading row, else None."""
    if any(VALUE_CELL.search(cell) for cell in row):
        return None
    positions = {}
    for index, cell in enumerate(row):
        if field := heading_field(cell):
            positions[field] = None if field in positions else index
    if not positions.keys() & {"bank", "name", "product"} and row and not row[0].strip():
        positions["product"] = 0  # Many tables leave the product column heading blank.
    columns = {field: index for field, index in positions.items() if index is not None}
    values = columns.keys() & KEY_TERM.keys()
    # Card tables also list purchase rates, and savings tables may list account fees.
    category = next((name for name in ("cards", "savings", "checking") if name in values), None)
    if not category or not columns.keys() & {"bank", "name", "product"}:
        return None
    return columns, category


def extra_columns(headings, columns, category):
    """{term: column} for optional terms in columns not already used for the product or key figure."""
    # Rate columns in a card table are purchase rates, and fee columns in a savings table are extras.
    used = {index for field, index in columns.items()
            if field in ("bank", "name", "product", "availability", category)}
    found = {}
    for index, heading in enumerate(headings):
        text = normalize(heading)
        if index in used or not text or len(text) > 60 or EXTRA_EXCLUDED.search(text):
            continue
        if index == columns.get("access") and category != "savings":
            continue
        for term, pattern, kind in EXTRA_TERMS.get(category, ()):
            if pattern.search(text):
                found.setdefault(term, (index, kind))
                break
    return found


# -- values ---------------------------------------------------------------------
def currency_symbols(currency):
    symbols = [currency]
    if currency in {"AUD", "CAD", "HKD", "NZD", "SGD", "USD"}:
        symbols.append("$")
        if currency in {"HKD", "SGD"}:
            symbols.append({"HKD": "HK$", "SGD": "S$"}[currency])
    elif currency in {"EUR", "GBP"}:
        symbols.append({"EUR": "€", "GBP": "£"}[currency])
    elif currency == "CHF":
        symbols.append("Fr.")
    return symbols


def cell_value(cell, category, currency):
    """The key figure when the cell holds only it ('$0', '4,50 €', '2.10% AER'), else None."""
    cell = normalize(cell)
    if category != "savings" and cell.casefold().rstrip(".") in FREE_WORDS:
        return 0
    if category == "savings":
        pattern = r"(?P<amount>\d+(?:[.,]\d{1,2})?)\s*%(?:\s*(?:p\.?\s?a\.?|aer|apy|tae|gross))?"
    else:
        symbol = "(?:" + "|".join(re.escape(item) for item in currency_symbols(currency)) + ")"
        pattern = rf"(?:{symbol}\s*(?P<prefix>\d+(?:[.,]\d{{1,2}})?)|(?P<suffix>\d+(?:[.,]\d{{1,2}})?)\s*{symbol})"
    match = re.fullmatch(pattern, cell, re.IGNORECASE)
    if not match:
        return None
    return float(next(value for value in match.groups() if value is not None).replace(",", "."))


def extra_value(cell, heading, kind):
    text = normalize(cell)
    if text.casefold() in EMPTY_CELLS or len(text) > 200:
        return None
    if kind == "text":
        return text
    percents = re.findall(r"(\d+(?:[.,]\d+)?)\s*%", text)
    if not percents and "%" in heading and re.fullmatch(r"\d+(?:[.,]\d+)?", text):
        percents = [text]
    if len(percents) != 1:
        return None  # A range or several rates: no single figure to show.
    return float(percents[0].replace(",", "."))


# -- providers ------------------------------------------------------------------
def known_provider(label, providers):
    """The longest known provider name that starts the label, as a whole word."""
    key = label.casefold()
    matches = [name for name in providers
               if key.startswith(name.casefold()) and (len(key) == len(name) or not key[len(name)].isalnum())]
    return max(matches, key=len, default=None)


def contained_provider(label, providers):
    """A known provider named inside a product label ('British Airways American Express Credit Card')."""
    matches = [name for name in providers if len(name) >= 4
               and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", label, re.IGNORECASE)]
    return max(matches, key=len, default=None)


def split_product(label, providers, listed=None):
    for separator in (" - ", " – ", " — ", " | "):
        if separator in label:
            bank, name = (part.strip() for part in label.split(separator, 1))
            if known_provider(bank, providers) == bank and 2 <= len(name) <= 100:
                return bank, name
    if (match := re.fullmatch(r"(.+?)\s+(?:from|by|von|de)\s+(.+)", label)) \
            and known_provider(match[2], providers) == match[2]:
        return match[2], label
    if bank := known_provider(label, providers):
        name = label
        if name.casefold().endswith(" " + bank.casefold()):
            name = name[:-len(bank)].strip()  # Some tables repeat the issuer after the card name.
        return bank, name
    if listed and (bank := listed.get(label.casefold())):
        return bank, label  # The page's own structured data names the provider.
    if PRODUCT_WORDS.search(label) and (bank := contained_provider(label, providers)):
        return bank, label
    return None


def schema_products(page):
    """Products described in the page's JSON-LD: [{name, provider, type, rate, text}]."""
    found = []
    for document in page.documents:
        items = [document]
        if document.get("@type") == "ItemList":
            items = [entry.get("item", entry) if isinstance(entry, dict) else {}
                     for entry in document.get("itemListElement", ()) or ()]
        for item in items:
            kind = item.get("@type") if isinstance(item, dict) else None
            if isinstance(kind, list):
                kind = next((value for value in kind if value in SCHEMA_PRODUCTS), None)
            if kind not in SCHEMA_PRODUCTS:
                continue
            provider = item.get("provider") or item.get("brand")
            provider = provider.get("name") if isinstance(provider, dict) else provider
            name = item.get("name")
            if not all(isinstance(value, str) and 2 <= len(normalize(value)) <= 100 for value in (provider, name)):
                continue
            rate = item.get("interestRate") or item.get("annualPercentageRate")
            if isinstance(rate, dict):
                rate = rate.get("value")
            found.append({"name": normalize(name), "provider": normalize(provider), "type": kind,
                          "rate": rate if isinstance(rate, (int, float)) and not isinstance(rate, bool) else None,
                          "rate_key": "interestRate" if item.get("interestRate") is not None else "annualPercentageRate",
                          "text": normalize(f"{name} {item.get('description') or ''}")})
    return found


def provider_url(row, bank, homes):
    """A link in the row to the provider's own site, if there is one."""
    home = homes.get(bank) or {}
    host = (urlsplit(home.get("home") or "").hostname or "").removeprefix("www.")
    if not host:
        return None
    for href, _, _ in getattr(row, "links", ()):
        parts = urlsplit(href)
        link_host = (parts.hostname or "").removeprefix("www.")
        if parts.scheme == "https" and (link_host == host or link_host.endswith("." + host)) and parts.path.strip("/"):
            return href
    return None


def page_access(page):
    """Easy-access evidence in the page's opening text, for tables without an access column.

    Explicit easy-access statements count anywhere in the opening. Product-type terms such as
    "Tagesgeld" also appear in site menus, so they count only when the page URL is about them too.
    """
    opening = page.text[:2000]
    path = urlsplit(page.url).path.casefold()
    patterns = [EASY_ACCESS] + [pattern for term, pattern in URL_ACCESS_TERMS.items() if term in path]
    for pattern in patterns:
        if match := pattern.search(opening):
            return normalize(opening[max(0, match.start() - 60):match.end() + 60])
    return None


# -- products -------------------------------------------------------------------
def table_products(page, country, providers, homes=None):
    """Yield (category, provider, name, terms, evidence, url, note_extra) for every usable table row."""
    currency = MARKETS[country]["currency"]
    listed = {item["name"].casefold(): item["provider"] for item in schema_products(page)}
    tables = page.tables[-1:] if page.layout else page.tables  # A site layout replaces the raw tables.
    for table in tables:
        columns, category, headings, extras = {}, None, None, {}
        for row in table:
            if header := table_columns(row):
                (columns, category), headings = header, row
                extras = extra_columns(headings, columns, category)
                continue
            if not category or len(row) != len(headings):
                continue
            if "bank" in columns and "name" in columns:
                bank, name = row[columns["bank"]], row[columns["name"]]
            elif "product" in columns or "name" in columns:
                found = split_product(row[columns.get("product", columns.get("name"))], providers, listed)
                if not found:
                    continue
                bank, name = found
            else:
                label = row[columns["bank"]]
                found = split_product(label, providers, listed)
                if not found and PRODUCT_WORDS.search(label):
                    continue  # A product name in the bank column, from an unknown provider.
                bank, name = found or (label, GENERIC_NAMES[category])
            bank, name = normalize(bank), normalize(name)
            if not all(2 <= len(value) <= 100 for value in (bank, name)):
                continue
            column = columns[category]
            value = cell_value(row[column], category, currency)
            quote = f"{normalize(headings[column])} | {normalize(row[column])}"
            if (value is None or not KEY_LABELS[category].search(headings[column])
                    or NOT_STANDARD.search(quote)):
                continue
            label_heading = headings[columns.get("name", columns.get("product", columns.get("bank")))]
            if (category == "checking" and not CHECKING_PRODUCT.search(name)
                    and (SAVINGS_PRODUCT.search(name) or SAVINGS_PRODUCT.search(label_heading))):
                continue
            term = KEY_TERM[category]
            terms, evidence = {term: value}, {term: quote}
            if category == "savings":
                if NOT_EASY_ACCESS.search(" ".join(row)) or value > 25:
                    continue
                if "access" in columns:
                    access = f"{normalize(headings[columns['access']])} | {normalize(row[columns['access']])}"
                else:
                    # The product column itself may say it ("Livret | Fortuneo Livret +", "Tagesgeld | …").
                    labels = [f"{normalize(headings[columns[field]])} | {normalize(row[columns[field]])}"
                              for field in ("product", "name", "bank") if field in columns]
                    access = next((label for label in labels if ACCESS_EVIDENCE.search(label)), None) \
                        or page_access(page)
                if not access or not ACCESS_EVIDENCE.search(access):
                    continue
                terms["access"], evidence["access"] = True, access
            for extra, (index, kind) in extras.items():
                if (found := extra_value(row[index], headings[index], kind)) is not None:
                    terms[extra] = found
                    evidence[extra] = f"{normalize(headings[index])} | {normalize(row[index])}"
            note = None
            if "availability" in columns and (availability := normalize(row[columns["availability"]])):
                note = f"lists availability in {availability}"
            url = provider_url(row, bank, homes or {}) or page.url
            yield category, bank, name, terms, evidence, url, note


def schema_savings(page, country):
    """Easy-access savings accounts with a rate in the page's JSON-LD."""
    for item in schema_products(page):
        if (item["rate"] is None or item["type"] not in ("BankAccount", "DepositAccount", "FinancialProduct")
                or not 0 <= item["rate"] <= 25 or NOT_EASY_ACCESS.search(item["text"])):
            continue
        match = ACCESS_EVIDENCE.search(item["text"])
        if not match:
            continue
        terms = {"rate": float(item["rate"]), "access": True}
        evidence = {"rate": f"{item['rate_key']} | {item['rate']}", "access": item["text"][:300]}
        yield "savings", item["provider"], item["name"], terms, evidence, page.url, None


def offer_id(country, category, provider, name):
    return f"cmp-{country}-{category}-{model.slug(provider)}-{model.slug(name)}".lower()[:150].strip("-")


def page_offers(url, html, country, providers, homes=None):
    """Offers from one comparison page's HTML."""
    page = read_page(url, fix_cp1252(html))
    site = site_name(url)
    seen = set()
    rows = list(table_products(page, country, providers, homes))
    if not any(category == "savings" for category, *_ in rows):
        rows += list(schema_savings(page, country))
    for category, bank, name, terms, evidence, link, note in rows:
        identifier = offer_id(country, category, bank, name)
        if identifier in seen:
            continue
        seen.add(identifier)
        caveat = f"Terms reported by {site}" + (f", which {note}" if note else "") + \
            ". Check the provider before applying."
        offer = {
            "id": identifier, "country": country, "category": category,
            "provider": bank, "name": name, "url": link, "currency": MARKETS[country]["currency"],
            "terms": terms, "evidence": evidence, "note": caveat,
            "source": {"id": SOURCE["id"], "kind": SOURCE["kind"], "url": url},
        }
        yield offer  # the store validates, and counts rejects in status.json


def collect(ctx):
    pages = ctx.curated("comparison-pages.json")
    homes = ctx.curated("providers.json")
    providers = list(homes)
    if ctx.quick:
        pages = {country: urls[:1] for country, urls in list(pages.items())[:3]}
    attempted = blocked = failed = 0
    seen = set()
    by_page = {}
    for offer_id, offer in ctx.previous.items():
        by_page.setdefault(offer["source"].get("url"), set()).add(offer_id)
    if not ctx.quick:
        curated = {url for urls in pages.values() for url in urls}
        for url, ids in sorted(by_page.items(), key=lambda item: str(item[0])):
            if url not in curated:
                ctx.log(f"page no longer curated, retiring {len(ids)} offers: {url}")
                for offer_id in ids:
                    ctx.gone(offer_id)
    for country, urls in pages.items():
        if country not in MARKETS:
            continue
        for url in urls:
            attempted += 1
            try:
                html = ctx.fetch.text(url)
            except Blocked as error:
                blocked += 1
                ctx.log(f"blocked, skipped: {error}")
                continue
            except FetchError as error:  # includes Gone: the page moved, not the products
                failed += 1
                ctx.log(f"failed: {type(error).__name__} {error}")
                continue
            try:
                found = list(page_offers(url, html, country, providers, homes))
            except Exception as error:  # a page that breaks the reader must not stop the others
                failed += 1
                ctx.log(f"could not read {url}: {type(error).__name__}: {error}")
                continue
            count = 0
            for offer in found:
                if offer["id"] not in seen:
                    seen.add(offer["id"])
                    count += 1
                    yield offer
            ctx.log(f"{country} {count} offers from {url}")
            before = by_page.get(url, set())
            missing = before - {offer["id"] for offer in found}
            if missing and len(found) * 2 >= len(before):
                for offer_id in sorted(missing):
                    ctx.gone(offer_id)
            elif missing:
                ctx.log(f"{url}: only {len(found)} rows for {len(before)} known offers; retiring nothing")
    if attempted and blocked == attempted:
        raise Blocked(f"all {attempted} comparison pages refused access")
    if attempted and blocked + failed == attempted:
        raise FetchError(f"no comparison page could be read ({blocked} blocked, {failed} failed)")
