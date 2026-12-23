"""Turn offer values into short, readable text."""

from datetime import datetime, timezone

SYMBOLS = {
    "EUR": ("€", ""), "GBP": ("£", ""), "USD": ("$", ""), "AUD": ("A$", ""),
    "CAD": ("C$", ""), "NZD": ("NZ$", ""), "SGD": ("S$", ""), "HKD": ("HK$", ""),
    "CHF": ("CHF\u00a0", ""), "JPY": ("¥", ""),
}


def money(value, currency):
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value
    prefix, suffix = SYMBOLS.get(currency, (currency + "\u00a0", ""))
    if value == 0:
        amount = "0"
    elif value >= 100 and float(value).is_integer():
        amount = f"{value:,.0f}"
    else:
        amount = f"{value:,.2f}"
    return f"{prefix}{amount}{suffix}"


def percent(value):
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def data_amount(gb, unlimited=False):
    if unlimited:
        return "Unlimited"
    if gb is None:
        return None
    if gb < 1:
        return f"{round(gb * 1000)} MB"
    return f"{gb:g} GB"


def yes_no(value):
    if value is None:
        return None
    return "Yes" if value else "No"


def text(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return yes_no(value)
    return str(value)


def amount_or_text(value, currency, suffix=""):
    """Numbers are money; strings are shown as given."""
    if isinstance(value, bool) or value is None:
        return text(value)
    if isinstance(value, (int, float)):
        return money(value, currency) + suffix
    return str(value)


def parse_time(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def age_days(value, now):
    stamp = parse_time(value)
    return None if stamp is None else max(0, (now - stamp).days)


def ago(days):
    if days is None:
        return "date unknown"
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 45:
        return f"{days} days ago"
    if days < 365:
        return f"{round(days / 30)} months ago"
    return "over a year ago"


def day(value):
    stamp = parse_time(value)
    return f"{stamp.day} {stamp:%b %Y}" if stamp else ""
