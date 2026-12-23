"""Build the static site into dist/ (see bankflux/site/__init__.py).

    python -m bankflux.site            # build into dist/
    python -m bankflux.site --serve    # build, then serve on http://127.0.0.1:8000
"""

import argparse
import functools
import http.server
from pathlib import Path

from .. import DIST
from .build import build


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the Bank Flux static site.")
    parser.add_argument("--out", type=Path, default=DIST)
    parser.add_argument("--serve", action="store_true", help="serve the result on http://127.0.0.1:PORT")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    out = build(args.out)
    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out))
        print(f"Serving on http://127.0.0.1:{args.port}/")
        http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler).serve_forever()


if __name__ == "__main__":
    main()
