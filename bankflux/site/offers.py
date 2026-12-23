"""How each category is shown: its key figure, facts, sorts and filters."""

import re
from html import escape

from ..model import is_number, is_web_url, number
from .format import (
    ago, age_days, amount_or_text, data_amount, money, percent, text, yes_no,
)

# Facts shown in the table columns and on the face of each card, in this order.
# A missing value shows as "–" so table columns always line up.
COLUMNS = {
    "checking": ("Fee waived with", "Debit card", "Foreign card payments", "Cash withdrawals"),
    "savings": ("Rate after bonus", "Bonus period", "Bonus rate up to", "Minimum deposit"),
    "cards": ("Purchase APR", "Foreign transaction fee", "Rewards", "Card type"),
    "sim": ("Monthly price", "Data", "Contract", "Setup fee"),
    "esim": ("Price", "Data", "Valid for", "Coverage"),
}
# The key figure's usual unit, hidden in the table because the heading says it.
USUAL_UNIT = {"checking": "per month", "savings": "a year", "cards": "annual fee",
              "sim": "a month, 24-month average", "esim": "per GB"}
# Table heading for the key figure column.
FIGURE_HEADING = {"checking": "Monthly fee", "savings": "Rate", "cards": "Annual fee",
                  "sim": "Average a month", "esim": "Price per GB"}
STALE_DAYS = 365  # collection is started by hand, so a year without a check is "old"

SOURCE_BADGES = {
    "official": ("Official data", "Published by the bank or a regulator through an official channel."),
    "provider": ("Provider page", "Checked on the provider's own website."),
    "comparison": ("Comparison site", "Reported by a comparison site. Check the provider before applying."),
    "aggregator": ("eSIM index", "From the esimdata.app price index."),
    "curated": ("Hand-checked", "Entered and reviewed by hand."),
}


def _fee_free_text(value):
    if is_number(value):
        return value == 0
    value = str(value or "").lower()
    return bool(re.search(r"(^|\D)0(\.0+)?\s*%|\bnone\b|\bno (foreign|fx)|\bfree\b|\bkein|\bsans frais|\bgratis|\bsin comisi", value))


def _rate_or_text(value):
    """Fees given as a bare number are percentages ("2.7" -> "2.7%")."""
    if is_number(value):
        return "None" if value == 0 else percent(value)
    return text(value)


def _waiver(terms, currency):
    if not terms.get("fee_waiver"):
        return None
    parts = []
    if terms.get("monthly_deposit"):
        parts.append(f"{money(terms['monthly_deposit'], currency)} paid in monthly")
    if terms.get("min_balance"):
        parts.append(f"{money(terms['min_balance'], currency)} balance")
    return " or ".join(parts) or "Conditions apply, see note"


HEADLINE_FACT = {"checking": "Monthly fee", "savings": "Rate", "cards": "Annual fee", "esim": "Price per GB"}


