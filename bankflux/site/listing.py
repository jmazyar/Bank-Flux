"""Offer list pages: toolbar, cards, compare tray."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from html import escape

from ..markets import CATEGORIES
from .format import ago, age_days, day, money, percent
from .layout import breadcrumbs, page
from .offers import COLUMNS, FIGURE_HEADING, FILTERS, RANGES, SORTS, SOURCE_BADGES, card, rank, tags
from .providers import Providers

BANKING = ("checking", "savings", "cards")
SLUG = {category: info["slug"] for category, info in CATEGORIES.items()}


@dataclass
class Site:
    """Everything the page builders read."""
    now: datetime
    updated: str  # footer line, e.g. "Data last updated 3 Dec 2026"
    last_run: str  # ISO time of the newest collection run
    groups: dict  # (category, market) -> offers
    esim_groups: dict  # destination -> offers
    status: dict
    fx: dict
    total: int
    by_source: Counter
    providers: Providers = field(default_factory=Providers)


def root_for(path):
    depth = path.strip("/").count("/") + 1 if path.strip("/") else 0
    return "../" * depth


def section_of(category):
    return "banking" if category in BANKING else ("esim" if category == "esim" else "mobile")


FORMATS = {
    "money": lambda value, currency: money(value, currency),
    "eur": lambda value, currency: money(value, "EUR"),
    "percent": lambda value, currency: percent(value),
    "gb": lambda value, currency: f"{value} GB",
    "days": lambda value, currency: f"{value} days",
}


def toolbar(category, offers, currency):
    e = escape
    count = len(offers)
    present = Counter(tag for offer in offers for tag in tags(offer))
    sorts = "".join(
        f'<option value="{key.replace("_", "-")}" data-asc="{int(ascending)}">{e(label)}</option>'
        for key, label, _, ascending in SORTS[category]
    ) + '<option value="provider">Provider A–Z</option><option value="confirmed">Recently confirmed</option>'
    chips = "".join(
        f'<label class="chip"><input type="checkbox" name="f" value="{tag}"> {e(label)}</label>'
        for tag, label in FILTERS[category] if present[tag]
    )
    ranges = []
    for key, label, kind, options, style in RANGES.get(category, []):
        slug = key.replace("_", "-")
        word = "up to" if kind == "max" else "at least"
        items = "".join(f'<option value="{option}">{e(word)} {e(FORMATS[style](option, currency))}</option>' for option in options)
        ranges.append(f'<label class="field">{e(label)}<select name="{kind}-{slug}" data-range="{kind}" data-key="{slug}">'
                      f'<option value="">Any</option>{items}</select></label>')
    provider_counts = Counter(offer["provider"] for offer in offers)
    provider_options = "".join(
        f'<option value="{e(name)}">{e(name)} ({number})</option>'
        for name, number in sorted(provider_counts.items(), key=lambda item: item[0].lower())
    )
    kinds = Counter(offer["source"]["kind"] for offer in offers)
    source_select = ""
    if len(kinds) > 1:
        source_options = "".join(
            f'<option value="{kind}">{e(SOURCE_BADGES[kind][0])} ({number})</option>' for kind, number in kinds.most_common()
        )
        source_select = f'<label class="field">Source<select name="src"><option value="">All sources</option>{source_options}</select></label>'
    # Hidden until app.js runs: without the script the full ranked list is shown.
    return f"""<form class="toolbar" role="search" aria-label="Filter offers" hidden>
<div class="toolbar-row">
<label class="search"><span class="sr-only">Search providers</span><input type="search" name="q" placeholder="Search provider or product" autocomplete="off"></label>
<label class="field">Sort<select name="sort">{sorts}</select></label>
<button type="button" class="button ghost filters-toggle" aria-expanded="false" aria-controls="filter-panel">Filters <span data-active-count></span></button>
<div class="view-switch" role="group" aria-label="Layout"><button type="button" data-view="table" aria-pressed="true">Table</button><button type="button" data-view="cards" aria-pressed="false">Cards</button></div>
<p class="count" aria-live="polite">Showing <span data-count>{count}</span> of {count}</p>
</div>
<div class="filter-panel" id="filter-panel">
<label class="field">Provider<select name="p"><option value="">All providers</option>{provider_options}</select></label>
{"".join(ranges)}
{source_select}
<fieldset class="chips"><legend class="sr-only">Features</legend>{chips}</fieldset>
<button type="button" class="link reset" data-reset>Reset filters</button>
</div>
</form>"""


COMPARE_UI = """<div class="tray" hidden>
<p><strong data-tray-count>0</strong> selected <span class="muted">(up to 4)</span></p>
<div class="tray-actions"><button type="button" class="button ghost" data-tray-clear>Clear</button><button type="button" class="button" data-tray-open>Compare</button></div>
</div>
<dialog class="compare-dialog" aria-labelledby="compare-title">
<div class="dialog-head"><h2 id="compare-title">Side by side</h2><button type="button" class="icon-button" data-dialog-close aria-label="Close">✕</button></div>
<div class="compare-scroll"><table class="compare-table"></table></div>
</dialog>"""


def table_head(category):
    """Column headings for the table layout; each cell also carries its own label."""
    cells = "".join(f"<span>{escape(label)}</span>" for label in COLUMNS[category])
    return (f'<div class="offers-head" aria-hidden="true"><span>Provider and product</span>'
            f'<span>{escape(FIGURE_HEADING[category])}</span>{cells}<span></span></div>')


def meta_line(offers, now):
    if not offers:
        return ""
    kinds = Counter(offer["source"]["kind"] for offer in offers)
    providers = len({offer["provider"] for offer in offers})
    latest = max((offer.get("last_confirmed") or "" for offer in offers), default="")
    parts = [f"{len(offers)} offers", f"{providers} providers"]
    if latest:
        parts.append(f"last updated {day(latest)} ({ago(age_days(latest, now))})")
    sources = ", ".join(f"{SOURCE_BADGES[kind][0].lower()} {count}" for kind, count in kinds.most_common())
    return f'<p class="page-meta">{escape(" · ".join(parts))}<br><span class="muted">Sources: {escape(sources)}</span></p>'


def list_page(site, *, path, title, lede, offers, category, crumbs, currency, aside=""):
    root = root_for(path)
    cards = "\n".join(card(offer, site.providers.get(offer["provider"]), site.now, root)
                      for offer in rank(offers, category))
    empty = '<p class="empty" hidden>No offers match these filters. <button type="button" class="link" data-reset>Clear filters</button></p>'
    more = '<p class="more-wrap" hidden><button type="button" class="button ghost" data-more>Show more</button></p>'
    tools = toolbar(category, offers, currency) + "\n" if offers else ""
    if not offers:
        more = ""
        empty = f'<p class="empty">No offers collected for this page yet. Sources are listed on the <a href="{root}about/">sources page</a>.</p>'
    body = f"""<section class="page-head">
{breadcrumbs(root, crumbs)}
<h1>{escape(title)}</h1>
<p class="lede">{escape(lede)}</p>
{meta_line(offers, site.now)}
</section>
{aside}
{tools}<section class="offers as-table" data-category="{category}" aria-label="Offers">
{table_head(category) if offers else ""}
{cards}
</section>
{more}
{empty}
{COMPARE_UI}"""
    return page(root=root, path=path, title=title, description=lede, body=body,
                updated=site.updated, current=section_of(category))
