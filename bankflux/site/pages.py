"""Every page of the site except the offer lists themselves (see listing.py)."""

from html import escape
from urllib.parse import urlsplit

from .. import REPO_URL, SITE_URL
from ..markets import CATEGORIES, ESIM_DESTINATIONS, MARKETS, flag
from ..model import KEY_FIGURE
from .format import day
from .layout import breadcrumbs, category_title, page
from .listing import BANKING, SLUG, list_page, root_for, section_of
from .offers import SOURCE_BADGES, STALE_DAYS, key_figure, rank

COUNTRIES = f"{len(MARKETS)} countries"
DESTINATIONS = f"{len(ESIM_DESTINATIONS)} destinations"
ESIM_CREDIT = ("Plan data: <a href=\"https://esimdata.app/\">esimdata.app</a>. Some “View offer” links go "
               "through esimdata.app and may carry its affiliate tags; Bank Flux earns nothing from them.")


def best_text(offers, category):
    """Headline for a category tile, e.g. 'from €0 per month'."""
    if not offers:
        return "No offers yet"
    value, unit, number = key_figure(rank(offers, category)[0])
    if number is None:
        return f"{len(offers)} offers"
    word = "from" if KEY_FIGURE[category][1] else "up to"
    return f"{word} {value} {unit}"


def country_grid(site, categories, root):
    tiles = []
    for code, market in sorted(MARKETS.items(), key=lambda item: item[1]["name"]):
        chips = "".join(
            f'<li><a href="{root}{code.lower()}/{SLUG[category]}/">{escape(CATEGORIES[category]["short"])} '
            f'<span>{len(site.groups.get((category, code), []))}</span></a></li>'
            for category in categories if site.groups.get((category, code))
        ) or '<li class="none">No offers yet</li>'
        tiles.append(f'<li class="country-card"><a class="country-link" href="{root}{code.lower()}/">{flag(code)}'
                     f'<span class="country-name">{escape(market["name"])}</span><span class="currency">{market["currency"]}</span></a>'
                     f'<ul class="mini">{chips}</ul></li>')
    return f'<ul class="country-grid">{"".join(tiles)}</ul>'


def home(site):
    offers_by_category = lambda category: sum(len(site.groups.get((category, code), [])) for code in MARKETS)
    esim_count = sum(len(offers) for offers in site.esim_groups.values())
    providers = len({offer["provider"] for offers in site.groups.values() for offer in offers})
    healthy = sum(1 for entry in site.status.values() if entry.get("state") == "ok")
    last = escape(day(site.last_run) or "–")
    banking_list = "".join(f'<li>{escape(CATEGORIES[c]["title"])} <span>{offers_by_category(c)}</span></li>' for c in BANKING)
    body = f"""<section class="hero">
<p class="hero-kicker"><span></span>Independent · non-commercial · open data</p>
<h1>Compare everyday money and mobile costs in {COUNTRIES}.</h1>
<p class="hero-lede">Current accounts, savings, credit cards, SIM-only plans and travel eSIMs. Every offer shows where it came from and when it was last confirmed.</p>
<div class="hero-stats"><p><strong>{site.total:,}</strong> offers</p><p><strong>{providers}</strong> banks and providers</p><p><strong>{last}</strong> last update</p></div>
</section>
<section class="section" aria-label="Sections">
<ul class="area-grid">
<li class="area-card area-banking"><h2><a href="banking/">Banking</a></h2><p>Current accounts, savings accounts and credit cards in {COUNTRIES}.</p><ul class="area-list">{banking_list}</ul><a class="button" href="banking/">Compare banking</a></li>
<li class="area-card area-mobile"><h2><a href="mobile/">Mobile</a></h2><p>SIM-only phone plans in {COUNTRIES}, and travel eSIMs for {DESTINATIONS}.</p><ul class="area-list"><li>Mobile plans <span>{offers_by_category("sim")}</span></li><li>Travel eSIMs <span>{esim_count}</span></li></ul><a class="button" href="mobile/">Compare mobile</a></li>
</ul>
</section>
<section class="section" aria-labelledby="countries-title">
<h2 class="section-title" id="countries-title">Browse by country</h2>
{country_grid(site, BANKING + ("sim",), "")}
</section>
<section class="section split" aria-labelledby="trust-title">
<div><h2 id="trust-title">Why trust these numbers</h2>
<p>Official sources come first: Australia's Consumer Data Right, UK Open Banking open data and the US CFPB card survey. Comparison sites fill the gaps, and every card says which kind of source it uses.</p>
<p>Offers are never dropped because a check failed. They are removed only when the provider's page or register confirms the product is gone.</p>
<p><a href="methodology/">Read the methodology</a></p></div>
<div class="note-card"><p class="muted">Last data update</p><p class="big">{last}</p><p class="muted">{len(site.status)} sources, {healthy} healthy · exchange rates ECB {escape(site.fx.get("date", "–"))}</p></div>
</section>"""
    return page(root="", path="", title="Bank Flux", updated=site.updated, body=body,
                description=f"Compare current accounts, savings, credit cards, SIM-only plans and travel eSIMs across {COUNTRIES}, with sources and dates on every offer.")


