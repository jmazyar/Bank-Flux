"""The committed snapshot in data/ and the rules for changing it.

Layout: data/<category>/<country>.json, each {"offers": [...]} sorted by id,
one offer per line so `git log -p` reads as price history.

Merge rules (the project's promise to its readers):
- an offer a source returns is added or updated, and its `last_confirmed` moves;
- an offer a source does not return is kept untouched, the site shows its age;
- an offer is deleted only when its source confirms it is gone (HTTP 404/410
  on the product, or the official register no longer lists the product).
"""

import json
from datetime import datetime, timezone

from . import DATA
from .model import CATEGORIES, STORE_FIELDS, Invalid, normalise, validate


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _content(offer):
    return {key: value for key, value in offer.items() if key not in STORE_FIELDS}


class Store:
    def __init__(self, root=DATA):
        self.root = root
        self.offers = {}
        for category in CATEGORIES:
            folder = root / category
            for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
                for offer in json.loads(path.read_text("utf-8")).get("offers", []):
                    self.offers[offer["id"]] = offer

    def by_source(self, source_id):
        return {key: offer for key, offer in self.offers.items() if offer["source"]["id"] == source_id}

    def merge(self, offers, gone=(), fx=None, stamp=None):
        """Apply one source run. Returns counts and the reasons offers were rejected."""
        stamp = stamp or now_iso()
        counts = {"added": 0, "changed": 0, "confirmed": 0, "removed": 0, "rejected": 0}
        rejected = []
        for offer in offers:
            try:
                offer = validate(normalise(dict(offer), fx))
            except (Invalid, KeyError, TypeError) as error:
                counts["rejected"] += 1
                rejected.append(f"{offer.get('id', '?')}: {error}")
                continue
            old = self.offers.get(offer["id"])
            if old is None:
                counts["added"] += 1
                offer.update(first_seen=stamp, last_changed=stamp)
            else:
                offer["first_seen"] = old.get("first_seen", stamp)
                if _content(old) != _content(offer):
                    counts["changed"] += 1
                    offer["last_changed"] = stamp
                else:
                    counts["confirmed"] += 1
                    offer["last_changed"] = old.get("last_changed", stamp)
            offer["last_confirmed"] = stamp
            self.offers[offer["id"]] = offer
        for offer_id in gone:
            if self.offers.pop(offer_id, None) is not None:
                counts["removed"] += 1
        return counts, rejected

    def save(self):
        grouped = {}
        for offer in self.offers.values():
            grouped.setdefault((offer["category"], offer["country"]), []).append(offer)
        written = set()
        for (category, country), offers in grouped.items():
            path = self.root / category / f"{country}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = ",\n".join(
                "  " + json.dumps(offer, ensure_ascii=False, sort_keys=True)
                for offer in sorted(offers, key=lambda item: item["id"])
            )
            path.write_text('{"offers": [\n' + lines + "\n]}\n", "utf-8")
            written.add(path)
        for category in CATEGORIES:
            folder = self.root / category
            for path in folder.glob("*.json") if folder.is_dir() else ():
                if path not in written:
                    path.unlink()


def read_json(name, default=None):
    path = DATA / name
    return json.loads(path.read_text("utf-8")) if path.is_file() else default


def write_json(name, value):
    path = DATA / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8")
