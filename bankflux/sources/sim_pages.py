"""SIM-only plans read from the operator and comparison pages listed in curated/sim-pages.json.

The registry is {"pages": [...]}. Each page entry has:

    country     market code (bankflux.markets)
    url         the page to fetch; it is also the source url of its offers
    method      how the page publishes its plans:
                  jsonld    schema.org Product / Service / Offer / OfferCatalog blocks
                  nextdata  plan objects in embedded JSON (Next.js __NEXT_DATA__ or
                            `window.NAME = {...}`), located by "embedded"
                  html      result cards of a known layout, named by "cards"
    status      "active" (the default) pages are read; any other status ("blocked",
                "no-structured-data", "terms-disallow", ...) is kept so nobody probes
                the page again
    kind        "provider" (the operator's own page) or "comparison"
    min_plans   fewest plans a sound parse of the page returns
    notes       free text for maintainers, not read

and optionally:

    provider        provider name, when the page does not state one
    include         regex on plan name and category: keep only matching plans
    exclude         regex on plan name and category: drop matching plans
    skip_providers  providers that are read from their own page instead
    defaults        terms the page states for all its plans, e.g. {"prepaid": true}
    url_mode        "page" links every offer to the page rather than the plan's own url
    note            text added to the note of every offer (e.g. prices before sales tax)
    embedded        nextdata only: {"script", "path", "fields", "cents"}, see extract_embedded
    cards           html only, one of CARD_PARSERS:
                      whistleout  WhistleOut search results (whistleout.ca, whistleout.com.au)
                      glimp       glimp.co.nz plan cards (30-day equivalent prices)
                      tarifbox    1&1 / Drillisch brand tariff boxes (sim.de, winSIM, ...)
                      telefonica  o2online.de and blau.de price teasers
                      alditalk    ALDI TALK S/M/L prepaid tariffs
                      klarmobil   klarmobil.de tariff teasers

Every price comes from the fetched page; registry hints only filter plans, name a provider
or set facts the page states for all its plans. The extract functions turn a page into raw
plan dicts (keys listed in build_offer) and build_offer turns one into an offer. They are
pure, so they are tested offline on fixtures.

An offer is retired (ctx.gone) only when its provider confirms it: a plan that drops off its
operator's page is retired when its own plan page answers 404 or 410. Plans that drop off a
comparison page, or that have no page of their own, are kept.
"""

import html as htmllib
import json
import math
import re
from urllib.parse import urljoin

from ..http import Blocked, Gone
from ..markets import MARKETS
from ..model import number, slug

SOURCE = {
    "id": "sim-pages",
    "kind": "provider",
    "title": "Operator and comparison pages for SIM-only plans",
    "homepage": None,
    "licence": "Prices and plan facts as published on each linked page.",
    "categories": ["sim"],
    "countries": sorted(MARKETS),
}

REGISTRY = "sim-pages.json"
QUICK_PAGES = 3

# Monthly prices above these are not SIM-only plans (devices, bundles, typos).
PRICE_CAP = {"EUR": 150, "GBP": 120, "USD": 150, "CAD": 200, "AUD": 200, "NZD": 200,
             "CHF": 200, "SGD": 200, "HKD": 1500}
# Plans whose name or category says they are something else.
NOT_A_PLAN = re.compile(
    r"\b(iphone|galaxy|pixel|smartphones?|smartwatch|watch|tablet|router|fibra|fibre|fiber|"
    r"broadband|home internet|internet box|festnetz|dsl)\b", re.I)


# --------------------------------------------------------------------------
# Text facts


