"""Travel eSIM plans from the esimdata.app free API (https://esimdata.app/agents/).

esimdata reads ~70 providers' public catalogues daily. Its REST API is free,
keyless and read-only, "within fair limits"; its terms ask that data shown
elsewhere says it came from esimdata.app, and forbid reselling bulk copies.

Requests (all GET, JSON):
- /api/v1/providers                     once per run: brand names (slug -> name).
- /api/v1/plans?country=XX&...&limit=50 five per destination (see QUERIES). The
  API caps `limit` at 50 and has no paging, and a country can have 6,000+ plans,
  so instead of one huge list we ask five "needs" questions. With the default
  one_per_provider each answer is every provider's cheapest plan for that need
  (gb and days are minimums), sorted by price:
      a week with >= 1 GB, a week with >= 5 GB, 15 days with >= 10 GB,
      30 days with >= 20 GB, a week of unlimited data.
- /api/v1/plans/<plan id>               at most DETAIL_BUDGET per run, used to
  (1) confirm that a previously published plan which no longer shows up in the
  answers really is gone (the API answers 400 "No plan ..." / 404), and
  (2) fetch the provider's own product URL for newly selected plans. The list
  answers only carry `buy_url`, esimdata's /go/ redirect (sometimes an
  affiliate link); a direct URL learnt once is reused from the last snapshot.

Selection, per destination (pure functions, see `select`):
1. Pool every plan from the five answers (deduplicated by plan id).
2. Drop dominated plans: a plan is dropped when the same provider has another
   plan that costs no more (in USD) with at least as much data (unlimited beats
   any amount) and at least as many days.
3. Put each plan in a bucket of data class (<= 3 GB, 5 GB (3-7), 10 GB (7-15),
   20 GB+ (> 15), unlimited) x validity class (up to 10 days, 11-20, 21+ days).
   Within a bucket plans are ordered by USD price. Take the cheapest of every
   bucket, then the second cheapest of every bucket, and so on, until MAX_PLANS
   (60) plans are chosen or the pool is empty. That keeps the cheapest choice
   for every common trip even when one bucket is crowded.
4. Sort the chosen plans by USD price.

Offers are priced in the currency the provider sells in ("4.11 EUR") when the
run has an exchange rate for it, otherwise in the API's USD figure; model.normalise
computes price_eur and price_per_gb_eur.
"""

import hashlib
import re
from urllib.parse import quote, urlencode

from ..http import Blocked, FetchError, Gone
from ..markets import ESIM_DESTINATIONS, ISO_CODE
from ..model import slug

API = "https://esimdata.app/api/v1"
SITE = "https://esimdata.app/"

SOURCE = {
    "id": "esimdata",
    "kind": "aggregator",
    "title": "esimdata.app travel eSIM comparison",
    "homepage": SITE,
    "licence": "When you show esimdata's data, say it came from esimdata.app.",
    "categories": ["esim"],
    "countries": list(ESIM_DESTINATIONS),
}

QUERIES = (
    {"days": 7, "gb": 1},
    {"days": 7, "gb": 5},
    {"days": 15, "gb": 10},
    {"days": 30, "gb": 20},
    {"days": 7, "unlimited": "true"},
)
LIMIT = 50              # the API's maximum
MAX_PLANS = 60          # per destination
DETAIL_BUDGET = 100     # plan detail requests per full run
QUICK_DETAIL_BUDGET = 5
LIST_TIMEOUT = 60       # seconds; large catalogues (e.g. Japan) answer slowly
QUICK_DESTINATIONS = ("JP", "UK", "TH")
DATA_CLASSES = ("small", "5gb", "10gb", "20gb", "unlimited")
DAY_CLASSES = ("week", "fortnight", "month")
MAX_ID = 150


def iso(code):
    """Our destination code -> the ISO code the API wants (UK -> GB)."""
    return ISO_CODE.get(code, code)


def plans_url(code, query):
    params = {"country": iso(code), **query, "sort": "price", "limit": LIMIT}
    return f"{API}/plans?{urlencode(params)}"


def detail_url(plan_id):
    return f"{API}/plans/{quote(plan_id, safe='')}"


def data_gb(plan):
    """Data in GB (MB / 1024, rounded), None when unlimited or unknown."""
    if plan.get("unlimited"):
        return None
    mb = plan.get("data_mb")
    if not isinstance(mb, (int, float)) or isinstance(mb, bool) or mb <= 0:
        return None
    gb = mb / 1024
    return round(gb, 2) if gb < 10 else round(gb, 1)


def usd(plan):
    value = plan.get("price_usd")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def native_price(plan):
    """('4.11', 'EUR') from "4.11 EUR" -> (4.11, 'EUR'); None when unparseable."""
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s+([A-Z]{3})\s*", str(plan.get("price") or ""))
    return (float(match.group(1)), match.group(2)) if match else None


