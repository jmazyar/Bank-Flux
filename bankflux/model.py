"""The offer schema shared by every source, plus validation and normalisation.

An offer is a plain dict. Adapters fill in the fields below; the store adds
`first_seen`, `last_changed` and `last_confirmed`.

    id         stable, lowercase, unique across all sources ("au-cdr-cba-123")
    country    market code from markets.MARKETS, or an eSIM destination code
    category   checking | savings | cards | sim | esim
    provider   bank, card issuer, mobile operator or eSIM brand
    name       product or plan name
    url        page where the shopper can check the offer
    currency   ISO 4217 currency of every money value in `terms`
    terms      category fields, see TERMS; unknown values are None
    note       optional one-sentence caveat in plain English
    source     {"id", "kind", "url", "licence"?}; kind is one of SOURCE_KINDS
    evidence   optional {term: "verbatim text from the page"}
    references optional [{"label", "url"}] extra pages behind individual terms

Logos and provider homepages come from curated/providers.json at build time.
"""

import math
import re
import unicodedata

CATEGORIES = ("checking", "savings", "cards", "sim", "esim")
SOURCE_KINDS = ("official", "provider", "comparison", "aggregator", "curated")

# Every field a category may carry in `terms`. Money is in the offer currency,
# rates and APRs are percentages, data in GB (None = unknown, see `unlimited`).
TERMS = {
    "checking": {
        "fee": "monthly account fee",
        "fee_waiver": "the fee can be waived (bool)",
        "monthly_deposit": "monthly incoming payment needed to waive the fee",
        "min_balance": "balance needed to waive the fee",
        "atm": "ATM withdrawal terms (text)",
        "debit_cost": "debit card cost (text or number per year)",
        "foreign_payment": "foreign currency card payment fee (text, e.g. '0%')",
        "overdraft_rate": "arranged overdraft rate %",
    },
    "savings": {
        "rate": "headline rate % (AER/APY/TAE)",
        "ongoing": "rate after any bonus period %",
        "promo_months": "length of the bonus period in months, 0 if none",
        "promo_cap": "balance cap for the bonus rate",
        "access": "easy access, no notice or fixed term (bool)",
        "withdrawals": "withdrawal limits (text)",
        "min_deposit": "minimum to open",
        "protection": "deposit protection (text)",
    },
    "cards": {
        "annual_fee": "annual fee",
        "apr": "representative or purchase APR %",
        "fx": "foreign transaction fee (text or %)",
        "cash": "cash advance terms (text)",
        "rewards": "rewards summary (text)",
        "card_type": "network or card type (text)",
        "intro_apr_months": "0% purchase or transfer months",
    },
    "sim": {
        "monthly": "price per month at sign-up",
        "period_days": "billing period, 30 for monthly, 28 or 365 for some prepaid",
        "promo_months": "months at the sign-up price, 0 if none",
        "price_after_promo": "monthly price after the promo",
        "setup_fee": "one-off activation or SIM fee",
        "contract_months": "minimum term, 0 for no commitment",
        "data_gb": "data per period in GB, None if unlimited",
        "unlimited": "unlimited data (bool)",
        "five_g": "5G included (bool)",
        "esim": "eSIM available (bool)",
        "minutes": "minutes per period, None if unlimited",
        "roaming": "roaming allowance (text)",
        "prepaid": "prepaid rather than contract (bool)",
        "effective_monthly": "computed: 24-month cost / 24",
    },
    "esim": {
        "price": "plan price",
        "price_eur": "computed: price in EUR",
        "data_gb": "data in GB, None if unlimited",
        "unlimited": "unlimited data (bool)",
        "validity_days": "days the plan lasts",
        "price_per_gb_eur": "computed: EUR per GB, None if unlimited",
        "five_g": "5G (bool)",
        "hotspot": "tethering allowed (bool)",
        "phone_number": "comes with a phone number (bool)",
        "topup": "can be topped up (bool)",
        "kyc": "identity check needed (bool)",
        "scope": "country | region | global",
        "networks": "partner networks (text)",
    },
}

# The single number each category is ranked by, and whether lower is better.
KEY_FIGURE = {
    "checking": ("fee", True),
    "savings": ("rate", False),
    "cards": ("annual_fee", True),
    "sim": ("effective_monthly", True),
    "esim": ("price_per_gb_eur", True),
}

STORE_FIELDS = ("first_seen", "last_changed", "last_confirmed")
OFFER_FIELDS = (
    "id", "country", "category", "provider", "name", "url", "currency", "terms",
    "note", "source", "evidence", "references",
)


class Invalid(ValueError):
    pass