def _clean(text):
    text = htmllib.unescape(str(text or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text.replace("\u00a0", " ")).strip()


def _quantity(text):
    """number(), reading '1.000' as one thousand (German grouping, as in '1.000 MB')."""
    text = str(text).strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
        text = text.replace(".", "")
    return number(text)


def _months(count):
    """A minimum term in months. A one-month term can be cancelled monthly: 0."""
    count = int(count)
    return 0 if count == 1 else count


_COUNT_WORDS = {"a": 1, "one": 1, "month": 1, "two": 2, "three": 3, "four": 4, "six": 6, "twelve": 12}


def _count(word):
    """'6' -> 6, 'three' -> 3, None for anything else."""
    word = word.lower()
    return int(word) if word.isdigit() else _COUNT_WORDS.get(word)


_UNLIMITED_DATA = re.compile(
    r"unlimited\s+(?:[\w&+-]+\s+){0,3}data|data\s+unlimited|unlimited\s+(?:4g|5g)|"
    r"data\s+illimit|internet\s+illimit|illimit\w*\s+(?:data|internet)|"
    r"unbegrenzt\w*\s+(?:daten|surfen|datenvolumen)|(?:datenvolumen|surfen)\s+unbegrenzt|"
    r"unlimitiert\w*\s+(?:surfen|daten)|"
    r"datos\s+ilimitad|gb\s+ilimitad|ilimitad\w*\s+gb|endless\s+data|infinite\s+data", re.I)
_UNLIMITED_WORD = re.compile(r"^\s*(unlimited|illimit\w*|unbegrenzt|unlimitiert|ilimitad\w*|endless)(\s+(data|gb|go))?\s*$", re.I)
_VOLUME = re.compile(r"(\d+(?:[.,]\d+)?)\s*(TB|To|GB|Go|Gb|MB|Mo)\b")


def parse_data(*texts):
    """Return (data_gb, unlimited) from the first text that states a data allowance.

    A text that is only a value ("Illimitées", "25 GB", "No") is read as data.
    """
    for text in texts:
        text = _clean(text)
        if not text:
            continue
        if _UNLIMITED_WORD.match(text) or _UNLIMITED_DATA.search(text):
            return None, True
        if re.fullmatch(r"(no|none|no data|0)", text, re.I):
            return 0.0, False
        match = _VOLUME.search(text)
        if match:
            value = _quantity(match.group(1))
            unit = match.group(2).upper()
            if unit in ("TB", "TO"):
                value *= 1000
            elif unit in ("MB", "MO"):
                value = round(value / 1000, 3)
            return value, False
    return None, None


_UNLIMITED_CALLS = re.compile(
    r"unlimited\s+(?:[\w&,/-]+\s+){0,3}(?:calls?|minutes|mins|talk)|(?:calls?|minutes|talk)\s+(?:&\s+\w+\s+)?unlimited|"
    r"^unlimited\b|appels\s+(?:&\s+sms\s+)?(?:nationaux\s+)?illimit|illimit\w*\s+appels|^illimit|allnet|"
    r"unbegrenzte\s+anrufe|unlimitiert\w*\s+telefonieren|llamadas\s+ilimitadas|^ilimitad|"
    r"unlimited data, calls|unlimited data, talk", re.I)
_MINUTES = re.compile(
    r"(\d[\d,.]*)\s*(?:[A-Z]{2}\s+|national\s+|local\s+|domestic\s+|standard\s+)?(?:minutes|minuten|mins|min\.)", re.I)


def parse_minutes(*texts):
    """Return (minutes, known). Unlimited is (None, True); unknown is (None, False)."""
    for text in texts:
        text = _clean(text)
        if not text:
            continue
        if _UNLIMITED_CALLS.search(text):
            return None, True
        match = _MINUTES.search(text)
        if match and not re.search(r"international", text[match.start():match.end() + 15], re.I):
            return int(_quantity(match.group(1))), True
        if re.fullmatch(r"\d[\d,]*", text):
            return int(number(text)), True
    return None, False


_NO_CONTRACT = re.compile(
    r"sans engagement|no (?:ongoing )?contract|no lock-?in|rolling|monatlich k(?:ü|ue)ndbar|ohne (?:mindest)?laufzeit|"
    r"sin permanencia|\bpayg\b|pay as you go|prepaid|pr[ée]pay[ée]|prepago|prepay|top-?up|cancel anytime", re.I)
_CONTRACT = re.compile(
    r"(\d{1,2})[\s-]*(?:months?|mths?|monate?n?|mois|meses)[\s-]*(?:d['’]|de\s+)?(?:sim[\s-]*only[\s-]*)?"
    r"(?:contract|plan|vertrag|laufzeit|engagement|commitment|permanencia|minimum term)"
    r"|(?:contract|laufzeit|engagement|permanencia)\s*(?:of|von|de|:)?\s*(\d{1,2})\s*(?:months?|monate?n?|mois|meses)"
    r"|(\d)[\s-]*year contract", re.I)


def parse_contract(*texts):
    """Minimum term in months, 0 when the text says there is none, None when unknown."""
    for text in texts:
        text = _clean(text)
        if not text:
            continue
        match = _CONTRACT.search(text)
        if match:
            if match.group(3):
                return int(match.group(3)) * 12
            return _months(match.group(1) or match.group(2))
        if _NO_CONTRACT.search(text):
            return 0
    return None


def _term_months(label):
    """Contract length from a German term label: '24 Monate' -> 24, '1 Monat' / 'Monatlich kündbar' -> 0."""
    label = _clean(label)
    if re.search(r"monatlich k(?:ü|ue)ndbar|ohne (?:mindest|vertrags)?laufzeit", label, re.I):
        return 0
    match = re.search(r"(\d{1,2})\s*Monat", label)
    return _months(match.group(1)) if match else None


_PREPAID = re.compile(r"\bpayg\b|pay as you go|prepaid|pr[ée]pay[ée]|prepago|\bprepay\b|top-?up|aufladen", re.I)


def parse_prepaid(*texts):
    return True if any(_PREPAID.search(_clean(text)) for text in texts if text) else None


def parse_five_g(*texts):
    joined = " ".join(_clean(text) for text in texts if text)
    if re.search(r"\b5G\+?(?!\w)", joined):
        return True
    if re.search(r"\b4G\b|\bLTE\b", joined):
        return False
    return None


def parse_esim(*texts):
    joined = " ".join(_clean(text) for text in texts if text)
    return True if re.search(r"\be[\s-]?SIM\b", joined, re.I) else None


_PRICE = r"(\d+(?:[.,]\d+)?)"


def parse_promo(text):
    """Return (promo_price, promo_months, price_after) from phrases like
    '12,99 €/mois pendant 12 mois puis 19,99 €/mois', 'Promo $10.99 for first month, then $18.00/month',
    '$12/mth for first 6 mths, then $23/mth' or '$15/mth for first 3 mths'. Missing parts are None."""
    text = _clean(text)
    match = re.search(_PRICE + r"\s*(?:€|eur)?\s*/\s*mois\s+pendant\s+(\d+)\s+mois\s+puis\s+" + _PRICE, text, re.I)
    if not match:
        match = re.search(r"[$£€]\s?" + _PRICE + r"(?:\s*/\s*\w+)?\s+for\s+(?:the\s+)?first\s+(\d+|\w+)"
                          r"(?:\s+(?:months?|mths?|recharges?))?,?\s*then\s+[$£€]?\s?" + _PRICE, text, re.I)
    if match:
        return number(match.group(1)), _count(match.group(2)), number(match.group(3))
    match = re.search(r"for\s+(?:the\s+)?(?:first\s+)?(\d+|\w+)\s+(?:months?|mths?|recharges?),?\s*then\s+[$£€]\s?"
                      + _PRICE, text, re.I)
    if match and _count(match.group(1)):
        return None, _count(match.group(1)), number(match.group(2))
    match = re.search(r"[$£€]\s?" + _PRICE + r"\s*/\s*(?:mth|month|mo)\s+for\s+(?:the\s+)?first\s+(\d+)\s+(?:months?|mths?)",
                      text, re.I)
    if match:
        return number(match.group(1)), int(match.group(2)), None
    return None, None, None


def parse_roaming(*texts):
    for text in texts:
        text = _clean(text)
        match = re.search(
            r"(\d+(?:[.,]\d+)?)\s*(?:GB|Go)\s+(?:of\s+)?(?:roaming\s+)?(?:data\s+)?(?:roaming\s+)?"
            r"(?:in\s+|across\s+(?:\d+\s+)?|en\s+|valables\s+en\s+)?(?:the\s+)?(EU|EEA|UE|Europe|Europa)", text, re.I)
        if match:
            return f"{number(match.group(1)):g} GB in the EU"
    return None


def _euro(text):
    """'6,99 €' -> 6.99, '1.234,50 €' -> 1234.5, '0,– €' -> 0.0, None when there is no amount."""
    match = re.search(r"(\d[\d.]*)(?:,(\d{1,2}|–|-))?\s*(?:€|&euro;|EUR)", text or "")
    if not match:
        return None
    cents = match.group(2) if (match.group(2) or "").isdigit() else "0"
    return round(_quantity(match.group(1)) + int(cents.ljust(2, "0")) / 100, 2)


def _speed_note(text):
    """'Speed up to 50 Mbit/s.' from 'bis zu 50 MBit/s' or 'max. 50 Mbit/s', else None."""
    match = re.search(r"(?:bis zu|max\.)\s*(\d+)\s*Mbit/s", text, re.I)
    return f"Speed up to {match.group(1)} Mbit/s." if match else None


# --------------------------------------------------------------------------
# JSON-LD


def _types(node):
    kind = node.get("@type") if isinstance(node, dict) else None
    return set(kind if isinstance(kind, list) else [kind]) if kind else set()


def ld_blocks(page_html):
    """Every JSON-LD block that parses; lenient about control characters and trailing junk."""
    blocks = []
    for raw in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page_html, re.S | re.I):
        raw = raw.strip()
        if not raw:
            continue
        try:
            blocks.append(json.JSONDecoder(strict=False).raw_decode(raw)[0])
        except ValueError:
            continue
    return blocks


