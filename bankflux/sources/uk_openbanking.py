"""United Kingdom: Open Banking Open Data API v2.2, personal current accounts.

The CMA-ordered banks publish their personal current accounts (PCA) as open
data. Each bank group has its own endpoint (curated/uk-openbanking.json); one
response can hold several brands (HSBC UK and first direct, for example).

Mapping (pure, see map_product): one PCA product -> one `checking` offer.
- fee: monthly account fee (ServiceCAccountFee*), 0 when none is stated
- foreign_payment: non-sterling purchase/transaction fee
- atm: non-sterling cash withdrawal fee
- overdraft_rate: representative APR of the arranged overdraft, else its highest EAR
Note: CoreProduct.MonthlyMaximumCharge is the unarranged overdraft cap, not a fee.
"""

import re

from ..http import Blocked, FetchError, Gone
from ..model import number, slug

SOURCE = {
    "id": "uk-openbanking",
    "kind": "official",
    "title": "Open Banking Open Data (personal current accounts)",
    "homepage": "https://www.openbanking.org.uk/open-data-apis/",
    "licence": "Open Banking Limited Open Licence (https://www.openbanking.org.uk/open-licence)",
    "categories": ["checking"],
    "countries": ["UK"],
}

BRAND_NAMES = {
    "santander uk plc": "Santander",
    "santander": "Santander",
    "danskebank": "Danske Bank",
    "danske bank": "Danske Bank",
    "rbs": "Royal Bank of Scotland",
    "royal bank of scotland": "Royal Bank of Scotland",
    "ulster bank (ni)": "Ulster Bank",
    "ulster bank": "Ulster Bank",
    "nationwide building society": "Nationwide",
    "natwest": "NatWest",
    "hsbc uk": "HSBC UK",
    "hsbc": "HSBC UK",
    "first direct": "first direct",
    "lloyds bank": "Lloyds Bank",
    "the co-operative bank": "The Co-operative Bank",
}

MONTHLY_FEE_TYPES = ("ServiceCAccountFeeMonthly", "ServiceCAccountFee", "ServiceCAccountFeeQuarterly")
FOREIGN_FEE_TYPES = ("IntlPayPurchaseNonSterling", "IntlPayTransNonSterling", "IntlPayTransRateNonSterling")
ATM_FEE_TYPES = ("ATMNonSterlingWithdrawal", "ATMAbroad")
FREQUENCY_MONTHS = {
    "monthly": 1, "statementmonthly": 1, "permonth": 1, "quarterly": 3, "perquarter": 3,
    "halfyearly": 6, "yearly": 12, "annual": 12, "peryear": 12, "weekly": 12 / 52,
}
SKIP_NAME = re.compile(r"tariff|in trust|business", re.I)


# ---------------------------------------------------------------- helpers

def brand_name(name):
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    return BRAND_NAMES.get(name.lower(), name)


def offer_id(provider, product, with_name=False):
    """Built from the product Identification; banks reuse one Identification for several
    products (NatWest 'Graduate' and 'Student' are both '17'), then the name is added."""
    key = product.get("Identification") or product.get("Name")
    if with_name and product.get("Identification") and product.get("Name"):
        key = f"{product['Identification']} {product['Name']}"
    return f"uk-openbanking-{slug(provider)}-{slug(key)}"[:150].rstrip("-")


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def brands_of(body):
    """Brand dicts from a v2.2 response; tolerates Brand as a dict (Nationwide)."""
    brands = []
    for item in as_list((body or {}).get("data")):
        brands.extend(brand for brand in as_list(item.get("Brand")) if isinstance(brand, dict))
    return brands


def fee_details(state):
    details = []
    for group in as_list(state.get("OtherFeesCharges")):
        details.extend(as_list(group.get("FeeChargeDetail")))
    return details


def notes_text(item):
    notes = [note for note in as_list(item.get("Notes")) if isinstance(note, str) and note.strip()]
    return re.sub(r"\s+", " ", " ".join(notes)).strip()


def short(text, limit=160):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "…"
    return text


def https(url):
    url = str(url or "").strip()
    return "https://" + url[len("http://"):] if url.startswith("http://") else url


