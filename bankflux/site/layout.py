"""Page shell shared by every page: head, header, footer."""

from html import escape

from .. import REPO_URL, SITE_URL
from ..markets import CATEGORIES, MARKETS, flag

PALETTES = [("indigo", "Indigo"), ("ocean", "Ocean"), ("forest", "Forest"), ("coral", "Coral"), ("plum", "Plum")]

CURRENT = ' aria-current="page"'
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'")


def countries_menu(root):
    links = "".join(
        f'<li><a href="{root}{code.lower()}/">{flag(code)}{escape(market["name"])}</a></li>'
        for code, market in sorted(MARKETS.items(), key=lambda item: item[1]["name"])
    )
    extra = (f'<li class="menu-sep"><a href="{root}banking/">Banking</a></li><li><a href="{root}mobile/">Mobile</a></li>'
             f'<li><a href="{root}esim/">Travel eSIM</a></li>'
             f'<li><a href="{root}methodology/">Methodology</a></li><li><a href="{root}about/">Sources</a></li>')
    return f"""<details class="menu"><summary>Browse</summary><ul class="menu-list">{links}{extra}</ul></details>"""


def page(*, root, path, title, description, body, updated, current=None):
    """`root` is the relative prefix to the site root ("", "../", "../../");
    `updated` is the footer line about data freshness."""
    e = escape
    full_title = f"{title} · Bank Flux" if title != "Bank Flux" else "Bank Flux: compare bank accounts, cards and mobile plans"
    swatches = "".join(
        f'<label class="swatch"><input type="radio" name="palette" value="{key}"{" checked" if key == "indigo" else ""}>'
        f'<span class="swatch-color" data-swatch="{key}"></span>{label}</label>'
        for key, label in PALETTES
    )
    nav = [
        ("Banking", f"{root}banking/", "banking"),
        ("Mobile", f"{root}mobile/", "mobile"),
        ("Travel eSIM", f"{root}esim/", "esim"),
        ("Methodology", f"{root}methodology/", "methodology"),
    ]
    nav_html = "".join(
        f'<a href="{href}"{CURRENT if key == current else ""}>{label}</a>' for label, href, key in nav
    )
    return f"""<!DOCTYPE html>
<html lang="en" data-palette="indigo">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<title>{e(full_title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{SITE_URL}{path}">
<meta property="og:title" content="{e(full_title)}">
<meta property="og:description" content="{e(description)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{SITE_URL}{path}">
<meta name="theme-color" content="#4338ca">
<link rel="icon" href="{root}assets/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="{root}assets/styles.css">
<script src="{root}assets/theme.js"></script>
<script src="{root}assets/app.js" defer></script>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="topbar">
<div class="topbar-inner">
<a class="brand" href="{root}" aria-label="Bank Flux home"><span class="brand-icon" aria-hidden="true"><i></i><i></i><i></i></span><span>Bank<span class="brand-accent">Flux</span></span></a>
<nav class="mainnav" aria-label="Main">{nav_html}</nav>
<div class="tools">
{countries_menu(root)}
<button class="icon-button" type="button" popovertarget="palette-menu" aria-label="Colour palette" title="Colour palette"><span class="palette-dot"></span></button>
<div id="palette-menu" class="palette-menu" popover><p class="palette-title">Colour palette</p>{swatches}</div>
<button class="icon-button" id="theme" type="button" aria-label="Dark mode" aria-pressed="false" title="Dark mode"><span class="sun" aria-hidden="true">☀</span><span class="moon" aria-hidden="true">☾</span></button>
</div>
</div>
</header>
<main id="main">
{body}
</main>
<footer class="site-foot">
<div class="foot-inner">
<p><strong>Bank Flux</strong> is an independent, non-commercial comparison. It earns nothing from the products listed. Always check terms with the provider before you apply.</p>
<p class="updated">{e(updated)}</p>
<p><a href="{root}methodology/">How we compare</a> · <a href="{root}about/">Sources and licences</a> · <a href="{root}api/">Open data</a> · <a href="{REPO_URL}">Source code</a></p>
</div>
</footer>
</body>
</html>
"""


def breadcrumbs(root, items):
    parts = [f'<li><a href="{root}">Home</a></li>']
    for label, href in items:
        parts.append(f'<li><a href="{href}">{escape(label)}</a></li>' if href else f'<li aria-current="page">{escape(label)}</li>')
    return f'<nav class="crumbs" aria-label="Breadcrumb"><ol>{"".join(parts)}</ol></nav>'


def category_title(category, country_name):
    return f"{CATEGORIES[category]['title']} in {country_name}"