def _walk(node, visit, parent_types=frozenset()):
    if isinstance(node, dict):
        visit(node, parent_types)
        inner = parent_types | _types(node)
        for value in node.values():
            _walk(value, visit, inner)
    elif isinstance(node, list):
        for value in node:
            _walk(value, visit, parent_types)


def _resolve(node, index):
    """The full node behind a bare {"@id": ...} reference."""
    if isinstance(node, dict) and "@id" in node and len(node) == 1:
        return index.get(node["@id"], node)
    return node


def _name_of(node, index):
    if isinstance(node, list):
        node = node[0] if node else None
    node = _resolve(node, index)
    if isinstance(node, str):
        return node
    return node.get("name") if isinstance(node, dict) else None


def _iso_days(duration):
    """Days in an ISO 8601 duration ('P28D', 'P4W', 'P1M', 'P1Y'), None for anything else."""
    match = re.fullmatch(r"P(\d+)([DWMY])", str(duration).strip().upper())
    if not match:
        return None
    count = int(match.group(1))
    return count * {"D": 1, "W": 7, "M": 30, "Y": 365}[match.group(2)]


def _period(spec):
    """Billing period in days from a UnitPriceSpecification, None when not stated."""
    if not isinstance(spec, dict):
        return None
    unit = str(spec.get("unitCode") or (spec.get("referenceQuantity") or {}).get("unitCode") or "").upper()
    text = str(spec.get("unitText") or "").lower()
    duration = spec.get("billingDuration")
    if isinstance(duration, dict):
        duration = duration.get("value")
    count = number(duration) or number(text)
    if unit == "ANN" or "year" in text:
        return 365
    if (unit == "DAY" or "day" in text) and count:
        return int(count)
    if (unit == "WEE" or "week" in text) and count:
        return 7 * int(count)
    if unit == "MON" or "month" in text:
        return 30
    return _iso_days(duration)


def _read_offer(offer):
    """Price, currency, billing period, promo and text of one schema.org Offer, or None."""
    if not isinstance(offer, dict):
        return None
    if "AggregateOffer" in _types(offer) and not offer.get("price"):
        if str(offer.get("offerCount")) != "1" or offer.get("lowPrice") is None:
            return None
        price = number(offer.get("lowPrice"))
    else:
        price = number(offer.get("price"))
    specs = offer.get("priceSpecification")
    specs = specs if isinstance(specs, list) else [specs]
    regular = [spec for spec in specs if isinstance(spec, dict) and "Strikethrough" not in str(spec.get("priceType", ""))]
    period = promo = after = None
    for spec in regular:
        period = period or _period(spec)
        duration = spec.get("billingDuration")
        if spec.get("billingStart") not in (None, 0, "0") and number(spec.get("price")) is not None:
            after = number(spec.get("price"))
        elif isinstance(duration, dict) and number(duration.get("value")) and str(duration.get("unitCode", "")).upper() == "MON":
            promo = int(number(duration.get("value")))
    if price is None and regular:
        price = number(regular[0].get("price"))
    if promo is None or after is None:
        promo = after = None
    return {
        "price": price,
        "currency": offer.get("priceCurrency") or next((s.get("priceCurrency") for s in regular if s.get("priceCurrency")), None),
        "period_days": period,
        "promo_months": promo,
        "price_after_promo": after,
        "tax_included": next((s.get("valueAddedTaxIncluded") for s in regular if "valueAddedTaxIncluded" in s), None),
        "url": offer.get("url"),
        "description": offer.get("description"),
    }


_OFFER_TERMS = ("price", "currency", "period_days", "promo_months", "price_after_promo", "tax_included")


def _properties(node):
    props = {}
    for prop in node.get("additionalProperty") or []:
        if isinstance(prop, dict) and prop.get("name"):
            props[_clean(prop["name"])] = _clean(prop.get("value"))
    return props


def extract_jsonld(page_html):
    """Raw plans from schema.org Product/Service nodes with offers, and from named Offers
    in catalogs. Duplicates (same name, price, url and period) are dropped."""
    blocks = ld_blocks(page_html)
    index = {}

    def remember(node, _):
        if isinstance(node.get("@id"), str) and len(node) > 1:
            index.setdefault(node["@id"], node)

    for block in blocks:
        _walk(block, remember)

    plans, seen, used_offers = [], set(), set()

    def add(offer, **plan):
        plan.update({key: offer[key] for key in _OFFER_TERMS}, offer_url=offer["url"])
        key = (plan["name"], plan["price"], plan["url"], plan["period_days"])
        if plan["price"] is not None and key not in seen:
            seen.add(key)
            plans.append(plan)

    def visit_product(node, _):
        if not _types(node) & {"Product", "Service"} or not node.get("offers"):
            return
        offers = node["offers"] if isinstance(node["offers"], list) else [node["offers"]]
        props = _properties(node)
        for raw_offer in offers:
            used_offers.add(id(raw_offer))
            offer = _read_offer(raw_offer)
            if not offer:
                continue
            name = _clean(node.get("name"))
            if offer["description"] and len(offers) > 1 or name.lower() in ("sim", "sim only", "plan"):
                name = _clean(f"{name} {offer['description'] or ''}")
            add(offer,
                name=name,
                provider=_name_of(node.get("brand"), index) or _name_of(raw_offer.get("seller"), index)
                or _name_of(node.get("provider"), index),
                sku=node.get("sku") or raw_offer.get("sku"),
                url=node.get("url") or offer["url"],
                category=_clean(node.get("category")),
                texts=[node.get("name"), node.get("description"), offer["description"], node.get("category")]
                + [f"{key}: {value}" for key, value in props.items()],
                props=props)

    def visit_offer(node, parents):
        if "Offer" not in _types(node) or id(node) in used_offers or not node.get("name") or "Product" in parents:
            return
        offer = _read_offer(node)
        if not offer:
            return
        item = _resolve(node.get("itemOffered"), index) or {}
        add(offer,
            name=_clean(node.get("name")),
            provider=_name_of(item.get("brand"), index) or _name_of(item.get("provider"), index)
            or _name_of(node.get("seller"), index),
            sku=node.get("sku"),
            url=item.get("url") or offer["url"],
            category=_clean(item.get("category")),
            texts=[node.get("name"), node.get("description"), item.get("name"), item.get("description"),
                   item.get("serviceType"), item.get("category")])

    for block in blocks:
        _walk(block, visit_product)
    for block in blocks:
        _walk(block, visit_offer)
    return plans