def pick_state(product):
    """The Regular marketing state, else the first one."""
    states = [state for state in as_list(product.get("PCAMarketingState")) if isinstance(state, dict)]
    regular = [state for state in states if str(state.get("MarketingState", "")).lower() == "regular"]
    return (regular or states or [None])[0]


def rate_text(value):
    rate = number(value)
    return None if rate is None else f"{rate:g}%"


# ---------------------------------------------------------------- mapping

def monthly_fee(fees):
    """(fee per month, evidence) from the account fee lines, (0.0, None) when none is stated."""
    for fee_type in MONTHLY_FEE_TYPES:
        for fee in fees:
            if fee.get("FeeType") != fee_type:
                continue
            amount = number(fee.get("FeeAmount"))
            if amount is None:
                continue
            frequency = re.sub(r"[^a-z]", "", str(fee.get("ApplicationFrequency") or "").lower())
            months = FREQUENCY_MONTHS.get(frequency, 3 if fee_type.endswith("Quarterly") else 1)
            evidence = notes_text(fee) or fee_type
            return round(amount / months, 2), short(f"{evidence}: £{amount:.2f}", 200)
    return 0.0, None


def foreign_fee(fees):
    for fee_type in FOREIGN_FEE_TYPES:
        for fee in fees:
            if fee.get("FeeType") == fee_type and rate_text(fee.get("FeeRate")) is not None:
                text = rate_text(fee.get("FeeRate"))
                evidence = notes_text(fee)
                return text, short(f"{fee_type} {text}" + (f": {evidence}" if evidence else ""), 200)
    return None, None


def atm_fee(fees):
    parts, evidence = [], []
    for fee in fees:
        if fee.get("FeeType") not in ATM_FEE_TYPES:
            continue
        rate, amount = rate_text(fee.get("FeeRate")), number(fee.get("FeeAmount"))
        piece = rate if rate is not None else (f"£{amount:.2f}" if amount is not None else None)
        if piece and piece not in parts:
            parts.append(piece)
            evidence.append(f"{fee.get('FeeType')} {piece}")
    if not parts:
        return None, None
    nonzero = [part for part in parts if number(part)]
    text = ("Cash abroad: " + " + ".join(nonzero) + " fee") if nonzero else "Cash abroad: no non-sterling fee"
    return text, "; ".join(evidence)


def overdraft_rate(state):
    """Representative APR of the arranged overdraft, else the highest arranged EAR."""
    representative, ears = [], []
    for overdraft in as_list(state.get("Overdraft")):
        for band_set in as_list(overdraft.get("OverdraftTierBandSet")):
            label = str(band_set.get("Identification") or "").lower()
            authorised = band_set.get("AuthorisedIndicator")
            if authorised is False or re.search(r"un+a(rr|uth)", label):
                continue
            for band in as_list(band_set.get("OverdraftTierBand")):
                apr = number(band.get("RepresentativeAPR"))
                ear = number(band.get("EAR"))
                if apr is not None:
                    representative.append(apr)
                if ear is not None:
                    ears.append(ear)
    if representative:
        return max(representative)
    return max(ears) if ears and max(ears) > 0 else None


def map_product(product, brand, with_name=False):
    """Map one PCA product dict to a checking offer, or None when out of scope.
    `with_name` adds the product name to the id when its Identification is not unique."""
    if not isinstance(product, dict) or product.get("OnSaleIndicator") is False:
        return None
    name = short(product.get("Name"), 120)
    if not name or SKIP_NAME.search(name):
        return None
    state = pick_state(product)
    if state is None:
        return None
    core = state.get("CoreProduct") or {}
    url = https(core.get("ProductURL"))
    if not url.startswith("https://"):
        return None
    provider = brand_name(brand)
    fees = fee_details(state)
    terms, evidence = {}, {}
    terms["fee"], fee_evidence = monthly_fee(fees)
    if fee_evidence:
        evidence["fee"] = fee_evidence
    foreign, foreign_evidence = foreign_fee(fees)
    if foreign:
        terms["foreign_payment"] = foreign
        evidence["foreign_payment"] = foreign_evidence
    atm, atm_evidence = atm_fee(fees)
    if atm:
        terms["atm"] = atm
        evidence["atm"] = atm_evidence
    rate = overdraft_rate(state)
    if rate is not None:
        terms["overdraft_rate"] = rate
    offer = {
        "id": offer_id(provider, product, with_name),
        "country": "UK",
        "category": "checking",
        "provider": provider,
        "name": name,
        "url": url,
        "currency": "GBP",
        "terms": terms,
        "source": {"id": SOURCE["id"], "kind": SOURCE["kind"], "url": SOURCE["homepage"],
                   "licence": SOURCE["licence"]},
    }
    if re.search(r"student|graduate|grad\b|mini|junior|teen|young|under 1[0-9]", name, re.I):
        offer["note"] = "Only open to some customers (for example students, graduates or young people)."
    elif re.search(r"premier|private|reward black|platinum|ufirst", name, re.I):
        offer["note"] = "Premium account with income or balance requirements."
    if evidence:
        offer["evidence"] = evidence
    terms_url = https(core.get("TcsAndCsURL"))
    if terms_url.startswith("https://"):
        offer["references"] = [{"label": "Terms and conditions", "url": terms_url}]
    return offer