def facts(offer, skip_headline=False):
    """Ordered (label, value) pairs, only for values the source gave."""
    t, c, cat = offer["terms"], offer["currency"], offer["category"]
    if cat == "checking":
        rows = [
            ("Monthly fee", money(t.get("fee"), c)),
            ("Fee waived with", _waiver(t, c)),
            ("Debit card", amount_or_text(t.get("debit_cost"), c)),
            ("Cash withdrawals", text(t.get("atm"))),
            ("Foreign card payments", _rate_or_text(t.get("foreign_payment"))),
            ("Overdraft rate", percent(t.get("overdraft_rate"))),
        ]
    elif cat == "savings":
        promo = t.get("promo_months") or 0
        rows = [
            ("Rate", percent(t.get("rate"))),
            ("Rate after bonus", percent(t.get("ongoing")) if promo and t.get("ongoing") is not None else None),
            ("Bonus period", f"{promo} months" if promo else None),
            ("Bonus rate up to", money(t.get("promo_cap"), c)),
            ("Access", {True: "Easy access", False: "Notice or fixed term"}.get(t.get("access"))),
            ("Withdrawals", text(t.get("withdrawals"))),
            ("Minimum deposit", money(t.get("min_deposit"), c)),
            ("Protection", text(t.get("protection"))),
        ]
    elif cat == "cards":
        rows = [
            ("Annual fee", money(t.get("annual_fee"), c)),
            ("Purchase APR", percent(t.get("apr"))),
            ("Foreign transaction fee", _rate_or_text(t.get("fx"))),
            ("Cash withdrawals", text(t.get("cash"))),
            ("Rewards", text(t.get("rewards"))),
            ("Card type", text(t.get("card_type"))),
            ("0% intro period", f"{t['intro_apr_months']} months" if t.get("intro_apr_months") else None),
        ]
    elif cat == "sim":
        promo = t.get("promo_months") or 0
        contract = t.get("contract_months")
        rows = [
            ("Monthly price", money(t.get("monthly"), c)
             + (f" for {promo} months" if promo and t.get("price_after_promo") is not None else "")
             if t.get("monthly") is not None else None),
            ("Then", money(t.get("price_after_promo"), c) if promo else None),
            ("Billing period", f"{t['period_days']} days" if t.get("period_days") not in (None, 30, 31) else None),
            ("Data", data_amount(t.get("data_gb"), t.get("unlimited"))),
            ("Contract", None if contract is None else ("No contract" if contract == 0 else f"{contract} months")),
            ("Setup fee", money(t.get("setup_fee"), c)),
            ("Minutes", "Unlimited" if t.get("minutes") is None and "minutes" in t else text(t.get("minutes"))),
            ("5G", yes_no(t.get("five_g"))),
            ("eSIM", yes_no(t.get("esim"))),
            ("Prepaid", yes_no(t.get("prepaid"))),
            ("Roaming", text(t.get("roaming"))),
        ]
    else:  # esim
        price = money(t.get("price"), c)
        if price and c != "EUR" and t.get("price_eur") is not None:
            price += f" (≈ {money(t['price_eur'], 'EUR')})"
        rows = [
            ("Price", price),
            ("Data", data_amount(t.get("data_gb"), t.get("unlimited"))),
            ("Valid for", f"{t['validity_days']} days" if t.get("validity_days") else None),
            ("Price per GB", money(t.get("price_per_gb_eur"), "EUR")),
            ("5G", yes_no(t.get("five_g"))),
            ("Hotspot", yes_no(t.get("hotspot"))),
            ("Phone number", yes_no(t.get("phone_number"))),
            ("Top-up", yes_no(t.get("topup"))),
            ("ID check", yes_no(t.get("kyc"))),
            ("Coverage", text(t.get("scope")).capitalize() if t.get("scope") else None),
            ("Networks", text(t.get("networks"))),
        ]
    skip = HEADLINE_FACT.get(cat) if skip_headline else None
    return [(label, value) for label, value in rows if value not in (None, "") and label != skip]


def key_figure(offer):
    """(value text, unit text, raw number or None) for the card's headline."""
    t, c, cat = offer["terms"], offer["currency"], offer["category"]
    if cat == "checking":
        return money(t.get("fee"), c) or "—", "per month", t.get("fee")
    if cat == "savings":
        return percent(t.get("rate")) or "—", "a year", t.get("rate")
    if cat == "cards":
        return money(t.get("annual_fee"), c) or "—", "annual fee", t.get("annual_fee")
    if cat == "sim":
        months = max(24, t.get("contract_months") or 0)
        return money(t.get("effective_monthly"), c) or "—", f"a month, {months}-month average", t.get("effective_monthly")
    per_gb = t.get("price_per_gb_eur")
    if per_gb is not None:
        return money(per_gb, "EUR"), "per GB", per_gb
    if t.get("unlimited") and t.get("price_eur") and t.get("validity_days"):
        daily = round(t["price_eur"] / t["validity_days"], 2)
        return money(daily, "EUR"), "per day, unlimited", None
    return money(t.get("price"), c) or "—", "plan price", None


# Sorts: (key, label, numeric getter, ascending). The first one is the default.
def _num(name):
    """Getter for a numeric term; text such as "29.9% variable" counts by its number."""
    def get(offer):
        value = offer["terms"].get(name)
        return value if is_number(value) else number(value) if isinstance(value, str) else None
    return get


def _data(offer):
    t = offer["terms"]
    return 100000 if t.get("unlimited") else t.get("data_gb")


SORTS = {
    "checking": [("fee", "Lowest monthly fee", _num("fee"), True)],
    "savings": [("rate", "Highest rate", _num("rate"), False),
                ("ongoing", "Highest rate after bonus", lambda o: _num("ongoing")(o) if "ongoing" in o["terms"] else _num("rate")(o), False)],
    "cards": [("annual_fee", "Lowest annual fee", _num("annual_fee"), True),
              ("apr", "Lowest APR", _num("apr"), True)],
    "sim": [("effective_monthly", "Lowest cost over 24 months", _num("effective_monthly"), True),
            ("monthly", "Lowest monthly price", _num("monthly"), True),
            ("data", "Most data", _data, False)],
    "esim": [("price_per_gb_eur", "Lowest price per GB", _num("price_per_gb_eur"), True),
             ("price_eur", "Lowest price", _num("price_eur"), True),
             ("data", "Most data", _data, False),
             ("validity_days", "Longest validity", _num("validity_days"), False)],
}


