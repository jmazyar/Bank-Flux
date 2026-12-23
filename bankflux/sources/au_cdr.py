"""Australia: Consumer Data Right (CDR) Product Reference Data.

Every Australian bank publishes its products through the public, unauthenticated
CDR Product Reference Data API. The CDR Register lists the brands and the base
URI of each brand's API:

    GET https://api.cdr.gov.au/cdr-register/v1/banking/data-holders/brands/summary   (x-v: 2)
    GET {productBaseUri}/cds-au/v1/banking/products?product-category=...              (list)
    GET {productBaseUri}/cds-au/v1/banking/products/{productId}                       (detail)

Banks run different API versions, so the list and detail calls send a preferred
`x-v` and fall back once to an older version on 400/406/422.

Mapping (pure functions, see map_product):
- TRANS_AND_SAVINGS_ACCOUNTS -> checking or savings (by name, card access and rates)
- CRED_AND_CHRG_CARDS        -> cards
Tailored, business, restricted-eligibility, offset, term and foreign currency
products are skipped.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlsplit

from ..http import Blocked, FetchError, Gone
from ..model import number, slug

REGISTER = "https://api.cdr.gov.au/cdr-register/v1/banking/data-holders/brands/summary"
CATEGORIES = ("TRANS_AND_SAVINGS_ACCOUNTS", "CRED_AND_CHRG_CARDS")

SOURCE = {
    "id": "au-cdr",
    "kind": "official",
    "title": "Consumer Data Right product data",
    "homepage": "https://www.cdr.gov.au/",
    "licence": "Public CDR Product Reference Data published by Australian banks under the Consumer Data Right",
    "categories": ["checking", "savings", "cards"],
    "countries": ["AU"],
}

# Preferred x-v first, then one older fallback. Banks that ignore x-min-v need an exact version.
LIST_VERSIONS = (("6", "1"), ("4", "1"))
DETAIL_VERSIONS = (("7", "1"), ("6", "1"))
VERSION_ERRORS = (400, 406, 422)

QUICK_BRANDS = ("CommBank", "Ubank", "ING BANK (Australia) Ltd")
QUICK_DETAILS = {"TRANS_AND_SAVINGS_ACCOUNTS": 5, "CRED_AND_CHRG_CARDS": 3}
MAX_DETAILS = 120          # per brand in a full run
MAX_PAGES = 10
WORKERS = 6                # brands fetched in parallel; the Fetcher paces each host

# Brands that only offer business banking, home loans or payments.
SKIP_BRAND = re.compile(
    r"business|commbiz|wholesale|home loan|tyro|thriday|myob|paypal|unloan|liberty financial"
    r"|connective|afg |tiimely|aussie|nrma|ddh graham|boq specialist", re.I)

# Products that are not for the general public or not comparable with the rest.
SKIP_PRODUCT = re.compile(
    r"business|corporate|commercial|procurement|virtual card|company|enterprise|agri|farm"
    r"|term deposit|fixed term|offset|smsf|self.managed|super\b|trust|foreign currency|fx account"
    r"|investment|cash management|notice|private bank|society|club|community|charit|not.for.profit"
    r"|pension|retire|youth|kids|junior|teen|student|child|staff|mortgage|home loan|line of credit"
    r"|deposit bond|bonus saver plus|purchase card|travel card|prepaid", re.I)
SKIP_ELIGIBILITY = {"BUSINESS", "STAFF", "MAX_AGE", "PENSION_RECIPIENT", "MIN_TURNOVER", "STUDENT"}

SAVINGS_NAME = re.compile(r"sav(e|er|ings?)\b|saver|goal|bonus|reward saver|high interest|at.call|netsaver|maximiser|incentive", re.I)
CHECKING_NAME = re.compile(r"everyday|transaction|access|spend|cheque|bills|complete|smart|streamline|classic|orange everyday|choice|basic|debit", re.I)

BRAND_NAMES = {
    "NATIONAL AUSTRALIA BANK": "NAB",
    "ING BANK (Australia) Ltd": "ING",
    "ANZ": "ANZ Australia",
    "Westpac": "Westpac Australia",
    "ME Bank - ME Go": "ME Bank",
    "AMP - My AMP": "AMP Bank",
    "Coles Credit Cards": "Coles",
    "Kogan Money Credit Cards": "Kogan Money",
    "Qantas Money Credit Cards": "Qantas Money",
    "HSBC": "HSBC Australia",
    "BNK Bank (Goldfields Money/BCHL)": "BNK Bank",
    "Royal Automobile Club of Queensland (RACQ)": "RACQ Bank",
    "ORANGE CREDIT UNION LTD": "Orange Credit Union",
    "QBANK": "QBank",
}


# ---------------------------------------------------------------- small helpers

def brand_name(name):
    """Clean register brand names: 'Macquarie Bank Limited' -> 'Macquarie Bank'."""
    name = (name or "").strip()
    if name in BRAND_NAMES:
        return BRAND_NAMES[name]
    cleaned = re.sub(r"\s+(Ltd\.?|Limited|LTD|Pty)$", "", name, flags=re.I).strip()
    return cleaned or name


def offer_id(provider, product_id):
    return f"au-cdr-{slug(provider)}-{slug(product_id)}"[:150].rstrip("-")


def pct(value):
    """CDR rates are decimals ('0.0250' = 2.5%). Return a percentage rounded to 4 places."""
    rate = number(value)
    if rate is None:
        return None
    return round(rate * 100 if rate < 1 else rate, 4)


def months_of(duration):
    """ISO 8601 duration ('P1M', 'P1Y', 'P6M', 'P2W', 'P30D') -> months, or None."""
    match = re.fullmatch(r"P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?", str(duration or "").strip().upper())
    if not match or not any(match.groups()):
        return None
    years, months, weeks, days = (int(part or 0) for part in match.groups())
    return years * 12 + months + weeks * 12 / 52 + days / 30.4375


PERIOD_WORDS = (  # checked in order: "half-yearly" before "yearly"
    (r"half.?year|semi.?annual|bi.?annual|six.?month", 6),
    (r"annual|year|\bp\.?a\b", 12),
    (r"quarter", 3),
    (r"fortnight", 12 / 26),
    (r"week", 12 / 52),
    (r"month", 1),
)


def period_months(value):
    """Months in a fee period: ISO 8601 ('P1Y') or words ('PAY YEARLY', 'MONTHLY'); None if unreadable."""
    months = months_of(value)
    if months:
        return months
    text = str(value or "")
    for pattern, months in PERIOD_WORDS:
        if re.search(pattern, text, re.I):
            return months
    return None


def money_text(amount):
    return f"A${amount:,.2f}"


def fee_amount(fee):
    """Fixed amount of a fee or discount in both v7 (fixedAmount) and older (amount) shapes."""
    fixed = fee.get("fixedAmount")
    if isinstance(fixed, dict) and fixed.get("amount") is not None:
        return number(fixed["amount"])
    return number(fee.get("amount"))


def fee_rate(fee):
    """Percentage rate of a rate-based fee (v7 rateBased or older *Rate fields)."""
    for key in ("rateBased", "transactionRate", "balanceRate", "accruedRate"):
        value = fee.get(key)
        if isinstance(value, dict):
            value = value.get("rate")
        if value is not None:
            return pct(value)
    return None


def fee_range(fee):
    rate_based = fee.get("rateBased") if isinstance(fee.get("rateBased"), dict) else {}
    span = rate_based.get("amountRange") or {}
    low = number(span.get("feeMinimum") or fee.get("feeMinimum"))
    high = number(span.get("feeMaximum") or fee.get("feeMaximum"))
    parts = []
    # Banks fill unused limits with placeholders such as 0.01 or 9,999,999.99.
    low = low if low and low > 0.01 else None
    high = high if high and high < 99_999 else None
    if low:
        parts.append(f"min {money_text(low)}")
    if high:
        parts.append(f"max {money_text(high)}")
    return f" ({', '.join(parts)})" if parts else ""


def fee_text(fee):
    rate, amount = fee_rate(fee), fee_amount(fee)
    if rate is not None:
        return f"{rate:g}%{fee_range(fee)}"
    if amount is not None:
        return "free" if amount == 0 else money_text(amount)
    return None


def evidence_for(fee):
    text = fee_text(fee)
    return f"{fee.get('name', '').strip()}: {text}" if text else fee.get("name", "").strip()


def sentence(text, limit=220):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "…"
    return text


def first_sentence(text, limit=180):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    head = re.split(r"(?<=[a-z0-9)])\.\s", text, maxsplit=1)[0]
    return sentence(head, limit).rstrip(".")


def end(text):
    return text if text.endswith(("…", ".", "!", "?")) else text + "."


def period_text(months):
    names = {1: "month", 12: "year", 3: "quarter", 6: "half-year", 12 / 52: "week", 12 / 26: "fortnight"}
    if not months:
        return ""
    return f" per {names[months]}" if months in names else f" per {months:g} months"


def product_url(detail, brand):
    info = detail.get("additionalInformation") or {}
    application, overview = detail.get("applicationUri"), info.get("overviewUri")
    candidates = [application, overview]
    if application and urlsplit(application).path in ("", "/") and overview:
        candidates = [overview, application]
    for url in candidates + [brand.get("website") or brand_website(brand)]:
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            return url
    return None


def brand_website(brand):
    """The register has no website field; the logo host is usually the bank's site."""
    host = urlsplit(brand.get("logoUri") or "").netloc
    return f"https://{host}/" if host else None