# --------------------------------------------------------------------------
# Embedded JSON


def embedded_json(page_html, script="__NEXT_DATA__"):
    """The JSON object of <script id="__NEXT_DATA__"> or of `window.NAME = {...}`."""
    match = re.search(r'<script[^>]*id="%s"[^>]*>(.*?)</script>' % re.escape(script), page_html, re.S)
    if match:
        return json.loads(match.group(1))
    match = re.search(r"%s\s*=\s*" % re.escape(script), page_html)
    if match:
        return json.JSONDecoder().raw_decode(page_html, match.end())[0]
    return None


def select(node, path):
    """Values at a dotted path; 'a.b[*].c' iterates lists (and the values of a dict), 'a[2]' indexes."""
    current = [node]
    for part in [p for p in path.split(".") if p]:
        match = re.fullmatch(r"([^\[\]]*)((?:\[(?:\*|\d+)\])*)", part)
        key, indexes = match.group(1), re.findall(r"\[(\*|\d+)\]", match.group(2))
        step = []
        for value in current:
            if key:
                value = value.get(key) if isinstance(value, dict) else None
            values = [value]
            for index in indexes:
                expanded = []
                for item in values:
                    if isinstance(item, dict) and index == "*":
                        expanded.extend(item.values())
                    elif isinstance(item, list):
                        expanded.extend(item if index == "*" else item[int(index):int(index) + 1])
                values = expanded
            step.extend(v for v in values if v is not None)
        current = step
    return current


_PERIOD_UNITS = {"day": 1, "week": 7, "month": 30}


def extract_embedded(page_html, spec):
    """Raw plans from embedded JSON. `spec` = {"script", "path", "fields": {ours: path in theirs}}.

    Fields: name, price (regular price), promo_price, promo_text, period, period_unit (days,
    weeks, months or years; days when absent), data, data_unit, description, url, features
    (a path to several texts), promo_code, provider, contract (months), setup_fee.
    "cents": true when the page states money in cents."""
    data = embedded_json(page_html, spec.get("script", "__NEXT_DATA__"))
    if data is None:
        raise ValueError("embedded JSON not found")
    fields = spec["fields"]
    scale = 100 if spec.get("cents") else 1
    plans = []

    def get(item, field):
        values = select(item, fields[field]) if fields.get(field) else []
        if field == "features":
            return [_clean(value) for value in values if isinstance(value, str)]
        return values[0] if values else None

    def money(item, field):
        value = number(get(item, field))
        return round(value / scale, 2) if value is not None else None

    for item in select(data, spec["path"]):
        if not isinstance(item, dict):
            continue
        name = _clean(get(item, "name"))
        price = money(item, "price")
        if not name or price is None:
            continue
        data_value = get(item, "data")
        data_unit = str(get(item, "data_unit") or "")
        if data_unit.lower() in ("gb", "mb", "tb"):
            data_unit = data_unit.upper()
        period = number(get(item, "period"))
        unit = str(get(item, "period_unit") or "days").lower()
        if period and unit.startswith("year"):
            period = 365 * period
        elif period:
            period *= next((days for prefix, days in _PERIOD_UNITS.items() if unit.startswith(prefix)), 1)
        plan = {
            "name": name,
            "provider": _clean(get(item, "provider")) or None,
            "url": get(item, "url"),
            "texts": [name, _clean(get(item, "description"))] + get(item, "features"),
            "data_text": f"{data_value} {data_unit}".strip() if data_value is not None else None,
            "price": price,
            "period_days": int(period) if period else None,
        }
        setup_fee = money(item, "setup_fee")
        if setup_fee is not None:
            plan["setup_fee"] = setup_fee
        contract = number(get(item, "contract"))
        if contract is not None:
            plan["contract_months"] = _months(contract)
        promo_price = money(item, "promo_price")
        months = re.search(r"(\d+)\s*(?:months?|mths?)", _clean(get(item, "promo_text")), re.I)
        if promo_price is not None and promo_price < price and months:
            plan.update(price=promo_price, promo_months=int(months.group(1)), price_after_promo=price)
            code = _clean(get(item, "promo_code"))
            plan["notes"] = [f"Promo price for {months.group(1)} months"
                             + (f" with code {code}" if code else "") + f", then {price:g}."]
        plans.append(plan)
    return plans


# --------------------------------------------------------------------------
# HTML result cards


def _attrs(tag):
    return {key: htmllib.unescape(value) for key, value in re.findall(r'([\w-]+)="([^"]*)"', tag)}


def _cards(page_html, start, limit=None):
    """The page cut before every match of `start`: one piece per card, running to the next
    card (or at most `limit` characters)."""
    starts = [match.start() for match in re.finditer(start, page_html)] + [len(page_html)]
    return [page_html[begin:end if limit is None else min(end, begin + limit)]
            for begin, end in zip(starts, starts[1:])]


def _strip(fragment):
    """HTML without scripts, styles, inline SVG, templates and comments."""
    return re.sub(r"<(script|style|svg|template)\b.*?</\1>|<!--.*?-->", " ", fragment, flags=re.S)


def _unique(plans, key):
    """Plans with the first of each key; card pages repeat plans under several tabs."""
    seen, kept = set(), []
    for plan in plans:
        value = key(plan)
        if value not in seen:
            seen.add(value)
            kept.append(plan)
    return kept


def _by_name_price_term(plan):
    return plan["name"], plan["price"], plan.get("contract_months")


def _term_hint(name, contract):
    """Id hint for card pages that show one box per term: the same tariff with another term
    is another offer."""
    return f"{name} {contract}m" if contract is not None else None