def tags(offer):
    """Filter tags a card carries."""
    t, cat = offer["terms"], offer["category"]
    found = {offer["source"]["kind"]}
    if cat == "checking":
        if t.get("fee") == 0:
            found.add("nofee")
        if t.get("fee") == 0 or t.get("fee_waiver"):
            found.add("free-possible")
    elif cat == "savings":
        if t.get("access"):
            found.add("easy")
        if not t.get("promo_months"):
            found.add("nobonus")
    elif cat == "cards":
        if t.get("annual_fee") == 0:
            found.add("nofee")
        if _fee_free_text(t.get("fx")):
            found.add("nofx")
        rewards = str(t.get("rewards") or "").lower()
        if rewards and rewards not in ("none", "no", "no rewards"):
            found.add("rewards")
        if re.search(r"cash ?back", rewards):
            found.add("cashback")
        network = f'{t.get("card_type") or ""} {offer["name"]} {offer["provider"]}'.lower()
        for key, pattern in (("visa", r"\bvisa\b"), ("mastercard", r"master ?card"), ("amex", r"\bamex\b|american express")):
            if re.search(pattern, network):
                found.add(key)
    elif cat == "sim":
        if t.get("contract_months") == 0:
            found.add("nocontract")
        if t.get("five_g"):
            found.add("5g")
        if t.get("esim"):
            found.add("esim")
        if t.get("unlimited"):
            found.add("unlimited")
        if t.get("prepaid"):
            found.add("prepaid")
    elif cat == "esim":
        if t.get("five_g"):
            found.add("5g")
        if t.get("unlimited"):
            found.add("unlimited")
        if t.get("hotspot"):
            found.add("hotspot")
        if t.get("scope") == "country":
            found.add("local")
    return found


# Product filters (tag, label). Only tags that at least one offer carries are shown.
FILTERS = {
    "checking": [("nofee", "No monthly fee"), ("free-possible", "Free or can be free")],
    "savings": [("easy", "Easy access"), ("nobonus", "No bonus period")],
    "cards": [("nofee", "No annual fee"), ("nofx", "No foreign fee"), ("rewards", "Rewards"),
              ("cashback", "Cashback"), ("visa", "Visa"), ("mastercard", "Mastercard"), ("amex", "Amex")],
    "sim": [("nocontract", "No contract"), ("prepaid", "Prepaid"), ("5g", "5G"), ("esim", "eSIM"),
            ("unlimited", "Unlimited data")],
    "esim": [("local", "Single country"), ("5g", "5G"), ("hotspot", "Hotspot"), ("unlimited", "Unlimited")],
}

# Range selects: (sort key, label, "max" or "min", options, format). Values compare with data-s-<key>.
RANGES = {
    "checking": [("fee", "Monthly fee", "max", [0, 2, 5, 10], "money")],
    "savings": [("rate", "Rate", "min", [1, 2, 3, 4, 5], "percent")],
    "cards": [("annual_fee", "Annual fee", "max", [0, 50, 100, 250], "money"),
              ("apr", "APR", "max", [15, 20, 25, 30], "percent")],
    "sim": [("effective_monthly", "Cost a month", "max", [5, 10, 15, 20, 30, 50], "money"),
            ("data", "Data", "min", [1, 5, 10, 20, 50, 100], "gb")],
    "esim": [("price_eur", "Price", "max", [5, 10, 20, 40], "eur"),
             ("data", "Data", "min", [1, 3, 5, 10, 20], "gb"),
             ("validity_days", "Days", "min", [7, 15, 30], "days")],
}

# Tie-breaker within equal headline values (lower first).
SOURCE_RANK = {"official": 0, "provider": 1, "aggregator": 2, "curated": 2, "comparison": 3}


def tie(offer):
    t, cat = offer["terms"], offer["category"]
    if cat == "cards":  # cheapest APR first; cards without an APR last
        apr = _num("apr")(offer)
        return 999 if apr is None else apr
    if cat == "sim":
        return -(_data(offer) or 0)
    if cat == "esim":
        return t["price_eur"] if is_number(t.get("price_eur")) else 9999
    return SOURCE_RANK.get(offer["source"]["kind"], 3)


