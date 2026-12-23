"""Markets and product categories shown on the site."""

MARKETS = {
    "AU": {"name": "Australia", "currency": "AUD"},
    "CA": {"name": "Canada", "currency": "CAD"},
    "CH": {"name": "Switzerland", "currency": "CHF"},
    "DE": {"name": "Germany", "currency": "EUR"},
    "ES": {"name": "Spain", "currency": "EUR"},
    "FR": {"name": "France", "currency": "EUR"},
    "HK": {"name": "Hong Kong", "currency": "HKD"},
    "IE": {"name": "Ireland", "currency": "EUR"},
    "NZ": {"name": "New Zealand", "currency": "NZD"},
    "SG": {"name": "Singapore", "currency": "SGD"},
    "UK": {"name": "United Kingdom", "currency": "GBP"},
    "US": {"name": "United States", "currency": "USD"},
}

# ISO 3166 uses GB; the site keeps the familiar UK code.
ISO_CODE = {code: ("GB" if code == "UK" else code) for code in MARKETS}

CATEGORIES = {
    "checking": {"slug": "accounts", "title": "Current accounts", "short": "Accounts",
                 "blurb": "Everyday accounts ranked by what they cost each month."},
    "savings": {"slug": "savings", "title": "Savings accounts", "short": "Savings",
                "blurb": "Easy-access savings ranked by the rate you keep."},
    "cards": {"slug": "cards", "title": "Credit cards", "short": "Cards",
              "blurb": "Credit cards ranked by annual fee, with APR and foreign fees."},
    "sim": {"slug": "mobile", "title": "Mobile plans", "short": "Mobile",
            "blurb": "SIM-only plans ranked by effective monthly cost over 24 months."},
}

# Travel eSIM destinations: the home markets plus popular trips from them.
ESIM_DESTINATIONS = {
    **{code: market["name"] for code, market in MARKETS.items()},
    "AE": "United Arab Emirates", "ID": "Indonesia", "IT": "Italy", "JP": "Japan",
    "KR": "South Korea", "MX": "Mexico", "NL": "Netherlands", "PT": "Portugal",
    "TH": "Thailand", "TR": "Turkey", "VN": "Vietnam", "GR": "Greece",
}


def flag(code):
    """Country badge. Emoji flags do not render on Windows, so use the code."""
    return f'<span class="cc">{code.upper()}</span>'