def price_and_currency(plan, fx=None):
    native = native_price(plan)
    if native and (native[1] in ("EUR", "USD") or native[1] in (fx or {})):
        return native
    price = usd(plan)
    return (price, "USD") if price is not None else (None, None)


def networks_text(networks, limit=4):
    names = []
    for network in networks or ():
        name = (network or {}).get("operator") if isinstance(network, dict) else network
        if name and name not in names:
            names.append(str(name).strip())
    if not names:
        return None
    text = ", ".join(names[:limit])
    return text + (f" +{len(names) - limit} more" if len(names) > limit else "")


def bool_or_none(value):
    return value if isinstance(value, bool) else None


def plan_key(plan_id, provider):
    """The plan id without its "provider:" prefix."""
    plan_id = str(plan_id)
    prefix = f"{provider}:"
    return plan_id[len(prefix):] if provider and plan_id.startswith(prefix) else plan_id


def offer_id(country, provider, plan_id):
    head = f"esimdata-{slug(country)}-{slug(provider)}-"
    tail = slug(plan_key(plan_id, provider)) or hashlib.sha1(str(plan_id).encode()).hexdigest()[:10]
    full = head + tail
    if len(full) <= MAX_ID:
        return full
    digest = hashlib.sha1(str(plan_id).encode()).hexdigest()[:8]
    return (full[:MAX_ID - 9].rstrip("-") + "-" + digest)


def plan_name(plan):
    name = (plan.get("name") or "").strip()
    if name:
        return name
    data = "Unlimited" if plan.get("unlimited") else (plan.get("data") or "?")
    return f"{data} / {plan.get('validity_days')} days"


def is_direct(url):
    return bool(url) and url.startswith(("https://", "http://")) and not url.startswith(SITE)


def to_offer(plan, country, brands=None, fx=None, page=None, detail=None, previous=None):
    """Map one API plan (plus optional plan detail / previous offer) to an esim offer."""
    provider_slug = plan.get("provider") or ""
    detail = detail or {}
    previous = previous or {}
    brand = (brands or {}).get(provider_slug) or detail.get("provider_name") or provider_slug.replace("-", " ").title()
    price, currency = price_and_currency(plan, fx)
    unlimited = bool(plan.get("unlimited"))
    url = detail.get("url") if is_direct(detail.get("url")) else None
    if not url and is_direct(previous.get("url")):
        url = previous["url"]
    url = url or plan.get("buy_url")
    topup = bool_or_none(detail.get("topup"))
    if topup is None:
        topup = bool_or_none((previous.get("terms") or {}).get("topup"))
    scope = plan.get("scope") if plan.get("scope") in ("country", "region", "global") else None
    note = None
    if unlimited and plan.get("throttle"):
        note = f"Unlimited data at {plan['throttle']}."
    elif "a day" in str(plan.get("data") or "") and data_gb(plan):
        note = f"{plan['data']}; data shown is the total over {plan.get('validity_days')} days."
    return {
        "id": offer_id(country, provider_slug, plan["id"]),
        "country": country,
        "category": "esim",
        "provider": brand,
        "name": plan_name(plan),
        "url": url,
        "currency": currency,
        "terms": {
            "price": price,
            "data_gb": data_gb(plan),
            "unlimited": unlimited,
            "validity_days": plan.get("validity_days"),
            "five_g": bool_or_none(plan.get("five_g")),
            "hotspot": bool_or_none(plan.get("hotspot")),
            "phone_number": bool_or_none(plan.get("phone_number")),
            "topup": topup,
            "kyc": bool_or_none(plan.get("kyc")),
            "scope": scope,
            "networks": networks_text(plan.get("networks")),
        },
        "note": note,
        "source": {
            "id": SOURCE["id"],
            "kind": SOURCE["kind"],
            "url": page or SITE,
            "licence": SOURCE["licence"],
            "plan_id": plan["id"],
        },
    }


# --- selection ---------------------------------------------------------------

def _data(plan):
    """Comparable data amount: unlimited is infinite, unknown is 0."""
    if plan.get("unlimited"):
        return float("inf")
    mb = plan.get("data_mb")
    return mb if isinstance(mb, (int, float)) and not isinstance(mb, bool) else 0


def _days(plan):
    days = plan.get("validity_days")
    return days if isinstance(days, (int, float)) and not isinstance(days, bool) else 0


def _price(plan):
    price = usd(plan)
    return price if price is not None else float("inf")


def _order(plan):
    return (_price(plan), -_data(plan), -_days(plan), str(plan.get("id")))


def usable(plan):
    return bool(plan.get("id")) and usd(plan) is not None and _days(plan) > 0 and (
        plan.get("unlimited") or _data(plan) > 0)


