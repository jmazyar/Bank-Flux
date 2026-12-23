"""US credit cards from the CFPB Terms of Credit Card Plans (TCCP) survey.

Twice a year the CFPB publishes an XLSX with the terms every surveyed issuer
reported for each of its card plans. We read it with zipfile + ElementTree,
keep the plans offered nationally and map each one to a `cards` offer.

A card missing from a later survey round is not proof it was withdrawn (issuers
change from round to round), so this source never calls ctx.gone().
"""

import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from urllib.parse import urljoin

from ..model import number, slug

HOMEPAGE = "https://www.consumerfinance.gov/data-research/credit-card-data/terms-credit-card-plans-survey/"
KNOWN_FILE = "https://files.consumerfinance.gov/f/documents/cfpb_tccp-data_2025-12-31.xlsx"

SOURCE = {
    "id": "us-cfpb",
    "kind": "official",
    "title": "CFPB Terms of Credit Card Plans survey",
    "homepage": HOMEPAGE,
    "licence": "US government work (CFPB), public domain.",
    "categories": ["cards"],
    "countries": ["US"],
}

QUICK_LIMIT = 30
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

# Short, recognisable names for the big issuers (and the names curated/providers.json uses).
PROVIDER_ALIASES = {
    "american express national bank": "American Express",
    "bank of america national association": "Bank of America",
    "barclays bank delaware": "Barclays",
    "capital one national association": "Capital One",
    "citibank n a": "Citibank",
    "jpmorgan chase bank national association": "Chase",
    "goldman sachs bank usa": "Goldman Sachs",
    "wells fargo bank national association": "Wells Fargo",
    "u s bank national association": "U.S. Bank",
    "discover bank": "Discover",
    "pentagon federal credit union": "PenFed Credit Union",
    "pennsylvania state employees cu": "PSECU",
}
# Words the survey's Title Case mangles.
WORD_FIXES = {
    "Pnc": "PNC", "Jpmorgan": "JPMorgan", "Usa": "USA", "Fsb": "FSB", "Tcm": "TCM",
    "Nih": "NIH", "Gecu": "GECU", "Cu": "CU", "Fcu": "FCU", "Td": "TD", "Usaa": "USAA",
    "Bmo": "BMO", "Hsbc": "HSBC", "Ubs": "UBS", "Of": "of", "And": "and", "The": "the",
    "For": "for", "Communityamerica": "CommunityAmerica", "Usf": "USF", "Webbank": "WebBank",
    "Schoolsfirst": "SchoolsFirst", "Trugrocer": "TruGrocer", "Midfirst": "MidFirst",
}


# --- XLSX -----------------------------------------------------------------

def _column(ref):
    letters = re.match(r"[A-Z]+", ref or "")
    if not letters:
        return None
    index = 0
    for char in letters.group():
        index = index * 26 + ord(char) - 64
    return index - 1


def _first_sheet(archive):
    """Path of the first worksheet, via workbook.xml and its rels."""
    try:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        sheet = workbook.find(f"{MAIN}sheets/{MAIN}sheet")
        rel_id = sheet.get(f"{REL}id")
        for rel in rels.iter(f"{PKG_REL}Relationship"):
            if rel.get("Id") == rel_id:
                target = rel.get("Target").lstrip("/")
                return target if target.startswith("xl/") else "xl/" + target
    except (KeyError, AttributeError, ET.ParseError):
        pass
    return "xl/worksheets/sheet1.xml"


def _text(node):
    return "".join(t.text or "" for t in node.iter(f"{MAIN}t"))


