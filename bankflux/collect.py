"""Run every source adapter and update data/.

    python -m bankflux.collect                 # full run (what the Collect workflow does)
    python -m bankflux.collect --quick         # small run for local testing
    python -m bankflux.collect --only au-cdr   # one or more sources by id
"""

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import CURATED
from .fx import ecb_rates
from .http import Blocked, Fetcher, FetchError
from .sources import load_sources
from .store import Store, now_iso, read_json, write_json

_print_lock = threading.Lock()


def say(message):
    with _print_lock:
        print(message, flush=True)


class Context:
    def __init__(self, source, fetch, store, fx, quick):
        self.source = source
        self.fetch = fetch
        self.fx = fx
        self.quick = quick
        self.previous = store.by_source(source["id"])
        self.removed = set()

    def log(self, message):
        say(f"[{self.source['id']}] {message}")

    def gone(self, offer_id):
        self.removed.add(offer_id)

    def curated(self, name):
        return json.loads((CURATED / name).read_text("utf-8"))


def run_source(module, fetch, store, fx, quick):
    source = module.SOURCE
    ctx = Context(source, fetch, store, fx, quick)
    started = time.monotonic()
    offers, state, message = [], "ok", ""
    try:
        for offer in module.collect(ctx) or ():
            offer.setdefault("source", {"id": source["id"], "kind": source["kind"],
                                        "url": source.get("homepage")})
            offers.append(offer)
    except Blocked as error:
        state, message = "blocked", str(error)
    except FetchError as error:
        state, message = "error", str(error)
    except Exception as error:  # an adapter bug must not stop other sources
        state, message = "error", f"{type(error).__name__}: {error}"
    seconds = round(time.monotonic() - started, 1)
    ctx.log(f"{state}: {len(offers)} offers in {seconds}s {message}".rstrip())
    return ctx, offers, state, message


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true", help="small run for local testing")
    parser.add_argument("--only", nargs="*", default=None, help="source ids to run")
    parser.add_argument("--dry-run", action="store_true", help="do not write data/")
    args = parser.parse_args(argv)

    modules = load_sources()
    if args.only:
        modules = [module for module in modules if module.SOURCE["id"] in args.only]
    if not modules:
        sys.exit("No matching sources.")

    fetch = Fetcher()
    store = Store()
    stamp = now_iso()

    fx = read_json("fx.json", {})
    try:
        fx = ecb_rates(fetch)
    except Exception as error:  # keep yesterday's rates
        say(f"[fx] keeping stored rates ({error})")

    with ThreadPoolExecutor(max_workers=len(modules)) as pool:
        runs = list(pool.map(lambda module: run_source(module, fetch, store, fx.get("rates"), args.quick), modules))

    status = read_json("status.json", {})
    for ctx, offers, state, message in runs:
        # A source may only retire offers it owns.
        gone = ctx.removed & ctx.previous.keys()
        counts, rejected = store.merge(offers, gone, fx.get("rates"), stamp)
        previous = status.get(ctx.source["id"], {})
        entry = {
            "title": ctx.source.get("title", ctx.source["id"]),
            "kind": ctx.source["kind"],
            "homepage": ctx.source.get("homepage"),
            "licence": ctx.source.get("licence"),
            "last_run": stamp,
            "state": state,
            "message": message[:300],
            "returned": len(offers),
            **counts,
            "rejected_examples": rejected[:5],
            "last_ok": stamp if state == "ok" else previous.get("last_ok"),
            "failures": 0 if state == "ok" else previous.get("failures", 0) + 1,
        }
        status[ctx.source["id"]] = entry
        say(f"[{ctx.source['id']}] merged: " + ", ".join(f"{key} {value}" for key, value in counts.items()))
        for reason in rejected[:3]:
            say(f"[{ctx.source['id']}]   rejected {reason}")

    say(f"{fetch.requests} requests, {len(store.offers)} offers in the snapshot")
    if args.dry_run:
        return
    store.save()
    if fx:
        write_json("fx.json", fx)
    write_json("status.json", status)


if __name__ == "__main__":
    main()