def needs_name(provider, product, shared, previous):
    """Whether the id includes the product name. An id that already exists keeps its
    form, so a bank adding a product with a reused Identification renames nothing."""
    if offer_id(provider, product, True) in previous:
        return True
    plain = previous.get(offer_id(provider, product, False))
    if shared and plain is not None:
        # The short id belongs to whichever product had it first.
        return plain.get("name") != short(product.get("Name"), 120)
    return shared


def map_response(body, endpoint_url=None, previous=None):
    """All offers in one endpoint response plus the ids of every listed product, by provider.
    `previous` (id -> offer) keeps existing ids stable."""
    offers, listed = [], {}
    previous = previous or {}
    for brand in brands_of(body):
        provider = brand_name(brand.get("BrandName"))
        ids = listed.setdefault(provider, set())
        products = [product for product in as_list(brand.get("PCA")) if isinstance(product, dict)]
        names = {}
        for product in products:
            names.setdefault(product.get("Identification"), set()).add(product.get("Name"))
        for product in products:
            shared = len(names.get(product.get("Identification"), ())) > 1
            with_name = needs_name(provider, product, shared, previous)
            ids.add(offer_id(provider, product, with_name))
            offer = map_product(product, brand.get("BrandName"), with_name)
            if offer:
                if endpoint_url:
                    offer["source"]["url"] = endpoint_url
                offers.append(offer)
    return offers, listed


# ---------------------------------------------------------------- collect

def gone_ids(previous, listed, providers):
    """Earlier offers of these providers whose product is no longer in the bank's list.
    A brand whose list is empty, or would lose more than half its offers at once, is
    skipped: that looks like a broken response, not a withdrawn range."""
    result = set()
    for provider in providers:
        ids = listed.get(provider, set())
        before = {key for key, offer in previous.items() if offer.get("provider") == provider}
        missing = before - ids
        if ids and len(missing) * 2 <= len(before):
            result |= missing
    return result


def collect(ctx):
    endpoints = [entry for entry in ctx.curated("uk-openbanking.json")["endpoints"] if entry.get("active")]
    blocked, seen = 0, set()
    for entry in endpoints:
        headers = {"Accept": entry["accept"]} if entry.get("accept") else None
        try:
            body = ctx.fetch.json(entry["url"], headers)
        except Blocked as error:
            blocked += 1
            ctx.log(f"{entry['name']}: blocked ({error})")
            continue
        except (Gone, FetchError) as error:
            ctx.log(f"{entry['name']}: failed ({error})")
            continue
        try:
            offers, listed = map_response(body, entry["url"], ctx.previous)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            ctx.log(f"{entry['name']}: could not read the response ({type(error).__name__}: {error})")
            continue
        if listed:
            # Only brands present in this successful response; a brand missing from it
            # (renamed or a partial response) is left alone.
            for offer_id_ in sorted(gone_ids(ctx.previous, listed, set(listed))):
                ctx.gone(offer_id_)
        ctx.log(f"{entry['name']}: {len(offers)} offers")
        for offer in offers:
            if offer["id"] not in seen:
                seen.add(offer["id"])
                yield offer
    if endpoints and blocked == len(endpoints):
        raise Blocked("every Open Banking endpoint refused access")