def banking_index(site):
    path = "banking/"
    root = root_for(path)
    body = f"""<section class="page-head">{breadcrumbs(root, [("Banking", None)])}
<h1>Banking</h1>
<p class="lede">Current accounts, savings accounts and credit cards. Pick a country.</p></section>
{country_grid(site, BANKING, root)}"""
    return page(root=root, path=path, title="Banking", body=body, updated=site.updated, current="banking",
                description=f"Compare current accounts, savings and credit cards in {COUNTRIES}.")


def mobile_index(site):
    path = "mobile/"
    root = root_for(path)
    best = best_text([offer for offers in site.esim_groups.values() for offer in offers], "esim")
    body = f"""<section class="page-head">{breadcrumbs(root, [("Mobile", None)])}
<h1>Mobile</h1>
<p class="lede">SIM-only phone plans where you live, and data eSIMs for when you travel.</p></section>
<h2 class="section-title">SIM-only plans by country</h2>
{country_grid(site, ("sim",), root)}
<h2 class="section-title">Travelling?</h2>
<ul class="cat-grid"><li class="cat-card cat-esim"><h3><a href="{root}esim/">Travel eSIMs</a></h3><p class="big">{escape(best)}</p><p class="muted">Data-only eSIMs for {DESTINATIONS}, ranked by price per GB.</p></li></ul>"""
    return page(root=root, path=path, title="Mobile", body=body, updated=site.updated, current="mobile",
                description=f"Compare SIM-only mobile plans in {COUNTRIES} and travel eSIMs for {DESTINATIONS}.")


def country_page(site, code):
    market = MARKETS[code]
    path = f"{code.lower()}/"
    root = root_for(path)

    def tile(category):
        info = CATEGORIES[category]
        offers = site.groups.get((category, code), [])
        return f"""<li class="cat-card cat-{category}"><h3><a href="{SLUG[category]}/">{escape(info["title"])}</a></h3>
<p class="big">{escape(best_text(offers, category))}</p><p class="muted">{len(offers)} offers · {escape(info["blurb"])}</p></li>"""

    body = f"""<section class="page-head">{breadcrumbs(root, [(market["name"], None)])}
<h1>{flag(code)}{escape(market["name"])}</h1>
<p class="lede">Prices in {market["currency"]}.</p></section>
<h2 class="section-title">Banking</h2>
<ul class="cat-grid">{"".join(tile(category) for category in BANKING)}</ul>
<h2 class="section-title">Mobile</h2>
<ul class="cat-grid">{tile("sim")}
<li class="cat-card cat-esim"><h3><a href="{root}esim/{code.lower()}/">Travel eSIM for {escape(market["name"])}</a></h3><p class="muted">Visiting? Compare data-only eSIMs by price per GB.</p></li></ul>"""
    return page(root=root, path=path, title=market["name"], body=body, updated=site.updated,
                description=f"Compare bank accounts, savings, credit cards and mobile plans in {market['name']}.")


def market_list(site, code, category):
    market, info = MARKETS[code], CATEGORIES[category]
    path = f"{code.lower()}/{info['slug']}/"
    root = root_for(path)
    section = section_of(category)
    return path, list_page(
        site, path=path, title=category_title(category, market["name"]),
        lede=f"{info['blurb']} Prices in {market['currency']}.",
        offers=site.groups.get((category, code), []), category=category, currency=market["currency"],
        crumbs=[(section.capitalize(), f"{root}{section}/"), (market["name"], f"{root}{code.lower()}/"), (info["title"], None)],
    )