def initials(name):
    words = [word for word in re.split(r"[\s&.\-]+", name) if word]
    letters = "".join(word[0] for word in words[:2]) if len(words) > 1 else name[:2]
    return letters.upper()


def card(offer, provider, now, root):
    """One offer card. `provider` is the curated entry (logo, home) or {}."""
    e = escape
    value, unit, _ = key_figure(offer)
    rows = facts(offer, skip_headline=True)
    days = age_days(offer.get("last_confirmed"), now)
    stale = days is None or days > STALE_DAYS
    badge, badge_help = SOURCE_BADGES[offer["source"]["kind"]]
    sort_data = " ".join(
        f'data-s-{key.replace("_", "-")}="{amount}"'
        for key, _, get, _ in SORTS[offer["category"]]
        if (amount := get(offer)) is not None
    )
    logo = provider.get("logo")
    mark = (f'<img class="logo" src="{root}logos/{e(logo)}" alt="" width="40" height="40" loading="lazy">'
            if logo else f'<span class="logo initials" aria-hidden="true">{e(initials(offer["provider"]))}</span>')
    def fact_list(items, css="facts"):
        cells = "".join(f"<div><dt>{e(label)}</dt><dd>{e(text_value)}</dd></div>" for label, text_value in items)
        return f'<dl class="{css}">{cells}</dl>' if items else ""

    # The column facts stay in view; the rest folds away.
    columns = COLUMNS[offer["category"]]
    given = dict(rows)
    main = [(label, given.get(label) or "–") for label in columns]
    rest = [(label, value) for label, value in rows if label not in columns]
    note = f'<p class="note">{e(offer["note"])}</p>' if offer.get("note") else ""
    refs = "".join(
        f'<li><a href="{e(ref["url"])}" rel="nofollow noopener" target="_blank">{e(ref.get("label") or "More")}</a></li>'
        for ref in offer.get("references") or [] if is_web_url(ref.get("url"))
    )
    refs = f'<ul class="refs">{refs}</ul>' if refs else ""
    quotes = "".join(f"<li>“{e(str(quote))}”</li>" for quote in list((offer.get("evidence") or {}).values())[:4])
    quotes = f'<p class="more-title">What the source says</p><ul class="quotes">{quotes}</ul>' if quotes else ""
    folded = fact_list(rest, "facts facts-more") + refs + quotes
    more = (f'<details class="more"><summary>More details</summary>{folded}</details>' if folded else "")
    search = e(f'{offer["provider"]} {offer["name"]}'.lower())
    sort_data += f' data-tie="{tie(offer)}" data-provider="{e(offer["provider"])}" data-kind="{offer["source"]["kind"]}"'
    source_url = offer["source"].get("url")
    source_link = (f' · <a href="{e(source_url)}" rel="nofollow noopener" target="_blank">source</a>'
                   if is_web_url(source_url) and source_url != offer["url"] else "")
    return f"""<article class="offer" id="{e(offer["id"])}" data-tags="{" ".join(sorted(tags(offer)))}" data-search="{search}" {sort_data} data-confirmed="{e(offer.get("last_confirmed") or "")}">
<header class="offer-head">{mark}<div class="offer-title"><p class="provider">{e(offer["provider"])}</p><h3>{e(offer["name"])}</h3></div></header>
<p class="figure"><strong>{e(value)}</strong> <span{' class="usual"' if unit == USUAL_UNIT[offer["category"]] else ""}>{e(unit)}</span></p>
{fact_list(main)}
<div class="extra">{note}{more}</div>
<footer class="offer-foot">
<p class="meta"><span class="badge badge-{offer["source"]["kind"]}" title="{e(badge_help)}">{e(badge)}</span>
<span class="fresh{" stale" if stale else ""}">{"Last confirmed" if stale else "Confirmed"} {e(ago(days))}</span>{source_link}</p>
<div class="actions"><label class="compare-toggle"><input type="checkbox" value="{e(offer["id"])}"> Compare<span class="sr-only"> {e(offer["provider"])} {e(offer["name"])}</span></label>
<a class="go" href="{e(offer["url"])}" rel="nofollow noopener" target="_blank">View offer<span class="sr-only"> from {e(offer["provider"])} (opens in a new tab)</span> ↗</a></div>
</footer>
</article>"""


def rank(offers, category):
    key, _, get, ascending = SORTS[category][0]

    def order(offer):
        value = get(offer)
        missing = value is None
        value = value if value is not None else 0
        return (missing, value if ascending else -value, tie(offer), offer["provider"].lower(), offer["name"].lower())

    return sorted(offers, key=order)
