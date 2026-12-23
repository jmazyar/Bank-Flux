"""Check data/ and curated/ without touching the network.

    python -m bankflux.validate

Fails (exit 1) when an offer breaks the schema, ids collide, files are not
sorted the way the store writes them, links are not http(s), or curated files
reference missing logos.
"""

import json
import sys

from . import CURATED, DATA
from .markets import ESIM_DESTINATIONS, MARKETS
from .model import CATEGORIES, Invalid, is_web_url, validate


def problems():
    found = []
    seen = {}
    for category in CATEGORIES:
        folder = DATA / category
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
            try:
                offers = json.loads(path.read_text("utf-8"))["offers"]
            except (ValueError, KeyError) as error:
                found.append(f"{path}: unreadable ({error})")
                continue
            ids = [offer.get("id") for offer in offers]
            if ids != sorted(ids):
                found.append(f"{path}: offers are not sorted by id")
            countries = ESIM_DESTINATIONS if category == "esim" else MARKETS
            if path.stem not in countries:
                found.append(f"{path}: unknown country {path.stem}")
            for offer in offers:
                try:
                    validate(offer)
                except Invalid as error:
                    found.append(f"{path}: {offer.get('id')}: {error}")
                links = [offer.get("source", {}).get("url")] + [ref.get("url") for ref in offer.get("references") or []]
                for link in links:
                    if link is not None and not is_web_url(link):
                        found.append(f"{path}: {offer.get('id')}: not a web link: {str(link)[:60]!r}")
                if offer.get("category") != category or offer.get("country") != path.stem:
                    found.append(f"{path}: {offer.get('id')} is filed in the wrong file")
                if offer.get("id") in seen:
                    found.append(f"{path}: duplicate id {offer['id']} (also in {seen[offer['id']]})")
                seen[offer.get("id")] = path.name

    providers = json.loads((CURATED / "providers.json").read_text("utf-8"))
    for name, info in providers.items():
        logo = info.get("logo")
        if logo and not (CURATED / "logos" / logo).is_file():
            found.append(f"curated/providers.json: {name} logo {logo} is missing")
    pages = json.loads((CURATED / "official-pages.json").read_text("utf-8"))
    page_ids = [page["id"] for page in pages]
    for duplicate in {page_id for page_id in page_ids if page_ids.count(page_id) > 1}:
        found.append(f"curated/official-pages.json: duplicate id {duplicate}")
    for page in pages:
        if page.get("country") not in MARKETS or not str(page.get("url", "")).startswith("https://"):
            found.append(f"curated/official-pages.json: {page.get('id')} needs a market and an https url")
    return found


def main():
    found = problems()
    for problem in found:
        print(problem)
    print(f"{len(found)} problems")
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
