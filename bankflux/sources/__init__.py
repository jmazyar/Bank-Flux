"""Source adapters.

Each module in this package defines:

    SOURCE = {
        "id": "au-cdr",                    # stable id, also the prefix of offer ids
        "kind": "official",                # model.SOURCE_KINDS
        "title": "Consumer Data Right product data",
        "homepage": "https://www.cdr.gov.au/",
        "licence": "…",                    # what the site must say about reuse
        "categories": ["checking", "savings", "cards"],
        "countries": ["AU"],
    }

    def collect(ctx):
        # yield offer dicts (see model.py); call ctx.gone(offer_id) only when the
        # source itself confirms a product no longer exists.
        ...

`ctx` gives: ctx.fetch (http.Fetcher), ctx.log(msg), ctx.quick (bool: keep the
run small, for local testing), ctx.fx (currency -> units per EUR), ctx.previous
(this source's offers from the last snapshot, by id), ctx.gone(id) (only
ids in ctx.previous take effect) and ctx.curated(name) to read curated/<name>.
Raise http.Blocked when the source refuses access; never try to get around it.
"""

import importlib
import pkgutil


def load_sources():
    modules = []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda item: item.name):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        if hasattr(module, "SOURCE") and hasattr(module, "collect"):
            modules.append(module)
    return modules