# ---------------------------------------------------------------- classification

def is_excluded(product):
    """True for products this adapter never lists (from list or detail data)."""
    if product.get("isTailored") is True:
        return True
    text = " ".join(str(product.get(key) or "") for key in ("name", "applicationUri"))
    if SKIP_PRODUCT.search(text) or re.search(r"/business/", text, re.I):
        return True
    for rule in product.get("eligibility") or []:
        if rule.get("eligibilityType") in SKIP_ELIGIBILITY:
            return True
    return False


def deposit_rates(detail, kind):
    return [rate for rate in detail.get("depositRates") or [] if rate.get("depositRateType") == kind]


def classify(detail):
    """checking | savings | cards | None for a product detail."""
    category = detail.get("productCategory")
    if category == "CRED_AND_CHRG_CARDS":
        return "cards"
    if category != "TRANS_AND_SAVINGS_ACCOUNTS":
        return None
    name = detail.get("name") or ""
    top = max((pct(rate.get("rate")) or 0 for kind in ("VARIABLE", "BONUS")
               for rate in deposit_rates(detail, kind)), default=0)
    has_card = any(feature.get("featureType") == "CARD_ACCESS" for feature in detail.get("features") or [])
    if SAVINGS_NAME.search(name):
        if not CHECKING_NAME.search(name):
            return "savings" if top > 0 else None
        # 'Smart Saver', 'Everyday Saver', 'Instant Access Savings': savings unless it has a card.
        if top > 0 and not has_card:
            return "savings"
    if CHECKING_NAME.search(name) or has_card:
        return "checking"
    if top >= 1:
        return "savings"
    return "checking"