def extract_whistleout(page_html, page_url):
    """Result rows of a WhistleOut search page (whistleout.ca, whistleout.com.au)."""
    plans = []
    for block in _cards(page_html, r'<div class="results-item\b'):
        attrs = _attrs(block[:block.find(">") + 1])
        text = _clean(re.sub(r"<script.*?</script>", " ", block, flags=re.S))
        price_text = attrs.get("data-total-price", "")
        match = re.match(r"\$\s?([\d,.]+)\s*(/mth|Per (\d+) (Day|Week|Month|Year) (?:Renewal|Top-up)|.*)", price_text)
        if not match or not match.group(2) or not (match.group(2) == "/mth" or match.group(3)):
            continue  # starter packs and one-off prices are not monthly plans
        period = 30
        if match.group(3):
            period = int(match.group(3)) * {"Day": 1, "Week": 7, "Month": 30, "Year": 365}[match.group(4)]
        if period < 28 or period > 366:
            continue
        price = number(match.group(1))
        big = re.search(r"\$ \d+ \.\d\d", text)
        tail = text[big.start():] if big else ""
        promo_price, promo_months, after = parse_promo(tail)
        name = _clean(attrs.get("data-product-name"))
        region = re.search(r"Only available (?:for subscribers )?in (.+?)(?: region\b|\)| Only)", text, re.I)
        if region:
            name = f"{name} ({region.group(1).strip()})"
        prepaid = True if re.search(r"\bPrepaid \(", text) or "Top-up" in price_text or "Renewal" in price_text else None
        contract = None
        term = re.search(r"\b(\d+) (Month|Year) Contract\b|\bContract \((\d+) mths\)", text)
        if prepaid or re.search(r"\bNo Contract\b", text):
            contract = 0
        elif term:
            contract = int(term.group(3)) if term.group(3) else int(term.group(1)) * (12 if term.group(2) == "Year" else 1)
            contract = _months(contract)
        upfront = re.search(r"\+ \$([\d.,]+) Upfront", text)
        calls = re.search(r"\bCalls (Unlimited|\d[\d,]*) ", text)
        link = re.search(r'href="(/(?:CellPhones|MobilePhones)/Carriers/[^"#]+)', block)
        id_hint = link.group(1).rstrip("/").rsplit("/", 1)[-1] if link else None
        notes = []
        after_note = re.search(r"/mth \(after ([^)]+)\)", tail)
        if after_note:
            notes.append(f"Price after {after_note.group(1).strip()}.")
        plan = {
            "name": name,
            "provider": _clean(attrs.get("data-supplier")),
            "url": urljoin(page_url, link.group(1)) if link else page_url,
            "texts": [name, text],
            "data_text": attrs.get("data-data"),
            "price": price,
            "period_days": period,
            "contract_months": contract,
            "prepaid": prepaid,
            "setup_fee": number(upfront.group(1)) if upfront else None,
            "minutes": (None if calls.group(1) == "Unlimited" else int(number(calls.group(1)))) if calls else None,
            "minutes_known": bool(calls),
            "id_hint": id_hint,
            "notes": notes,
            "_row": (attrs.get("data-supplier"), id_hint or name, price_text, attrs.get("data-data")),
        }
        if promo_months:
            if promo_price is not None and after is None:
                plan.update(price=promo_price, promo_months=promo_months, price_after_promo=price)
            elif after is not None:
                plan.update(price=promo_price if promo_price is not None else price,
                            promo_months=promo_months, price_after_promo=after)
            code = re.search(r"promo code (\w+)", text, re.I)
            if code:
                notes.append(f"Promo price needs code {code.group(1)}.")
        plans.append(plan)
    return _unique(plans, lambda plan: plan.pop("_row"))


def extract_glimp(page_html, page_url):
    """Plan cards on glimp.co.nz landing pages. Glimp shows a 30-day equivalent price, so the
    data of plans that last longer than a month is scaled to 30 days as well."""
    plans = []
    for card in page_html.split('<div class="broadband-landing-plan-card">')[1:]:
        provider = re.search(r"<h3>(.*?)</h3>\s*<p>(.*?)</p>", card, re.S)
        price = re.search(r'broadband-landing-plan-price">\s*<strong>(.*?)</strong>\s*<span>(.*?)</span>', card, re.S)
        if not provider or not price:
            continue
        meta = dict((_clean(k), _clean(v)) for k, v in
                    re.findall(r"<span>([^<]*)</span>\s*<strong>([^<]*)</strong>", card))
        offer = re.search(r'plan-offer">(.*?)</p>', card, re.S)
        disclaimer = re.search(r'plan-disclaimer">(.*?)</p>', card, re.S)
        days = number(meta.get("Period"))
        name = _clean(provider.group(2))
        data_text = meta.get("Data")
        notes = []
        if days and days != 30:
            notes.append(f"Glimp's 30-day equivalent price of a {int(days)}-day plan.")
        gb, _ = parse_data(data_text)
        if days and days > 31 and gb:
            data_text = f"{round(gb * 30 / days, 2):g} GB"
            notes.append(f"Data scaled to 30 days from {gb:g} GB per {int(days)} days.")
        plans.append({
            "name": name,
            "provider": _clean(provider.group(1)),
            "url": page_url,
            "texts": [name, _clean(offer.group(1)) if offer else "", _clean(disclaimer.group(1)) if disclaimer else ""],
            "data_text": data_text,
            "calls_text": meta.get("Calls"),
            "price": number(price.group(1)),
            "period_days": 30,
            "notes": notes,
        })
    return plans


def extract_tarifbox(page_html, page_url):
    """Tariff boxes of the 1&1 / Drillisch brand sites (sim.de, PremiumSIM, simplytel,
    handyvertrag.de, winSIM, smartmobil.de). Each box is one tariff with one contract
    term; the page renders a box for every term (24 months and 1 month)."""
    plans = []
    for box in _cards(page_html, r'<div class="e-tarifbox-wrapper\b', limit=60000):
        block = _strip(box)
        name = re.search(r'aria-label="Jetzt bestellen: ([^"]+)"', block)
        headline = re.search(r'e-tarifbox-header-headline[^"]*">(.*?)</div>', block, re.S)
        price = re.search(r'c-price-before_decimal">\s*(\d+)\s*<.*?c-price-after_decimal">\s*(\d+)', block, re.S)
        term = re.search(r'<input class="e-tarifbox-laufzeit_selection-radio_button[^>]*checked[^>]*>\s*<label[^>]*>(.*?)</label>',
                         block, re.S)
        if not price or not (name or headline):
            continue
        name = _clean(name.group(1) if name else headline.group(1))
        contract = _term_months(term.group(1)) if term else None
        monthly = float(f"{price.group(1)}.{price.group(2)}")
        text = _clean(block)
        volume = re.search(r'e-tarifbox-details-internetVolume">(.*?)</', block, re.S)
        unlimited = "internetVolumeUnlimited" in block
        notes = []
        regular = re.search(r'c-price-canceled-prefix">\s*statt\s*</span>\s*(\d+)\s*<span class="c-price-canceled-comma">,</span>'
                            r'\s*<span class="c-price-canceled-sup">\s*(\d+)', block)
        if regular and float(f"{regular.group(1)}.{regular.group(2)}") > monthly:
            notes.append(f"Reduced from {regular.group(1)}.{regular.group(2)} a month.")
        if unlimited and volume:
            notes.append(f"{_clean(volume.group(1))} high-speed data, then unlimited free 1 GB top-ups on request.")
        notes.append(_speed_note(text))
        setup = re.search(r'bereitstellungspreis-price">(.*?)</', block, re.S)
        link = re.search(r'e-tarifbox-header-headline[^"]*">\s*<a href="([^"]+)"', block)
        plans.append({
            "name": name,
            "url": urljoin(page_url, link.group(1)) if link else page_url,
            "texts": [name, text] + (["eSIM"] if "e-tarifbox-esim-badge" in block else []),
            "data_text": "unlimited data" if unlimited else _clean((volume or headline).group(1)) if volume or headline else None,
            "price": monthly,
            "contract_months": contract,
            "setup_fee": _euro(_clean(setup.group(1))) if setup else None,
            "minutes": None,
            "minutes_known": bool(re.search(r"FLAT Telefonie|Allnet", text, re.I)),
            "id_hint": _term_hint(name, contract),
            "notes": notes,
        })
    return _unique(plans, _by_name_price_term)


