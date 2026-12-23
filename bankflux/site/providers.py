"""Curated provider names -> logo and homepage (curated/providers.json)."""

import json
import re

from .. import CURATED

# Words that do not tell two providers apart: "Heartland Bank" is "Heartland".
LEGAL_WORDS = {
    "ab", "ag", "as", "asa", "bank", "bv", "co", "corp", "corporation", "gmbh", "group",
    "inc", "limited", "llc", "ltd", "na", "nv", "plc", "sa", "se", "the",
}


def key(name):
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("&", " and ")).split()
    return " ".join(word for word in words if word not in LEGAL_WORDS) or " ".join(words)


class Providers:
    """Exact matches only, ignoring case, punctuation and legal words: a guess
    would put one company's logo on another's product."""

    def __init__(self, path=CURATED / "providers.json"):
        entries = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        self.by_key = {}
        for name, info in entries.items():
            self.by_key.setdefault(key(name), info)
        self.used_logos = set()

    def get(self, name):
        info = dict(self.by_key.get(key(name), {}))
        logo = info.get("logo")
        if logo and (CURATED / "logos" / logo).is_file():
            self.used_logos.add(logo)
        else:
            info.pop("logo", None)
        return info
