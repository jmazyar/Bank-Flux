# Bank Flux

**[Open the Bank Flux website](https://jmazyar.github.io/Bank-Flux/)**

Bank Flux is an independent comparison of current accounts, savings accounts, credit cards, SIM-only mobile plans and travel eSIMs. It covers Australia, Canada, France, Germany, Hong Kong, Ireland, New Zealand, Singapore, Spain, Switzerland, the UK and the US, plus travel eSIMs for 24 destinations. Every offer shows the kind of source it comes from and when it was last confirmed.

Everything runs on GitHub's free plan. A GitHub Actions workflow, started by hand or by a push that changes a source, collects the data, commits it to `data/`, then builds the static site and publishes it to GitHub Pages. You don't need to run anything on your own machine.

## Contents

- [How it works](#how-it-works)
- [Data sources](#data-sources)
- [Rules for offers](#rules-for-offers)
- [Repository layout](#repository-layout)
- [Run it locally (optional)](#run-it-locally-optional)
- [GitHub setup](#github-setup)
- [Add or fix a source](#add-or-fix-a-source)

## How it works

```
GitHub Actions, started by hand (or by a push that changes a source)
  collect.yml ── python -m bankflux.collect ──► data/*.json (committed when changed)
       └── site.yml ── python -m bankflux.site ──► dist/ ──► GitHub Pages
```

- **No dependencies.** The collector and the site generator use only the Python standard library (3.12 or newer). Nothing is installed in the workflow or on your machine.
- **Git history is the price history.** Each offer is one line in `data/<category>/<country>.json`, so `git log -p data/` shows every change.
- **The site works without JavaScript.** Every offer is rendered into the HTML. A small script adds search, filters, sorting, side-by-side comparison of up to four offers, and links that keep the current filters.
- **Open data.** Every list is also published as JSON under [`/api/`](https://jmazyar.github.io/Bank-Flux/api/).

## Data sources

| Source | Covers | Kind |
|---|---|---|
| [Consumer Data Right product data](https://www.cdr.gov.au/) | AU accounts, savings, cards | Official |
| [Open Banking open data](https://www.openbanking.org.uk/) | UK current accounts | Official |
| [CFPB credit card survey](https://www.consumerfinance.gov/data-research/credit-card-data/terms-credit-card-plans-survey/) | US credit cards | Official |
| Provider product pages (`curated/official-pages.json`) | Hand-checked offers in all markets | Provider |
| Comparison pages (`curated/comparison-pages.json`) | Tables on public comparison sites | Comparison |
| Mobile plan pages (`curated/sim-pages.json`) | SIM-only plans from operators and portals | Provider or comparison |
| [esimdata.app](https://esimdata.app/) | Travel eSIMs | eSIM index |
| [ECB reference rates](https://www.ecb.europa.eu/stats/eurofxref/) | Currency conversion | Official |

The collector identifies itself as `BankFluxBot` and follows each site's robots.txt, including for redirects; a site whose robots.txt can't be read is skipped. It sends one request at a time to any site and pauses between them. A site that blocks it, shows a bot challenge or asks it to wait more than 30 seconds is skipped for that run. The collector never tries to get around a block. The [sources page](https://jmazyar.github.io/Bank-Flux/about/) shows how each source did on its last run.

## Rules for offers

- An offer that a source returns is added or updated, and its *last confirmed* date moves to today.
- An offer that a source doesn't return stays as it is. The site shows how old it is and marks it after 365 days without confirmation.
- An offer is removed only when the source confirms it is gone: the product page answers 404 or 410, or the official register no longer lists the product. A list that comes back empty, or would drop more than half of a bank's offers at once, removes nothing. For comparison sites the page itself is the source: a row the page no longer shows is removed (unless the page suddenly shows far fewer rows), and so is every offer from a page taken off `curated/comparison-pages.json`.
- When a comparison site lists a product that an official source or the provider's own page also covers, the site shows only the better source. The copy stays in `data/`.
- Mobile plans are ranked by their effective monthly cost over 24 months, including promotions and setup fees. Travel eSIMs are ranked by price per GB in euros.

The [methodology page](https://jmazyar.github.io/Bank-Flux/methodology/) explains the ranking in full.

## Repository layout

```
bankflux/            Python package (standard library only)
  collect.py         runs every source and merges the results into data/
  model.py           offer schema, validation, effective cost and price per GB
  store.py           reads and writes data/ and applies the rules above
  http.py            polite fetcher: robots.txt (also on redirects), pacing, block detection
  sources/           one module per source (see sources/__init__.py for the interface)
  site/              static site generator:
    build.py         loads data/ and writes every page into dist/
    pages.py         home, country, index and info pages
    listing.py       offer list pages: toolbar, filters, compare tray
    offers.py        per-category key figure, facts, sorts and filters
    providers.py     logos and homepages from curated/providers.json (exact names only)
    layout.py, format.py, assets/   page shell, number formatting, CSS and JS
  validate.py        offline checks used in CI
curated/             hand-maintained lists: providers and logos, official pages, comparison and mobile pages
data/                the snapshot, written by the workflow
tests/               unit tests with small fixtures
.github/workflows/   collect.yml (by hand or on source changes), site.yml (build, deploy, delete earlier deployments), ci.yml (pull requests)
```

## Run it locally (optional)

You only need Python 3.12 or newer.

```sh
python3 -m unittest discover -s tests                         # tests, offline
python3 -m bankflux.collect --quick --dry-run                 # small live run that writes nothing
python3 -m bankflux.collect --only au-cdr                     # run one source and update data/
python3 -m bankflux.validate                                  # check data/ and curated/, offline
python3 -m bankflux.site --serve                              # build dist/ and open http://127.0.0.1:8000
```

## GitHub setup

1. In **Settings → Pages**, set **Source** to **GitHub Actions**.
2. In **Settings → Actions → General**, set **Workflow permissions** to **Read and write**, so the collector can commit `data/`.
3. To update the data, open **Actions → Collect → Run workflow**. A push that changes `bankflux/sources/` or `curated/` also starts a collection.

Standard runners are free and unlimited for public repositories. There is no schedule, so nothing expires: a run started by hand works however long the repository has been quiet.

## Add or fix a source

- **Wrong or missing offer on a provider's page:** edit `curated/official-pages.json`. Each entry has the terms plus a few short phrases that must still appear on the page.
- **New comparison or mobile plan page:** add it to `curated/comparison-pages.json` or `curated/sim-pages.json`.
- **New source type:** add a module to `bankflux/sources/` with `SOURCE` and `collect(ctx)`, plus a test with a small fixture.

Pull requests run the tests on Python 3.12 and 3.13, validate the data and build the site.