def extract_telefonica(page_html, page_url):
    """Price teasers of the Telefónica Germany sites (o2online.de, blau.de):
    <article class="teaser … teaser-with-price"> with a <tef-price> element."""
    page_html = re.sub(r"<sub>\s*2\s*</sub>", "2", page_html)
    plans = []
    for part in _cards(page_html, r'<article class="teaser\b'):
        if "teaser-with-price" not in part[:part.find(">")]:
            continue
        links_end = part.find("</ul>", part.find('class="links"'))
        block = _strip(part[:links_end if links_end > 0 else 40000])
        prices = [p for p in re.findall(r"<tef-price\b(.*?)</tef-price>", block, re.S)
                  if not re.search(r'slashed="true"', p[:p.find(">")])]
        if not prices:
            continue
        price_html = prices[-1]
        price = _euro(_clean((re.search(r'slot="price">(.*?)</span>', price_html, re.S) or [None, ""])[1]))
        after_html = (re.search(r'slot="after">(.*)', price_html, re.S) or [None, ""])[1]
        after = _clean(after_html)
        headline = _clean((re.search(r'<div class="headline"\s*>(.*?)</div>', block, re.S) or [None, ""])[1])
        headline = re.sub(r"\bStatt\s+\d+\s*GB\s*", "", headline, flags=re.I)  # the volume before a data boost
        name = re.search(r'aria-label="Tarif (.+?) zum Warenkorb"', block)
        if name:
            name = _clean(name.group(1))
        else:
            match = re.match(r"(.*?)\s*(?:\d+\s*GB|Unbegrenzt\b)", headline)
            name = match.group(1).strip() if match else None
        if price is None or not name:
            continue
        modal = _clean(" ".join(re.findall(r'<div slot="body">(.*?)</tef-modal>', price_html, re.S)))
        text = _clean(block)
        term = re.search(r'checked="checked"\s*/?>\s*<label[^>]*>\s*<span class="radio-title">([^<]+)', block)
        contract = _term_months(term.group(1)) if term else None
        if contract is None:
            stated = re.search(r"/\s*(\d+)\s*Monate|(\d+)\s*Monate Mindest(?:vertrags)?laufzeit", f"{after} {modal}")
            if stated:
                contract = _months(stated.group(1) or stated.group(2))
            elif re.search(r"\bFlex\b", name) or re.search(r"ohne Laufzeit|monatlich k(?:ü|ue)ndbar", f"{modal} {text}", re.I):
                contract = 0
        promo_months = later = None
        promo = re.search(r"f(?:ü|ue)r die ersten (\d+) Monate.*?danach\s*(\d+,\d\d)\s*€", after)
        if promo:
            promo_months, later = int(promo.group(1)), number(promo.group(2))
        setup = None
        if re.search(r"Kein Anschlusspreis|Anschlusspreis entf(?:ä|ae)llt|entf(?:ä|ae)llt bei Kauf", f"{text} {modal}"):
            setup = 0.0
        else:
            fee = re.search(r"Anschlusspreis\s*(?:<[^>]+>\s*)*(\d+,\d\d)\s*€", after_html)
            if fee and "price-slash" not in after_html[:fee.end()][-200:]:
                setup = number(fee.group(1))
        link = re.search(r'href="([^"]+/tarif/[^"]+)"', block)
        plans.append({
            "name": name,
            "url": link.group(1) if link else page_url,
            "texts": [name, headline, text],
            "data_text": "unlimited data" if re.search(r"\bUnbegrenzt\b", headline) else headline,
            "price": price,
            "promo_months": promo_months,
            "price_after_promo": later,
            "contract_months": contract,
            "setup_fee": setup,
            "id_hint": _term_hint(name, contract),
            "notes": [_speed_note(headline)],
        })
    return _unique(plans, _by_name_price_term)


def extract_alditalk(page_html, page_url):
    """The S/M/L prepaid tariffs on alditalk.de: a volume line (id="PlusTarifSGB") and a
    microdata price box (id="PlusTarifS") per tariff, billed every 4 weeks."""
    plans = []
    for size in dict.fromkeys(re.findall(r'id="PlusTarif([A-Z]{1,3})GB"', page_html)):
        volume = re.search(r'id="PlusTarif%sGB"[^>]*>(.*?)</div>' % size, page_html, re.S)
        box = re.search(r'id="PlusTarif%s"(.*?)</div>' % size, page_html, re.S)
        price = re.search(r'itemprop="price" content="([\d.]+)"', box.group(1)) if box else None
        if not volume or not price:
            continue
        box_text = _clean(box.group(1))
        period = re.search(r"/\s*(\d+)\s*Wochen", box_text)
        starter = re.search(r"Starter-Set einmalig\s*(\d+,\d\d)\s*€", box_text)
        detail = re.search(r'id="PlusTarif%sDetail"(.*?)</ul>' % size, page_html, re.S)
        volume_text = _clean(volume.group(1))
        texts = [f"Tarif {size}", volume_text, _clean(detail.group(1)) if detail else "", box_text]
        before = _clean(page_html[max(0, volume.start() - 3000):volume.start()])
        on_demand = re.search(r"unbegrenzt oft 1 GB kostenlos nachbuchen|Unendlich oft", " ".join(texts + [before]), re.I)
        notes = []
        if on_demand:
            first = re.search(r"\d+\s*GB", volume_text)
            notes.append(f"{first.group(0) if first else 'The included'} high-speed data, then unlimited free 1 GB top-ups on request.")
        notes.append(_speed_note(volume_text))
        plans.append({
            "name": f"Tarif {size}",
            "url": urljoin(page_url, f"/tarif-{size.lower()}"),
            "texts": texts,
            "data_text": "unlimited data" if on_demand else volume_text,
            "price": number(price.group(1)),
            "period_days": 7 * int(period.group(1)) if period else 30,
            "prepaid": True,
            "contract_months": 0,
            "setup_fee": number(starter.group(1)) if starter else None,
            "notes": notes,
        })
    return plans


