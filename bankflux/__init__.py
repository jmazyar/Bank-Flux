"""Bank Flux: a static comparison portal for bank products and mobile plans.

Everything runs on the Python standard library, so the collector and the site
generator work the same on a laptop and on a GitHub Actions runner.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CURATED = ROOT / "curated"
DIST = ROOT / "dist"

SITE_URL = "https://jmazyar.github.io/Bank-Flux/"
REPO_URL = "https://github.com/jmazyar/Bank-Flux"
USER_AGENT = f"BankFluxBot/2.0 (+{SITE_URL}about/)"
