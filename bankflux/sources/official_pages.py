"""Hand-checked offers confirmed against the provider's own product page.

curated/official-pages.json holds one entry per offer: the terms a person
checked, and short phrases ("confirm") that must still appear on the page.
Each run loads the page:
- page loads and every phrase is still there  -> offer re-published, confirmed today;
- page loads but a phrase is missing          -> offer kept as it was, logged for review;
- page answers 404/410                        -> the offer is removed (the product is gone);
- blocked or failing                          -> offer kept as it was.
"""

import html
import re

from ..http import Blocked, FetchError, Gone
from ..markets import MARKETS

SOURCE = {
    "id": "official-pages",
    "kind": "provider",
    "title": "Provider product pages, checked by hand",
    "homepage": None,
    "licence": "Facts checked on each provider's own website.",
    "categories": ["checking", "savings", "cards"],
    "countries": list(MARKETS),
}


def page_text(markup):
    markup = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", markup)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", markup))
    return normal(text)


def normal(text):
    text = text.replace("\u00a0", " ").replace("\u202f", " ").replace("’", "'")
    return re.sub(r"\s+", " ", text).strip().lower()


def missing_phrases(text, phrases):
    return [phrase for phrase in phrases if normal(phrase) not in text]


def to_offer(entry):
    return {
        "id": entry["id"],
        "country": entry["country"],
        "category": entry["category"],
        "provider": entry["provider"],
        "name": entry["name"],
        "url": entry["url"],
        "currency": MARKETS[entry["country"]]["currency"],
        "terms": dict(entry.get("terms") or {}),
        "note": entry.get("note"),
        "references": entry.get("references"),
        "evidence": {"page": "; ".join(entry["confirm"])} if entry.get("confirm") else None,
        "source": {"id": SOURCE["id"], "kind": "provider", "url": entry["url"]},
    }


def collect(ctx):
    entries = ctx.curated("official-pages.json")
    if ctx.quick:
        entries = entries[:6]
    blocked = 0
    for entry in entries:
        try:
            text = page_text(ctx.fetch.text(entry["url"]))
        except Gone as error:
            ctx.log(f"gone: {entry['id']} ({error})")
            ctx.gone(entry["id"])
            continue
        except Blocked as error:
            blocked += 1
            ctx.log(f"blocked: {entry['id']} ({error})")
            continue
        except FetchError as error:
            ctx.log(f"failed: {entry['id']} ({error})")
            continue
        missing = missing_phrases(text, entry.get("confirm") or [])
        if missing:
            ctx.log(f"changed: {entry['id']} no longer shows {missing[0]!r}")
            continue
        yield to_offer(entry)
    if entries and blocked == len(entries):
        raise Blocked("every official page was blocked")