def esim_index(site):
    path = "esim/"
    root = root_for(path)
    tiles = []
    for code, name in sorted(ESIM_DESTINATIONS.items(), key=lambda item: item[1]):
        offers = site.esim_groups.get(code, [])
        tiles.append(f"""<li class="country-card"><a class="country-link" href="{code.lower()}/">{flag(code)}<span class="country-name">{escape(name)}</span></a>
<p class="mini-text">{escape(best_text(offers, "esim"))} · {len(offers)} plans</p></li>""")
    body = f"""<section class="page-head">{breadcrumbs(root, [("Mobile", f"{root}mobile/"), ("Travel eSIM", None)])}
<h1>Travel eSIMs</h1>
<p class="lede">Data-only eSIMs for trips, ranked by price per GB in euros. Prices come from the esimdata.app index and are converted with ECB rates.</p></section>
<ul class="country-grid">{"".join(tiles)}</ul>
<p class="muted small-print">{ESIM_CREDIT}</p>"""
    return page(root=root, path=path, title="Travel eSIMs", body=body, updated=site.updated, current="esim",
                description="Compare travel eSIM data plans by price per GB for popular destinations.")


def esim_list(site, code):
    name = ESIM_DESTINATIONS[code]
    path = f"esim/{code.lower()}/"
    root = root_for(path)
    return path, list_page(
        site, path=path, title=f"Travel eSIMs for {name}",
        lede=f"Data-only eSIMs for a trip to {name}, ranked by price per GB.",
        offers=site.esim_groups.get(code, []), category="esim", currency="EUR",
        crumbs=[("Mobile", f"{root}mobile/"), ("Travel eSIM", f"{root}esim/"), (name, None)],
        aside=f'<p class="muted small-print wrap">{ESIM_CREDIT}</p>',
    )


def methodology(site):
    path = "methodology/"
    root = root_for(path)
    body = f"""<section class="page-head">{breadcrumbs(root, [("Methodology", None)])}
<h1>How we compare</h1>
<p class="lede">One honest number per product, the source behind it, and the date it was last confirmed.</p></section>
<article class="prose">
<h2>The number we rank by</h2>
<ul>
<li><strong>Current accounts:</strong> the standard monthly fee before any waiver. If the fee can be waived, the card says how.</li>
<li><strong>Savings:</strong> the headline rate (AER, APY or TAE). Bonus periods and rate caps are shown next to it, and you can sort by the rate after the bonus.</li>
<li><strong>Credit cards:</strong> the annual fee, with purchase APR and foreign transaction fee where the source gives them.</li>
<li><strong>Mobile plans:</strong> the effective monthly cost over 24 months (or the minimum term if longer): all monthly payments, including the price after any promotion, plus setup fees, divided by the number of months. Plans billed every 28 days are scaled to a calendar month.</li>
<li><strong>Travel eSIMs:</strong> price per GB in euros. Unlimited plans show their price per day instead and sort after metered plans.</li>
</ul>
<p>When two offers share that number, the lower APR (cards), more data (mobile plans) or lower price (eSIMs) comes first; for accounts and savings, official data comes before provider pages and comparison sites. Then offers are ordered by provider name. Nobody can pay for a better position; Bank Flux has no commercial relationships.</p>
<h2>Where the data comes from</h2>
<ol>
<li><strong>Official data</strong>: Australia's Consumer Data Right product data, UK Open Banking open data and the US CFPB credit card survey. Banks publish these by law.</li>
<li><strong>Provider pages</strong>: a person checked the terms on the bank's or operator's own page; every collection run confirms the page still says the same.</li>
<li><strong>Comparison sites</strong>: tables on public comparison pages, read politely (robots.txt respected, one request at a time per site).</li>
<li><strong>eSIM index</strong>: the esimdata.app API, which reads eSIM providers' public catalogues daily.</li>
</ol>
<p>The collector runs on GitHub Actions; each card and every page footer show when the data was last updated. If a site refuses automated access, it is skipped and never worked around.</p>
<h2>Freshness and removals</h2>
<p>Each card shows when the offer was last confirmed. After {STALE_DAYS} days without confirmation it is marked in amber, but it stays listed: a failed check is not evidence that a product was withdrawn. An offer is removed only when the provider's page answers “not found”, the official register stops listing the product, or the source's own catalogue or comparison table drops it.</p>
<p>When a comparison site lists a product that official data or the provider's own page also covers, only the better source is shown.</p>
<h2>Money and currencies</h2>
<p>Prices are shown in the market's currency. Travel eSIM prices are converted to euros with the European Central Bank's daily reference rates. US mobile prices usually exclude taxes and fees.</p>
<h2>Corrections</h2>
<p>Spotted a wrong number? <a href="{REPO_URL}/issues">Open an issue on GitHub</a> with a link to the provider's page.</p>
</article>"""
    return page(root=root, path=path, title="Methodology", body=body, updated=site.updated, current="methodology",
                description="How Bank Flux collects, ranks and refreshes offers.")