# ---------------------------------------------------------------- mapping

def _base(detail, brand, category):
    provider = brand_name(brand.get("brandName") or detail.get("brandName") or detail.get("brand"))
    url = product_url(detail, brand)
    return {
        "id": offer_id(provider, detail["productId"]),
        "country": "AU",
        "category": category,
        "provider": provider,
        "name": sentence(detail.get("name"), 120),
        "url": url,
        "currency": "AUD",
        "terms": {},
        "source": {
            "id": SOURCE["id"], "kind": SOURCE["kind"], "licence": SOURCE["licence"],
            "url": detail_url(brand.get("productBaseUri") or "", detail["productId"]) if brand.get("productBaseUri") else SOURCE["homepage"],
        },
    }


# Periodic fees that are not the regular account or card fee.
NOT_REGULAR_FEE = (r"paper|statement|additional|supplementary|cheque|late|dishonour|replacement"
                   r"|dorman|inactiv|overdrawn|overdraw|business|closure|closing|archive|search|copy|interim")
CHECKING_FEE_EXCLUDE = NOT_REGULAR_FEE + r"|card fee|visa|mastercard|debit card"
CARD_FEE_EXCLUDE = NOT_REGULAR_FEE + r"|overlimit|over.limit|cash|balance transfer"


def _periodic(fees, include, exclude=CHECKING_FEE_EXCLUDE):
    """[(fee, amount, months or None)] of periodic fees whose name matches `include`.

    The period comes from additionalValue (ISO 8601 or words like 'PAY YEARLY'), else from the
    fee name ('Annual fee', 'Monthly fee'); None when neither says how often it is charged.
    """
    found = []
    for fee in fees:
        if fee.get("feeType") != "PERIODIC":
            continue
        name = fee.get("name") or ""
        if re.search(include, name, re.I) and not re.search(exclude, name, re.I):
            amount = fee_amount(fee)
            months = period_months(fee.get("additionalValue")) or period_months(name)
            if amount is not None:
                found.append((fee, amount, months))
    return found