def slug(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def number(value):
    """Parse '£4.90', '4,90 €', '1.234,5' or 3 into a float; None when absent."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("\u00a0", " ").replace("\u202f", " ")
    try:
        parsed = float(text)  # plain and scientific notation ("1.1E-2")
        return parsed if math.isfinite(parsed) else None
    except ValueError:
        pass
    match = re.search(r"-?\d[\d\s.,']*", text)
    if not match:
        return None
    digits = re.sub(r"[\s']", "", match.group()).rstrip(".,")
    if "," in digits and "." in digits:
        if digits.rfind(",") > digits.rfind("."):
            digits = digits.replace(".", "").replace(",", ".")
        else:
            digits = digits.replace(",", "")
    elif "," in digits:
        head, _, tail = digits.rpartition(",")
        digits = f"{head.replace(',', '')}.{tail}" if len(tail) != 3 else digits.replace(",", "")
    try:
        return float(digits)
    except ValueError:
        return None


def is_number(value):
    """A real int or float (booleans are not numbers here)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_web_url(value):
    return isinstance(value, str) and value.startswith(("https://", "http://")) and " " not in value.strip()


def effective_monthly(terms):
    """Average monthly cost over max(24, contract) months, like the German 'Effektivpreis'."""
    monthly = terms.get("monthly")
    if monthly is None:
        return None
    months = max(24, terms.get("contract_months") or 0)
    period = terms.get("period_days") or 30
    per_month = 1.0 if period in (30, 31) else 30.4375 / period  # 28-day and yearly billing
    promo = min(terms.get("promo_months") or 0, months)
    after = terms.get("price_after_promo")
    after = monthly if after is None else after
    total = (monthly * promo + after * (months - promo)) * per_month + (terms.get("setup_fee") or 0)
    return round(total / months, 2)


def normalise(offer, fx=None):
    """Fill computed fields. `fx` maps currency -> units per EUR (ECB style)."""
    terms = offer.setdefault("terms", {})
    if offer["category"] == "sim":
        terms["effective_monthly"] = effective_monthly(terms)
    if offer["category"] == "esim":
        price = terms.get("price")
        rate = 1.0 if offer.get("currency") == "EUR" else (fx or {}).get(offer.get("currency"))
        terms["price_eur"] = round(price / rate, 2) if price is not None and rate else None
        gb = terms.get("data_gb")
        terms["price_per_gb_eur"] = (
            round(terms["price_eur"] / gb, 2)
            if terms["price_eur"] is not None and gb and not terms.get("unlimited") else None
        )
    return offer


def validate(offer):
    """Raise Invalid with a reason, or return the offer with unknown keys dropped."""
    for field in ("id", "country", "category", "provider", "name", "url", "currency", "source"):
        if not offer.get(field):
            raise Invalid(f"missing {field}")
    if offer["category"] not in CATEGORIES:
        raise Invalid(f"unknown category {offer['category']}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,160}", offer["id"]):
        raise Invalid(f"bad id {offer['id']!r}")
    if not is_web_url(offer["url"]):
        raise Invalid("url must be absolute")
    if not re.fullmatch(r"[A-Z]{3}", offer["currency"]):
        raise Invalid(f"bad currency {offer['currency']!r}")
    source = offer["source"]
    if source.get("kind") not in SOURCE_KINDS or not source.get("id"):
        raise Invalid(f"bad source {source!r}")
    if source.get("url") and not is_web_url(source["url"]):
        source = {key: value for key, value in source.items() if key != "url"}
    allowed = TERMS[offer["category"]]
    terms = {key: value for key, value in (offer.get("terms") or {}).items() if key in allowed}
    for key, value in terms.items():
        if is_number(value):
            if value < 0 or value > 1_000_000:
                raise Invalid(f"{key}={value} out of range")
    rate = terms.get("rate")
    if is_number(rate) and rate > 25:
        raise Invalid(f"savings rate {rate} looks wrong")
    if is_number(terms.get("apr")) and terms["apr"] > 80:
        # A UK "representative APR" includes the annual fee (Amex Platinum: 685.3%).
        # It is not a purchase rate, so keep the card without it.
        del terms["apr"]
    clean = {key: offer[key] for key in OFFER_FIELDS + STORE_FIELDS if offer.get(key) not in (None, "", {}, [])}
    clean["source"] = source
    clean["terms"] = terms
    references = [ref for ref in offer.get("references") or []
                  if isinstance(ref, dict) and is_web_url(ref.get("url"))]
    if references:
        clean["references"] = references
    else:
        clean.pop("references", None)
    return clean