def undominated(plans):
    """Drop plans beaten by a same-provider plan that is no dearer with >= data and >= days."""
    by_provider = {}
    for plan in sorted(plans, key=_order):
        by_provider.setdefault(plan.get("provider"), []).append(plan)
    kept = []
    for group in by_provider.values():
        chosen = []
        for plan in group:  # cheapest first, so any dominating plan is already chosen
            if not any(_price(other) <= _price(plan) and _data(other) >= _data(plan)
                       and _days(other) >= _days(plan) for other in chosen):
                chosen.append(plan)
        kept.extend(chosen)
    return kept


def bucket(plan):
    if plan.get("unlimited"):
        data = "unlimited"
    else:
        gb = _data(plan) / 1024
        data = "small" if gb <= 3 else "5gb" if gb <= 7 else "10gb" if gb <= 15 else "20gb"
    days = _days(plan)
    period = "week" if days <= 10 else "fortnight" if days <= 20 else "month"
    return data, period


def select(plans, limit=MAX_PLANS):
    """Pick a spread of at most `limit` plans (see the module docstring), sorted by price."""
    unique = {}
    for plan in plans:
        if usable(plan):
            unique.setdefault(plan["id"], plan)
    buckets = {}
    for plan in sorted(undominated(unique.values()), key=_order):
        buckets.setdefault(bucket(plan), []).append(plan)
    keys = [(data, period) for data in DATA_CLASSES for period in DAY_CLASSES]
    chosen, rank = [], 0
    while len(chosen) < limit and any(len(buckets.get(key, ())) > rank for key in keys):
        for key in keys:
            group = buckets.get(key, ())
            if rank < len(group) and len(chosen) < limit:
                chosen.append(group[rank])
        rank += 1
    return sorted(chosen, key=_order)


# --- collection --------------------------------------------------------------

def plan_missing(error):
    """True when a plan-detail request says the plan does not exist: 404/410, or the
    API's 400 "No plan ..." answer (any other 400 is a request problem, not a removal)."""
    return isinstance(error, Gone) or (error.status == 400 and b"no plan" in (error.body or b"").lower())


def load_brands(ctx):
    try:
        data = ctx.fetch.json(f"{API}/providers")
    except Blocked:
        raise
    except FetchError as error:
        ctx.log(f"providers list failed, using slugs ({error})")
        return {}
    return {item["slug"]: item.get("name") or item["slug"]
            for item in data.get("providers", []) if isinstance(item, dict) and item.get("slug")}


def collect(ctx):
    destinations = list(QUICK_DESTINATIONS if ctx.quick else ESIM_DESTINATIONS)
    budget = [QUICK_DETAIL_BUDGET if ctx.quick else DETAIL_BUDGET]
    brands = load_brands(ctx)
    previous_by_plan = {}
    for offer in ctx.previous.values():
        plan_id = (offer.get("source") or {}).get("plan_id")
        if plan_id:
            previous_by_plan.setdefault(offer["country"], {})[plan_id] = offer

    def detail(plan_id):
        """The plan's detail dict; "missing" when the API says it does not exist; None otherwise."""
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        try:
            return ctx.fetch.json(detail_url(plan_id)).get("plan") or {}
        except Blocked:
            raise
        except FetchError as error:
            if plan_missing(error):
                return "missing"
            ctx.log(f"plan detail failed for {plan_id} ({error})")
            return None

    failures = 0
    # Large catalogues (e.g. Japan) can answer slowly: allow a long timeout and
    # give destinations that failed one more try after all the others.
    queue = [(code, 1) for code in destinations]
    while queue:
        code, attempt = queue.pop(0)
        raw, page, ok = [], None, True
        for query in QUERIES:
            try:
                answer = ctx.fetch.json(plans_url(code, query), timeout=LIST_TIMEOUT)
            except Blocked:
                raise
            except FetchError as error:
                ctx.log(f"{code} {query} (attempt {attempt}): {error}")
                ok = False
                break
            page = page or answer.get("page")
            raw.extend(plan for plan in answer.get("plans") or () if isinstance(plan, dict))
        if not ok:
            if attempt == 1:
                queue.append((code, 2))
            else:
                failures += 1
            continue
        previous = previous_by_plan.get(code, {})
        seen = {plan.get("id") for plan in raw}
        chosen = select(raw)
        ctx.log(f"{code}: {len(raw)} plans in answers, {len(chosen)} selected")
        # Previous plans that dropped out of the answers: ask the API whether they still exist.
        for plan_id, old in sorted(previous.items()):
            if plan_id in seen:
                continue
            result = detail(plan_id)
            if result == "missing":
                ctx.log(f"gone: {old['id']} ({plan_id})")
                ctx.gone(old["id"])
        for plan in chosen:
            old = previous.get(plan["id"], {})
            extra = None
            if not is_direct(old.get("url")):
                extra = detail(plan["id"])
                extra = extra if isinstance(extra, dict) else None
            yield to_offer(plan, code, brands, ctx.fx, page, extra, old)
    if failures == len(destinations):
        raise FetchError("every destination failed")