def extract_klarmobil(page_html, page_url):
    """Tariff teasers on klarmobil.de (<ui-teaser-tariff-large>), one per tariff and term tab."""
    plans = []
    for part in _cards(page_html, r"<ui-teaser-tariff-large\b"):
        block = _strip(part.split("</ui-teaser-tariff-large>")[0])
        atom = re.search(r"<ui-price-atom\b.*?</ui-price-atom>", block, re.S)
        price = _euro(re.sub(r"\s+", "", _clean(atom.group(0)))) if atom else None
        title = re.search(r"<p[^>]*>\s*([^<]*?)\s*</p>\s*<div[^>]*>\s*<p[^>]*>\s*<span[^>]*>\s*([\d.,]+|Unlimited|∞)\s*</span>"
                          r"\s*<span[^>]*>\s*([A-Za-z]+)\s*</span>", block, re.S)
        if price is None or not title:
            continue
        volume = f"{title.group(2)} {title.group(3)}"
        name = _clean(f"{title.group(1)} {volume}")
        text = _clean(block)
        term = re.search(r"\d+ Monate? Laufzeit|monatlich k(?:ü|ue)ndbar", text, re.I)
        contract = _term_months(term.group(0)) if term else None
        discount = re.search(r"<ui-price-discount\b.*?</ui-price-discount>", block, re.S)
        regular = _euro(_clean(discount.group(0))) if discount else None
        setup = re.search(r"Anschlusspreis\s*(\d[\d.]*(?:,\d\d)?\s*€)", text)
        notes = []
        if regular and regular > price:
            notes.append(f"Shown reduced from {regular:.2f} a month; the legal notes on the page say for how long.")
        notes.append(_speed_note(text))
        product = re.search(r"products=\((P-\d+)", block)
        plans.append({
            "name": name,
            "sku": product.group(1) if product else None,
            "url": page_url,
            "texts": [name, text],
            "data_text": volume,
            "price": price,
            "contract_months": contract,
            "setup_fee": _euro(setup.group(1)) if setup else None,
            "minutes": None,
            "minutes_known": bool(re.search(r"Flat Telefonie|Allnet", text, re.I)),
            "id_hint": _term_hint(name, contract),
            "notes": notes,
        })
    return _unique(plans, _by_name_price_term)


CARD_PARSERS = {"whistleout": extract_whistleout, "glimp": extract_glimp, "tarifbox": extract_tarifbox,
                "telefonica": extract_telefonica, "alditalk": extract_alditalk, "klarmobil": extract_klarmobil}


# --------------------------------------------------------------------------
# Offers


def extract(page, page_html):
    method = page["method"]
    if method == "jsonld":
        return extract_jsonld(page_html)
    if method == "nextdata":
        return extract_embedded(page_html, page["embedded"])
    if method == "html":
        return CARD_PARSERS[page["cards"]](page_html, page["url"])
    raise ValueError(f"unknown method {method}")


def _absolute(url, page_url):
    if not url:
        return page_url
    url = urljoin(page_url, str(url))
    return url if url.startswith(("https://", "http://")) else page_url


def build_offer(page, plan):
    """One offer dict from a raw plan, or None when it is not a usable SIM plan.

    A raw plan has "name" and "price" (per billing period) and may have: provider, sku,
    url, category, texts (free texts the facts are read from), props (schema.org
    additionalProperty), data_text, calls_text, currency, period_days (30 when absent),
    promo_months, price_after_promo, contract_months, prepaid, setup_fee, minutes with
    minutes_known (both or neither), tax_included, id_hint (stands in for the name in the
    id) and notes. Facts a plan does not give are read from its texts."""
    country = page["country"]
    currency = MARKETS[country]["currency"]
    name = _clean(plan.get("name"))
    label = f"{name} {plan.get('category') or ''}"
    if not name or plan.get("price") is None:
        return None
    if plan.get("currency") and plan["currency"] != currency:
        return None
    if page.get("include") and not re.search(page["include"], label, re.I):
        return None
    if page.get("exclude") and re.search(page["exclude"], label, re.I):
        return None
    if NOT_A_PLAN.search(label):
        return None
    period = plan.get("period_days") or 30
    if period < 28 or period > 366:
        return None  # day and week passes are not comparable plans
    price = plan["price"]
    if price <= 0 or price > PRICE_CAP.get(currency, 200) * max(1, period / 30):
        return None
    provider = _clean(plan.get("provider") or page.get("provider"))
    if not provider or slug(provider) in {slug(p) for p in page.get("skip_providers") or ()}:
        return None

    texts = [t for t in plan.get("texts") or [] if t]
    props = plan.get("props") or {}

    def prop_values(pattern, match=re.search):
        return [value for key, value in props.items() if match(pattern, key, re.I)]

    data_gb, unlimited = parse_data(
        plan.get("data_text"),
        *prop_values(r"(data|datos(?: m[oó]vil)?|daten(?:volumen)?|internet|données|gigas)", re.fullmatch), *texts)
    if "minutes_known" in plan:
        minutes, minutes_known = plan.get("minutes"), plan["minutes_known"]
    else:
        minutes, minutes_known = parse_minutes(
            plan.get("calls_text"), *prop_values(r"(appels|calls|llamadas|telefonie|minutes|minutos)", re.fullmatch), *texts)
    contract = plan.get("contract_months")
    if contract is None:
        contract = parse_contract(*prop_values(r"engagement|contract|laufzeit|permanencia"), *texts)
    prepaid = plan.get("prepaid")
    if prepaid is None:
        prepaid = parse_prepaid(*texts)
    promo_months, after = plan.get("promo_months"), plan.get("price_after_promo")
    notes = [note for note in plan.get("notes") or [] if note]
    if promo_months is None:
        promo_price, months, then = parse_promo(" ".join(_clean(t) for t in texts))
        if months and then is not None and (promo_price is None or abs(promo_price - price) < 0.01):
            promo_months, after = months, then
    if promo_months and after is not None and not any("romo" in note for note in notes):
        notes.append(f"Promo price for {promo_months} month{'s' if promo_months != 1 else ''}, then {after:g}.")
    roaming = parse_roaming(*[f"{value} EU" for key, value in props.items() if re.search(r"\b(UE|EU|Europe)\b", key)], *texts)

    terms = {
        "monthly": round(price, 2),
        "period_days": period,
        "promo_months": promo_months or 0,
        "price_after_promo": after,
        "setup_fee": plan.get("setup_fee"),
        "contract_months": contract,
        "data_gb": data_gb,
        "unlimited": unlimited,
        "five_g": parse_five_g(*prop_values(r"technolog|réseau|network"), *texts),
        "esim": parse_esim(*texts),
        "minutes": minutes if minutes_known else None,
        "prepaid": prepaid,
        "roaming": roaming,
    }
    for key, value in (page.get("defaults") or {}).items():
        if terms.get(key) is None:
            terms[key] = value
    if terms["prepaid"] and terms["contract_months"] is None:
        terms["contract_months"] = 0
    named = re.search(r"[$£€]\s?(\d+(?:\.\d\d)?)\b", name)
    if named and not promo_months and not notes and number(named.group(1)) > price + 0.01:
        notes.append(f"The plan name says {named.group(0)}; the lower price shown may be an introductory offer.")
    if plan.get("tax_included") is False or page.get("note"):
        notes.append(page.get("note") or "Price excludes sales tax.")

    url = page["url"] if page.get("url_mode") == "page" else _absolute(plan.get("url"), page["url"])
    offer = {
        "country": country,
        "category": "sim",
        "provider": provider,
        "name": name,
        "url": url,
        "currency": currency,
        "terms": terms,
        "source": {"id": SOURCE["id"], "kind": page.get("kind", "provider"), "url": page["url"]},
    }
    if notes:
        offer["note"] = " ".join(dict.fromkeys(notes))
    offer["_key"] = plan.get("sku")
    offer["_id_hint"] = plan.get("id_hint")
    return offer