FOREIGN_NAME = r"international|overseas|foreign|currency conversion|non.?aud"
NOT_FOREIGN_PURCHASE = (
    r"atm|cash|withdraw|transfer|telegraphic|payment to|draft|swift|inward|outward|tt\b"
    r"|replace|emerg|statement|paper|mail|(?<![a-z])pins?(?![a-z])|document|enquir|repurchase"
    r"|physical|cheque|travel money|banknote")


def _foreign_fee(fees):
    """Fee on card purchases in foreign currency, e.g. 'International transaction fee'.

    Prefers a percentage fee, then one named after purchases, conversion or transactions.
    """
    best, best_score = None, -1
    for fee in fees:
        name = fee.get("name") or ""
        if not re.search(FOREIGN_NAME, name, re.I) or re.search(NOT_FOREIGN_PURCHASE, name, re.I):
            continue
        if fee.get("feeType") in ("WITHDRAWAL", "CASH_ADVANCE", "DEPOSIT"):
            continue
        if fee_text(fee) is None:
            continue
        score = (2 if fee_rate(fee) is not None else 0) + (1 if re.search(r"purchase|conversion|transaction", name, re.I) else 0)
        if score > best_score:
            best, best_score = fee, score
    return best


def map_checking(detail, brand):
    offer = _base(detail, brand, "checking")
    terms, evidence = offer["terms"], {}
    fees = detail.get("fees") or []
    account = _periodic(fees, r"account|monthly|keeping|service|maintenance|^fee$")
    account.sort(key=lambda item: (not re.search(r"account|keeping", item[0].get("name", ""), re.I)))
    if account:
        fee, amount, months = account[0]
        # A fee whose period nobody states is unknown, not monthly.
        terms["fee"] = 0.0 if amount == 0 else round(amount / months, 2) if months else None
        evidence["fee"] = evidence_for(fee) + period_text(months)
        discounts = fee.get("discounts") or []
        if discounts and amount > 0:
            terms["fee_waiver"] = True
            conditions = []
            for discount in discounts:
                kind = discount.get("discountType")
                value = fee_amount(discount) if kind in ("DEPOSITS", "BALANCE") else None
                if kind == "DEPOSITS" and value:
                    terms["monthly_deposit"] = value
                if kind == "BALANCE" and value:
                    terms["min_balance"] = value
                for rule in discount.get("eligibility") or [{}]:
                    text = rule.get("additionalInfo") or discount.get("description")
                    if text and text not in conditions:
                        conditions.append(text)
            for text in conditions:
                match = re.search(r"deposit\w*\s+(?:of\s+)?(?:at least\s+)?\$\s?([\d,]+(?:\.\d+)?)", text, re.I)
                if match and "monthly_deposit" not in terms:
                    terms["monthly_deposit"] = number(match.group(1).replace(",", ""))
            if conditions:
                first = sorted(conditions, key=lambda text: not re.search(r"deposit", text, re.I))[0]
                first = first_sentence(first, 160)
                first = first[0].lower() + first[1:] if first[:2] != first[:2].upper() else first
                more = "; other ways to qualify exist" if len(conditions) > 1 else ""
                offer["note"] = end(f"The monthly fee is waived if {first}{more}")
        else:
            terms["fee_waiver"] = False
    else:
        terms["fee"] = 0.0
    foreign = _foreign_fee(fees)
    if foreign:
        terms["foreign_payment"] = fee_text(foreign)
        evidence["foreign_payment"] = evidence_for(foreign)
    atm = [fee for fee in fees if re.search(r"\batm", fee.get("name") or "", re.I)
           and not re.search(r"overseas|international|foreign|nz\b|abroad", fee.get("name") or "", re.I)]
    if atm:
        fee = atm[0]
        terms["atm"] = sentence(evidence_for(fee), 140)
        evidence["atm"] = evidence_for(fee)
    overdraft = [pct(rate.get("rate")) for rate in detail.get("lendingRates") or []
                 if rate.get("lendingRateType") == "OVERDRAFT" and pct(rate.get("rate")) is not None]
    if overdraft:
        terms["overdraft_rate"] = max(overdraft)
    if evidence:
        offer["evidence"] = evidence
    return offer


