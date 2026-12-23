"""Write the whole site into an output folder."""

import json
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .. import CURATED, DIST, ROOT, SITE_URL
from ..markets import CATEGORIES, ESIM_DESTINATIONS, MARKETS
from ..store import Store, read_json
from . import pages
from .format import day
from .listing import Site
from .offers import rank
from .providers import key

ASSETS = Path(__file__).parent / "assets"
BUILD_MARK = ".bankflux-site"  # lets build() clear only folders it created


def write(out, path, html):
    target = out / path if path.endswith((".html", ".xml", ".txt", ".json")) else out / path / "index.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, "utf-8")


GENERIC_WORDS = {"account", "accounts", "current", "card", "credit", "savings", "saver", "the"}


def product_key(offer):
    """Provider and product name without the words that vary between sites."""
    provider = key(offer["provider"])
    words = [word for word in key(offer["name"]).split()
             if word not in GENERIC_WORDS and word not in provider.split()]
    return offer["category"], offer["country"], provider, " ".join(words)


def without_duplicates(offers):
    """Drop comparison-site copies of products an official source or the provider's
    own page already lists. They stay in data/; the site shows the better source."""
    better = {product_key(offer) for offer in offers if offer["source"]["kind"] != "comparison"}
    return [offer for offer in offers
            if offer["source"]["kind"] != "comparison" or product_key(offer) not in better]


def load(now):
    store = Store()
    status = read_json("status.json", {})
    groups, esim_groups = defaultdict(list), defaultdict(list)
    for offer in without_duplicates(list(store.offers.values())):
        if offer["category"] == "esim":
            esim_groups[offer["country"]].append(offer)
        else:
            groups[(offer["category"], offer["country"])].append(offer)
    # eSIM lists are a top-60 selection per destination: show the latest
    # selection only. Older plans stay in data/ (nothing is deleted).
    for code, offers in esim_groups.items():
        newest = max(offer.get("last_confirmed") or "" for offer in offers)[:10]
        esim_groups[code] = [offer for offer in offers if (offer.get("last_confirmed") or "")[:10] == newest]
    last_run = max((entry.get("last_run") or "" for entry in status.values()), default="")
    return Site(
        now=now, updated=f"Data last updated {day(last_run) or '–'}", last_run=last_run,
        groups=dict(groups), esim_groups=dict(esim_groups), status=status, fx=read_json("fx.json", {}),
        total=sum(map(len, groups.values())) + sum(map(len, esim_groups.values())),
        by_source=Counter(offer["source"]["id"] for offer in store.offers.values()),
    )


def prepare(out):
    """Empty `out`, refusing to delete a folder this builder did not make."""
    out = Path(out).resolve()
    if out.exists():
        if out in (ROOT, Path.home(), Path(out.anchor)) or not (
                (out / BUILD_MARK).is_file() or out == DIST.resolve() or not any(out.iterdir())):
            raise SystemExit(f"Refusing to clear {out}: it was not made by the site builder.")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / BUILD_MARK).write_text("Built by python -m bankflux.site; safe to delete.\n")
    return out


def build(out=DIST, now=None):
    site = load(now or datetime.now(timezone.utc))
    out = prepare(out)
    shutil.copytree(ASSETS, out / "assets")

    listed = []  # paths for the sitemap

    def emit(path, html):
        write(out, path, html)
        listed.append(path)

    emit("", pages.home(site))
    emit("banking/", pages.banking_index(site))
    emit("mobile/", pages.mobile_index(site))
    for code in MARKETS:
        emit(f"{code.lower()}/", pages.country_page(site, code))
        for category in CATEGORIES:
            emit(*pages.market_list(site, code, category))
    emit("esim/", pages.esim_index(site))
    for code in ESIM_DESTINATIONS:
        emit(*pages.esim_list(site, code))
    emit("methodology/", pages.methodology(site))
    emit("about/", pages.about(site))
    emit("api/", pages.api_page(site))
    write(out, "404.html", pages.not_found(site))

    for (category, code), offers in site.groups.items():
        write(out, f"api/{category}/{code}.json", json.dumps({"offers": rank(offers, category)}, ensure_ascii=False))
    for code, offers in site.esim_groups.items():
        write(out, f"api/esim/{code}.json", json.dumps({"offers": rank(offers, "esim")}, ensure_ascii=False))

    (out / "logos").mkdir()
    for logo in sorted(site.providers.used_logos):
        shutil.copyfile(CURATED / "logos" / logo, out / "logos" / logo)

    lastmod = (site.last_run or site.now.isoformat())[:10]
    urls = "".join(f"<url><loc>{SITE_URL}{path}</loc><lastmod>{lastmod}</lastmod></url>" for path in listed)
    write(out, "sitemap.xml", f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')
    write(out, "robots.txt", f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}sitemap.xml\n")
    (out / ".nojekyll").write_text("")
    print(f"Built {len(listed)} pages, {site.total} offers, {len(site.providers.used_logos)} logos into {out}")
    return out