def read_sheet(data):
    """Return the first worksheet as a list of rows (lists of str/None)."""
    archive = zipfile.ZipFile(io.BytesIO(data))
    names = set(archive.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        shared = [_text(si) for si in ET.fromstring(archive.read("xl/sharedStrings.xml")).iter(f"{MAIN}si")]
    root = ET.fromstring(archive.read(_first_sheet(archive)))
    rows = []
    for row in root.iter(f"{MAIN}row"):
        cells = {}
        for position, cell in enumerate(row.iter(f"{MAIN}c")):
            index = _column(cell.get("r"))
            index = position if index is None else index
            kind = cell.get("t")
            value_node = cell.find(f"{MAIN}v")
            raw = value_node.text if value_node is not None else None
            if kind == "s" and raw is not None:
                value = shared[int(raw)]
            elif kind == "inlineStr":
                value = _text(cell)
            elif kind == "b" and raw is not None:
                value = "Yes" if raw == "1" else "No"
            else:
                value = raw
            if value is not None:
                value = value.strip()
            cells[index] = value or None
        width = max(cells) + 1 if cells else 0
        rows.append([cells.get(i) for i in range(width)])
    return rows


def _key(header):
    """'Foreign Transaction Fee (%)' -> 'foreign transaction fee pct' ($ -> usd), so the two stay apart."""
    text = str(header).lower().replace("%", " pct ").replace("$", " usd ")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def parse_xlsx(data):
    """Rows of the TCCP sheet as dicts keyed by normalised header ("purchase apr median")."""
    rows = read_sheet(data)
    for start, row in enumerate(rows):
        keys = [_key(cell) if cell else None for cell in row]
        if "institution name" in keys and "product name" in keys:
            break
    else:
        raise ValueError("TCCP sheet has no 'Institution Name' / 'Product Name' header row")
    records = []
    for row in rows[start + 1:]:
        record = {key: value for key, value in zip(keys, row) if key and value is not None}
        if record.get("institution name") and record.get("product name"):
            records.append(record)
    return records


# --- mapping --------------------------------------------------------------

def _get(row, *names):
    for name in names:
        value = row.get(_key(name))
        if value not in (None, ""):
            return value
    return None


def _yes(value):
    return str(value or "").strip().lower() in ("yes", "y", "true", "1")


def _no(value):
    return str(value or "").strip().lower() in ("no", "n", "false", "0")


def _short(text, limit=80):
    text = re.sub(r"\s+", " ", str(text)).strip()
    if len(text) <= limit:
        return text
    return text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;") + "\u2026"


def _pct(fraction):
    """0.2449 -> 24.49 (the sheet stores rates as fractions)."""
    value = number(fraction)
    if value is None:
        return None
    return round(value * 100 if value <= 1.5 else value, 2)


def _apr(fraction):
    """Like _pct, but a 0% ongoing APR is a reporting gap, not a real rate."""
    value = _pct(fraction)
    return value if value else None


def _pct_text(fraction):
    value = _pct(fraction)
    return None if value is None else f"{value:g}%"


def _money_text(value):
    amount = number(value)
    if amount is None:
        return None
    return f"${amount:,.2f}".replace(".00", "")


def clean_provider(name):
    name = re.sub(r"\s+", " ", str(name)).strip()
    alias = PROVIDER_ALIASES.get(_key(name))
    if alias:
        return alias
    if name.isupper() or name.islower():
        name = name.title()
    name = re.sub(r"'S\b", "'s", name)
    if name.endswith(", The"):
        name = "The " + name[:-5]
    name = re.sub(r",? (National Association|N\.A\.)$", "", name)
    words = [WORD_FIXES.get(word, word) for word in name.split(" ")]
    words[0] = words[0][:1].upper() + words[0][1:]
    return " ".join(words)


def clean_name(name):
    name = re.sub(r"\s+", " ", str(name)).strip().rstrip(".")
    return name.title() if name.isupper() and len(name) > 4 else name


def survey_date_from(url):
    """'…cfpb_tccp-data_2023-07-01_2023_12-31.xlsx' -> '2023-12-31' (the last date in the name)."""
    dates = re.findall(r"(20\d\d)[-_](\d\d)[-_](\d\d)", url.rsplit("/", 1)[-1])
    return "-".join(dates[-1]) if dates else None


def _annual_fee(row):
    fee_type = (_get(row, "Periodic Fee Type") or "").lower()
    annual = number(_get(row, "Annual Fee"))
    if annual is not None:
        return annual
    monthly = number(_get(row, "Monthly Fee"))
    if monthly is not None:
        return round(monthly * 12, 2)
    other_name = " ".join(filter(None, (_get(row, "Other Periodic Fee Name"), _get(row, "Other Periodic Fee Frequency")))).lower()
    other = number(_get(row, "Other Periodic Fee Amount"))
    if other is not None and "annual" in other_name and "user" not in other_name:
        return other
    low = number(_get(row, "Periodic min"))
    if low is not None:
        return low
    if not fee_type:
        return 0.0  # the plan reports no periodic fee
    if fee_type and "annual" not in fee_type and "monthly" not in fee_type:
        return 0.0 if other is not None else None  # only authorised-user style fees
    return None


def _fx(row):
    answer = _get(row, "Foreign Transaction Fees?")
    if _no(answer):
        return "None"
    pct = _pct_text(_get(row, "Foreign Transaction Fee (%)"))
    dollars = _money_text(_get(row, "Foreign Transaction Fee ($)"))
    minimum = _money_text(_get(row, "Minimum Foreign Transaction Fee Amount"))
    parts = " or ".join(filter(None, (pct, dollars)))
    if parts:
        return parts + (f" (min {minimum})" if minimum else "")
    if "fee-free foreign" in (_get(row, "Card Features") or "").lower():
        return "None"
    detail = _get(row, "Foreign Transaction Fee Calculation")
    if detail and re.search(r"\d", detail):
        return _short(detail)
    return "Yes" if _yes(answer) else None


def _cash(row):
    apr = _apr(_get(row, "Advance APR median")) or _apr(_get(row, "Advance APR min"))
    offered = _get(row, "Cash Advance APR Offered?")
    fees = _get(row, "Cash Advance Fees?")
    pct = _pct_text(_get(row, "Cash Advance Fee (%)"))
    dollars = _money_text(_get(row, "Cash Advance Fee ($)"))
    minimum = _money_text(_get(row, "Minimum Cash Advance Fee Amount"))
    parts = []
    if apr is not None:
        parts.append(f"APR {apr:g}%")
    if dollars and dollars == minimum and pct:
        dollars = None
    fee = " or ".join(filter(None, (pct, dollars)))
    if fee:
        parts.append(f"fee {fee}" + (f" (min {minimum})" if minimum and number(minimum) else ""))
    elif minimum and number(minimum):
        parts.append(f"fee {minimum}")
    elif _no(fees) and parts:
        parts.append("no fee")
    if not parts:
        return "Not offered" if _no(offered) and _no(fees) else None
    return ", ".join(parts)


REWARD_WORDS = (("cashback", "Cash back"), ("travel", "Travel"), ("other", "Other"))


def _rewards(row):
    kinds = (_get(row, "Rewards") or "").lower()
    found = [label for word, label in REWARD_WORDS if word in kinds]
    if not found:
        return None
    if found == ["Other"]:
        detail = (_get(row, "Other Rewards") or "").strip().splitlines()
        detail = detail[0].strip() if detail else ""
        if detail and detail.lower() not in ("other", "other rewards"):
            return _short(detail)
    return ", ".join(found[:1] + [label.lower() for label in found[1:]]) + " rewards"


def _card_type(row, provider, name):
    text = f"{name} {provider}".lower()
    network = None
    for word, label in (("american express", "American Express"), ("amex", "American Express"),
                        ("mastercard", "Mastercard"), ("master card", "Mastercard"),
                        ("visa", "Visa"), ("discover", "Discover")):
        if word in text:
            network = label
            break
    kinds = []
    if _yes(_get(row, "Secured Card")) or re.search(r"\bsecured?\b", name.lower()):
        kinds.append("Secured")
    if re.search(r"\bstudents?\b", name.lower()):
        kinds.append("Student")
    return ", ".join(filter(None, [network] + kinds)) or None


def _intro_months(row):
    months = []
    for rate, length in (("Intro APR min", "Median Length of Introductory APR"),
                         ("Transfer APR min", "Median Length of Balance Transfer APR")):
        value = number(_get(row, rate))
        span = number(_get(row, length))
        if value == 0 and span:
            months.append(int(span))
    return max(months) if months else None


def _url(row):
    website = (_get(row, "Website for Consumer") or "").strip()
    website = website.split()[0] if website else ""
    if website.lower().startswith("www."):
        website = "https://" + website
    if re.match(r"https?://[^/\s]+\.[a-z]{2,}", website, re.I):
        return website
    return HOMEPAGE


def map_row(row, survey_date):
    """One parsed TCCP row -> a `cards` offer (id not yet de-duplicated)."""
    provider = clean_provider(_get(row, "Institution Name"))
    name = clean_name(_get(row, "Product Name"))
    apr_median = _apr(_get(row, "Purchase APR median"))
    apr_min = _apr(_get(row, "Purchase APR min"))
    apr_max = _apr(_get(row, "Purchase APR max"))
    apr = apr_median if apr_median is not None else apr_min
    if apr is None:
        tiers = [_apr(_get(row, f"Purchase APR {tier}")) for tier in ("great", "good", "poor", "no score")]
        tiers = [value for value in tiers if value is not None]
        apr = min(tiers) if tiers else None

    note = f"CFPB survey as of {survey_date}"
    if apr is not None:
        basis = "median" if apr_median is not None else "lowest"
        note += f"; APR is the {basis} purchase APR the issuer reported"
        if apr_min is not None and apr_max is not None and apr_max > apr_min:
            note += f" (range {apr_min:g}-{apr_max:g}%)"
    if _yes(_get(row, "Requirements for Opening")):
        note += "; membership or eligibility requirements apply"
    note += "."

    return {
        "id": f"us-cfpb-{slug(provider)}-{slug(name)}"[:150].rstrip("-"),
        "country": "US",
        "category": "cards",
        "provider": provider,
        "name": name,
        "url": _url(row),
        "currency": "USD",
        "terms": {
            "annual_fee": _annual_fee(row),
            "apr": apr,
            "fx": _fx(row),
            "cash": _cash(row),
            "rewards": _rewards(row),
            "card_type": _card_type(row, provider, name),
            "intro_apr_months": _intro_months(row),
        },
        "note": note,
        "source": {"id": SOURCE["id"], "kind": SOURCE["kind"], "url": HOMEPAGE, "licence": SOURCE["licence"]},
    }


def is_national(row):
    availability = _get(row, "Availability of Credit Card Plan")
    return availability is None or "national" in availability.lower()


def build_offers(records, survey_date):
    """National plans -> offers with unique ids, in a stable order."""
    offers, seen = [], {}
    mapped = [map_row(row, survey_date or _get(row, "Report Date") or "unknown date")
              for row in records if is_national(row)]
    # Plans that share a name get -2, -3 ... in an order set by their terms, not by
    # where they sit in the sheet, so a reshuffled survey keeps the same ids.
    mapped.sort(key=lambda offer: (offer["id"], json.dumps(offer, sort_keys=True, default=str)))
    for offer in mapped:
        base = offer["id"]
        count = seen.get(base, 0) + 1
        seen[base] = count
        if count > 1:
            offer["id"] = f"{base[:146].rstrip('-')}-{count}"
        offers.append(offer)
    return offers


# --- collect --------------------------------------------------------------

def find_latest(html, base=HOMEPAGE):
    links = set(re.findall(r"""["'(]([^"'()\s]*cfpb_tccp-data_[^"'()\s]*\.xlsx)""", html, re.I))
    dated = [(survey_date_from(link), urljoin(base, link)) for link in links]
    dated = [item for item in dated if item[0]]
    return max(dated) if dated else (None, None)


def collect(ctx):
    date, url = None, None
    try:
        date, url = find_latest(ctx.fetch.text(HOMEPAGE))
    except Exception as error:  # the page moved or failed: use the known file
        ctx.log(f"could not read the survey page ({error}); using the known file")
    if not url:
        url = KNOWN_FILE
        date = survey_date_from(url)
    ctx.log(f"reading {url}")
    records = parse_xlsx(ctx.fetch.get(url))
    report_dates = sorted({_get(row, "Report Date") for row in records if _get(row, "Report Date")})
    if report_dates and re.fullmatch(r"\d{4}-\d\d-\d\d", report_dates[-1]):
        date = report_dates[-1]
    offers = build_offers(records, date)
    ctx.log(f"{len(records)} plans, {len(offers)} offered nationally (survey {date})")
    for offer in offers[:QUICK_LIMIT] if ctx.quick else offers:
        yield offer