def _tier_cap(rates, best):
    caps = []
    for rate in rates:
        if pct(rate.get("rate")) != best:
            continue
        tiers = rate.get("tiers") or [{}]
        for tier in tiers:
            maximum = number(tier.get("maximumValue"))
            if maximum is None or (tier.get("unitOfMeasure") not in (None, "DOLLAR")):
                return None
            caps.append(maximum)
    return max(caps) if caps else None


def _conditions(rate):
    texts = []
    value = rate.get("additionalValue")
    if value and not re.fullmatch(r"P[\dYMWD]+", str(value)):
        texts.append(value)
    for condition in rate.get("applicabilityConditions") or []:
        if condition.get("additionalInfo"):
            texts.append(condition["additionalInfo"])
    if not texts and rate.get("additionalInfo"):
        texts.append(rate["additionalInfo"])
    return texts


TOTAL_RATE = re.compile(r"total (?:interest )?rate|(?:includes|inclusive of) the (?:base|variable|standard)"
                        r"|instead of the (?:base|variable|standard)|replaces the (?:base|variable|standard)", re.I)


def map_savings(detail, brand):
    offer = _base(detail, brand, "savings")
    terms, evidence = offer["terms"], {}
    variable, bonus = deposit_rates(detail, "VARIABLE"), deposit_rates(detail, "BONUS")
    base = max((pct(rate.get("rate")) for rate in variable if pct(rate.get("rate")) is not None), default=None)
    extra = max((pct(rate.get("rate")) for rate in bonus if pct(rate.get("rate")) is not None), default=None)
    if base is None and extra is None:
        return None
    best = next((rate for rate in bonus if pct(rate.get("rate")) == extra), {}) if extra else {}
    conditions = _conditions(best)
    # Some banks publish the bonus as the whole rate ('Bonus rate is the total rate payable').
    total = bool(extra) and any(TOTAL_RATE.search(text) for text in conditions + [str(best.get("additionalInfo") or "")])
    terms["rate"] = round(max(base or 0, extra or 0) if total else (base or 0) + (extra or 0), 4)
    terms["ongoing"] = base
    promo = months_of(best.get("additionalValue"))
    if not promo and total:
        match = re.search(r"first\s+(\d{1,2})\s+months?", " ".join(conditions), re.I)
        promo = int(match.group(1)) if match else None
    terms["promo_months"] = round(promo) if promo else 0
    if extra:
        terms["promo_cap"] = _tier_cap(bonus, extra)
        if total:
            span = f" for {terms['promo_months']} months" if terms["promo_months"] else ""
            after = f" instead of the {base:g}% variable rate" if base is not None else ""
            offer["note"] = end(f"The {extra:g}% rate applies{span}{after}")
        if conditions:
            if not total:
                offer["note"] = end(f"The {extra:g}% bonus needs: " + first_sentence(conditions[0]))
            evidence["rate"] = sentence(f"Bonus {extra:g}%: {conditions[0]}", 200)
        if base is not None:
            evidence["ongoing"] = f"Variable rate {base:g}%"
    elif base is not None:
        terms["promo_cap"] = None
        evidence["rate"] = f"Variable rate {base:g}%"
    text = " ".join(str(detail.get(key) or "") for key in ("name", "description"))
    terms["access"] = not re.search(r"notice|term deposit|fixed term", text, re.I)
    for constraint in detail.get("constraints") or []:
        if constraint.get("constraintType") in ("OPENING_BALANCE", "MIN_BALANCE"):
            value = number(constraint.get("additionalValue"))
            if value is not None and constraint.get("constraintType") == "OPENING_BALANCE":
                terms["min_deposit"] = value
    terms["protection"] = "Financial Claims Scheme up to A$250,000 per account holder per bank"
    intro = [rate for rate in deposit_rates(detail, "INTRODUCTORY") if pct(rate.get("rate"))]
    if intro and "note" not in offer:
        rate = intro[0]
        months = months_of(rate.get("additionalValue"))
        span = f" for {months:g} months" if months else ""
        offer["note"] = f"New customers can get an extra {pct(rate.get('rate')):g}% introductory rate{span}."
    if evidence:
        offer["evidence"] = evidence
    return offer