def offer_id(country, provider, name):
    provider_slug = slug(provider)
    name_slug = slug(str(name).replace("+", " plus "))
    if name_slug.startswith(provider_slug + "-"):
        name_slug = name_slug[len(provider_slug) + 1:]
    return f"sim-{country.lower()}-{provider_slug}-{name_slug}"[:150].strip("-")


def parse_page(page, page_html):
    """Offers of one fetched page, with unique ids that do not depend on the order of the page.

    Plans that share a name get their contract term and then their sku as a suffix; only plans
    that still look alike are numbered in page order."""
    offers = [offer for offer in (build_offer(page, plan) for plan in extract(page, page_html)) if offer]
    groups = {}
    for offer in offers:
        base = offer_id(page["country"], offer["provider"], offer.pop("_id_hint") or offer["name"])
        groups.setdefault(base, []).append(offer)
    used = set()
    for base, group in groups.items():
        contracts = {offer["terms"]["contract_months"] for offer in group}
        for offer in group:
            key, candidate = offer.pop("_key"), base
            if len(group) > 1:
                contract = offer["terms"]["contract_months"]
                if len(contracts) > 1 and contract is not None:
                    candidate = f"{candidate}-{contract}m"
                if key:
                    candidate = f"{candidate}-{slug(key)}"[:150]
            counter = 2
            while candidate in used or candidate in groups and candidate != base:
                candidate = f"{base[:145]}-{counter}"
                counter += 1
            used.add(candidate)
            offer["id"] = candidate
    return offers


def healthy(page, count, previous_count):
    """Enough plans to trust that a plan missing from the page is really missing."""
    return count >= max(page.get("min_plans", 1), math.ceil(previous_count * 0.6))


def _plan_page(page, offer):
    """The offer's own page on its operator's site, where the operator can confirm that the
    plan is gone; None for comparison pages and for offers that link to the listing page."""
    url = offer.get("url")
    if page.get("kind") != "provider" or not url or url.rstrip("/") == page["url"].rstrip("/"):
        return None
    return url


def _retire_confirmed(ctx, page, missing):
    """ctx.gone for the missing plans whose own plan page answers 404 or 410."""
    for offer_id_, offer in missing.items():
        url = _plan_page(page, offer)
        if not url:
            continue
        try:
            ctx.fetch.text(url)
        except Gone as error:
            ctx.log(f"gone: {offer_id_} ({error})")
            ctx.gone(offer_id_)
        except Blocked as error:
            ctx.log(f"blocked while checking missing plans of {page['url']}: {error}")
            return
        except Exception as error:  # unconfirmed: keep the offer
            ctx.log(f"could not check {offer_id_}: {type(error).__name__}: {error}")


def collect(ctx):
    registry = ctx.curated(REGISTRY)
    pages = [page for page in registry["pages"] if page.get("status", "active") == "active"]
    if ctx.quick:
        pages = pages[:QUICK_PAGES]
    blocked, seen = 0, set()
    for page in pages:
        label = f"{page['country']} {page['url']}"
        try:
            page_html = ctx.fetch.text(page["url"])
        except Blocked as error:
            blocked += 1
            ctx.log(f"blocked {label}: {error}")
            continue
        except Gone as error:
            ctx.log(f"page moved or removed, update the registry: {label} ({error})")
            continue
        except Exception as error:  # one failing page must not stop the others
            ctx.log(f"failed {label}: {type(error).__name__}: {error}")
            continue
        try:
            offers = parse_page(page, page_html)
        except Exception as error:  # a layout change on one page must not stop the others
            ctx.log(f"parse error {label}: {type(error).__name__}: {error}")
            continue
        previous = {offer_id_: offer for offer_id_, offer in (ctx.previous or {}).items()
                    if (offer.get("source") or {}).get("url") == page["url"]}
        ctx.log(f"{label}: {len(offers)} plans")
        for offer in offers:
            if offer["id"] not in seen:
                seen.add(offer["id"])
                yield offer
        ids = {offer["id"] for offer in offers}
        missing = {offer_id_: offer for offer_id_, offer in previous.items() if offer_id_ not in ids | seen}
        if missing and healthy(page, len(offers), len(previous)):
            _retire_confirmed(ctx, page, missing)
        elif missing:
            ctx.log(f"only {len(offers)} plans at {label} (had {len(previous)}): not checking missing plans")
    if pages and blocked == len(pages):
        raise Blocked("every SIM page refused access")