def about(site):
    path = "about/"
    root = root_for(path)
    rows = []
    for source_id in sorted(set(site.status) | set(site.by_source)):
        entry = site.status.get(source_id, {})
        state = entry.get("state", "not run yet")
        title = escape(entry.get("title") or source_id)
        link = f'<a href="{escape(entry["homepage"])}">{title}</a>' if entry.get("homepage") else title
        kind = SOURCE_BADGES.get(entry.get("kind"), (entry.get("kind") or "–",))[0]
        rows.append(f"""<tr><td>{link}</td><td>{escape(kind)}</td>
<td class="num">{site.by_source.get(source_id, 0)}</td><td><span class="state state-{escape(state)}">{escape(state)}</span></td>
<td>{escape(day(entry.get("last_ok")) or "–")}</td><td class="licence">{escape(entry.get("licence") or "")}</td></tr>""")
    body = f"""<section class="page-head">{breadcrumbs(root, [("Sources and licences", None)])}
<h1>Sources and licences</h1>
<p class="lede">Every source the collector reads, how it did on its last run, and what its licence asks of us.</p></section>
<div class="table-wrap"><table class="sources"><thead><tr><th>Source</th><th>Type</th><th class="num">Offers</th><th>Last run</th><th>Last success</th><th>Licence and attribution</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
<article class="prose">
<h2>Attribution</h2>
<ul>
<li>Travel eSIM data from <a href="https://esimdata.app/">esimdata.app</a>.</li>
<li>Australian product data from the Consumer Data Right product reference data published by each bank.</li>
<li>UK current account data from banks' Open Banking Open Data APIs, used under the Open Banking Open Licence.</li>
<li>US credit card data from the Consumer Financial Protection Bureau's Terms of Credit Card Plans survey (US government work).</li>
<li>Exchange rates: European Central Bank euro reference rates.</li>
</ul>
<h2>The collector</h2>
<p>Requests identify themselves as <code>BankFluxBot</code> with a link to this page, respect robots.txt and wait between requests to the same site. Site owners who prefer not to be included can <a href="{REPO_URL}/issues">open an issue</a>; their pages are removed from the source list.</p>
</article>"""
    return page(root=root, path=path, title="Sources and licences", body=body, updated=site.updated,
                description="Data sources, health and licences behind Bank Flux.")


def api_page(site):
    path = "api/"
    root = root_for(path)
    links = "".join(
        f'<li><a href="{category}/{code}.json">{category}/{code}.json</a> <span class="muted">({len(offers)})</span></li>'
        for (category, code), offers in sorted(site.groups.items())
    ) + "".join(
        f'<li><a href="esim/{code}.json">esim/{code}.json</a> <span class="muted">({len(offers)})</span></li>'
        for code, offers in sorted(site.esim_groups.items())
    )
    body = f"""<section class="page-head">{breadcrumbs(root, [("Open data", None)])}
<h1>Open data</h1>
<p class="lede">Every list on this site is also published as JSON, rebuilt with every collection. The full history is in the <a href="{REPO_URL}/tree/main/data">data folder on GitHub</a>.</p></section>
<article class="prose"><p>Each file is <code>{{"offers": [...]}}</code>; the fields are described in <a href="{REPO_URL}/blob/main/bankflux/model.py">model.py</a>. Please respect the licences listed on the <a href="{root}about/">sources page</a>, in particular the attribution for eSIM data.</p>
<ul class="api-list">{links}</ul></article>"""
    return page(root=root, path=path, title="Open data", body=body, updated=site.updated,
                description="Bank Flux offers as JSON files.")


def not_found(site):
    # Served for any missing path, so links must be absolute.
    home_path = urlsplit(SITE_URL).path
    body = f"""<section class="page-head"><h1>Page not found</h1>
<p class="lede">That page doesn't exist, or it moved when the site was rebuilt.</p>
<p><a class="button" href="{home_path}">Go to the home page</a></p></section>"""
    return page(root=home_path, path="404.html", title="Not found", body=body, updated=site.updated,
                description="Page not found.")