def map_card(detail, brand):
    offer = _base(detail, brand, "cards")
    terms, evidence = offer["terms"], {}
    fees = detail.get("fees") or []
    annual = _periodic(fees, r"annual|account|card fee|monthly|yearly|membership|^fee$", exclude=CARD_FEE_EXCLUDE)
    if annual:
        fee, amount, months = annual[0]
        terms["annual_fee"] = 0.0 if amount == 0 else round(amount * 12 / months, 2) if months else None
        evidence["annual_fee"] = evidence_for(fee) + period_text(months)
    else:
        terms["annual_fee"] = 0.0
    rates = detail.get("lendingRates") or []
    purchase = [pct(rate.get("rate")) for rate in rates
                if rate.get("lendingRateType") == "PURCHASE" and pct(rate.get("rate"))]
    if purchase:
        terms["apr"] = max(purchase)
        evidence["apr"] = f"Purchase rate {terms['apr']:g}%"
    intro = [months_of(rate.get("additionalValue")) for rate in rates
             if rate.get("lendingRateType") in ("INTRODUCTORY", "BALANCE_TRANSFER", "PURCHASE")
             and pct(rate.get("rate")) == 0 and months_of(rate.get("additionalValue"))]
    if intro:
        terms["intro_apr_months"] = round(max(intro))
    cash_parts = []
    cash_fee = next((fee for fee in fees if fee.get("feeType") == "CASH_ADVANCE"
                     or re.search(r"cash advance", fee.get("name") or "", re.I)), None)
    if cash_fee and fee_text(cash_fee):
        cash_parts.append(f"fee {fee_text(cash_fee)}")
        evidence["cash"] = evidence_for(cash_fee)
    cash_rate = [pct(rate.get("rate")) for rate in rates if rate.get("lendingRateType") == "CASH_ADVANCE" and pct(rate.get("rate"))]
    if cash_rate:
        cash_parts.append(f"interest {max(cash_rate):g}%")
    if cash_parts:
        terms["cash"] = "Cash advance " + ", ".join(cash_parts)
    foreign = _foreign_fee(fees)
    if foreign:
        terms["fx"] = fee_text(foreign)
        evidence["fx"] = evidence_for(foreign)
    schemes = [art.get("cardScheme") for art in detail.get("cardArt") or [] if art.get("cardScheme")]
    if schemes:
        names = {"MASTERCARD": "Mastercard", "VISA": "Visa", "AMEX": "American Express", "EFTPOS": "eftpos"}
        terms["card_type"] = ", ".join(dict.fromkeys(names.get(s, s.title()) for s in schemes))
    for feature in detail.get("features") or []:
        if feature.get("featureType") in ("REWARDS_PROGRAM", "FREQUENT_FLYER", "CASHBACK_OFFER", "LOYALTY_PROGRAM"):
            text = first_sentence(feature.get("additionalInfo"), 120) or feature.get("additionalValue")
            if text:
                terms["rewards"] = sentence(text, 120)
                break
    if evidence:
        offer["evidence"] = evidence
    return offer


def map_product(detail, brand):
    """Map one CDR product detail to an offer, or None when it is out of scope."""
    if not detail or not detail.get("productId") or is_excluded(detail):
        return None
    category = classify(detail)
    mapper = {"checking": map_checking, "savings": map_savings, "cards": map_card}.get(category)
    offer = mapper(detail, brand) if mapper else None
    if offer and not offer.get("url"):
        return None
    return offer


# ---------------------------------------------------------------- fetching

def list_url(base, category, page_size=1000):
    return f"{base.rstrip('/')}/cds-au/v1/banking/products?product-category={category}&page-size={page_size}"


def detail_url(base, product_id):
    return f"{base.rstrip('/')}/cds-au/v1/banking/products/{quote(str(product_id), safe='')}"


class Versioned:
    """Remember which x-v works for one brand, trying one fallback on 400/406/422."""

    def __init__(self, fetch, versions):
        self.fetch, self.versions, self.working = fetch, versions, None

    def json(self, url):
        options = [self.working] if self.working else list(self.versions)
        for index, (version, minimum) in enumerate(options):
            headers = {"x-v": version}
            if minimum:
                headers["x-min-v"] = minimum
            try:
                body = self.fetch.json(url, headers)
            except (Gone, Blocked):
                raise
            except FetchError as error:
                if error.status in VERSION_ERRORS and index + 1 < len(options):
                    continue
                raise
            self.working = (version, minimum)
            return body
        raise FetchError(f"no supported version for {url}")


def products_of(body):
    """The product list of a list response; FetchError when the body is not shaped like one."""
    data = body.get("data") if isinstance(body, dict) else None
    products = data.get("products") if isinstance(data, dict) else data
    if not isinstance(products, list):
        raise FetchError("product list response has no data.products list")
    return products


def fetch_list(lister, base, category):
    """All products of one category, following links.next. Raises FetchError on failure."""
    url, products, seen = list_url(base, category), [], set()
    for _ in range(MAX_PAGES):
        body = lister.json(url)
        products.extend(products_of(body))
        seen.add(url)
        links = body.get("links")
        nxt = links.get("next") if isinstance(links, dict) else None
        if not nxt or nxt in seen:
            return products
        url = nxt
    raise FetchError(f"too many pages at {base}")


def collect_brand(ctx, brand):
    """Return (offers, gone_ids, listed_ids or None) for one brand; never raises for fetch errors."""
    base = brand["productBaseUri"]
    provider = brand_name(brand["brandName"])
    lister, details = Versioned(ctx.fetch, LIST_VERSIONS), Versioned(ctx.fetch, DETAIL_VERSIONS)
    listed, complete = {}, True
    for category in CATEGORIES:
        try:
            for product in fetch_list(lister, base, category):
                if product.get("productId"):
                    listed[str(product["productId"])] = product
        except FetchError as error:
            complete = False
            ctx.log(f"{provider}: {category} list failed ({error})")
    if not listed and complete:
        complete = False
        ctx.log(f"{provider}: product list is empty; not retiring any of its offers")
    offers, gone = [], []
    limits = dict(QUICK_DETAILS) if ctx.quick else {category: MAX_DETAILS for category in CATEGORIES}
    budget = MAX_DETAILS
    failures = 0
    for product_id, product in listed.items():
        if is_excluded(product) or budget <= 0:
            continue
        category = product.get("productCategory")
        if category not in CATEGORIES or limits.get(category, 0) <= 0:
            continue
        limits[category] -= 1
        budget -= 1
        try:
            body = details.json(detail_url(base, product_id))
        except Gone as error:
            # The product is still in the bank's list, so a 404 here is not proof that it is gone.
            gone.append(offer_id(provider, product_id))
            ctx.log(f"{provider}: detail {product_id} not found ({error}) although it is listed")
            continue
        except Blocked as error:
            ctx.log(f"{provider}: detail blocked ({error}); skipping the rest of this brand")
            break
        except FetchError as error:
            failures += 1
            ctx.log(f"{provider}: detail {product_id} failed ({error})")
            if failures >= 3:
                ctx.log(f"{provider}: too many detail failures, skipping the rest of this brand")
                break
            continue
        detail = body.get("data") or {}
        detail.setdefault("productId", product_id)
        detail.setdefault("productCategory", category)
        try:
            offer = map_product(detail, brand)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            ctx.log(f"{provider}: could not map {product_id} ({type(error).__name__}: {error})")
            continue
        if offer:
            offers.append(offer)
    listed_ids = {offer_id(provider, product_id) for product_id in listed} if complete else None
    return provider, offers, gone, listed_ids


def pick_brands(brands, quick):
    usable = [brand for brand in brands
              if brand.get("productBaseUri") and brand.get("brandName")
              and "banking" in (brand.get("industries") or ["banking"])
              and not SKIP_BRAND.search(brand["brandName"])]
    if quick:
        chosen = [brand for name in QUICK_BRANDS for brand in usable if brand["brandName"] == name]
        return chosen or usable[:3]
    return usable


def gone_ids(previous, provider, listed_ids, gone_details=()):
    """Offers this source made earlier for `provider` that the bank confirms are gone.

    Only a complete product list confirms removal: a product missing from it is gone. A 404 on a
    detail page counts only when the product is not in that list either. With no complete list
    (listed_ids is None) nothing is removed.
    """
    if listed_ids is None:
        return set()
    result = {offer_id for offer_id in gone_details if offer_id in previous and offer_id not in listed_ids}
    for offer_id, offer in previous.items():
        if offer.get("provider") == provider and offer_id not in listed_ids:
            result.add(offer_id)
    return result


def safe_removals(ctx, provider, removals):
    """Refuse to retire more than half of a brand's offers in one run: that smells of a bad response."""
    before = sum(1 for offer in ctx.previous.values() if offer.get("provider") == provider)
    if len(removals) > 1 and len(removals) * 2 > before:
        ctx.log(f"{provider}: would retire {len(removals)} of {before} offers; keeping them until a later run confirms")
        return set()
    return removals


def safe_brand(ctx, brand):
    try:
        return collect_brand(ctx, brand)
    except Exception as error:  # an odd bank response must not stop the other brands
        ctx.log(f"{brand.get('brandName')}: skipped ({type(error).__name__}: {error})")
        return brand_name(brand.get("brandName")), [], [], None


def collect(ctx):
    register = ctx.fetch.json(REGISTER, {"x-v": "2"})
    brands = pick_brands(register.get("data") or [], ctx.quick)
    ctx.log(f"{len(brands)} brands from the CDR register")
    for brand in brands:
        brand["website"] = brand_website(brand)
    names = [brand_name(brand["brandName"]) for brand in brands]
    shared = {name for name in names if names.count(name) > 1}
    workers = 1 if ctx.quick else WORKERS
    seen = set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for provider, offers, gone_details, listed_ids in pool.map(lambda brand: safe_brand(ctx, brand), brands):
            if provider in shared:
                listed_ids = None  # two register brands share a name: never infer removals
            removals = safe_removals(ctx, provider, gone_ids(ctx.previous, provider, listed_ids, gone_details))
            for offer_id_ in sorted(removals):
                ctx.gone(offer_id_)
            for offer in offers:
                if offer["id"] not in seen:
                    seen.add(offer["id"])
                    yield offer
