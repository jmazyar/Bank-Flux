"""Offline tests for the esimdata adapter (fixtures trimmed from real API answers)."""

import json
import re
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bankflux.http import Blocked, FetchError
from bankflux.model import normalise, validate
from bankflux.sources import esimdata

FIXTURES = Path(__file__).parent / "fixtures" / "esimdata"


def fixture(name):
    return json.loads((FIXTURES / name).read_text("utf-8"))


def plan(pid, provider="p", mb=1024, days=7, usd=5.0, unlimited=False, **extra):
    return {"id": f"{provider}:{pid}", "provider": provider, "name": pid, "data_mb": None if unlimited else mb,
            "unlimited": unlimited, "validity_days": days, "price_usd": usd, "price": f"{usd} USD", **extra}


class Mapping(unittest.TestCase):
    def setUp(self):
        self.brands = {p["slug"]: p["name"] for p in fixture("providers.json")["providers"]}
        self.week = fixture("plans_jp_week_5gb.json")

    def test_offer_validates_and_normalises(self):
        fx = {"USD": 1.04, "CHF": 0.93}
        for raw in self.week["plans"] + fixture("plans_jp_unlimited.json")["plans"]:
            offer = validate(normalise(esimdata.to_offer(raw, "JP", self.brands, fx, self.week["page"]), fx))
            self.assertRegex(offer["id"], r"^esimdata-jp-[a-z0-9-]+$")
            self.assertLessEqual(len(offer["id"]), 150)
            self.assertIsNotNone(offer["terms"]["price_eur"])
            self.assertEqual(offer["source"]["url"], "https://esimdata.app/japan/")
            self.assertEqual(offer["source"]["plan_id"], raw["id"])

    def test_fields(self):
        raw = next(p for p in self.week["plans"] if p["provider"] == "airwaily")
        offer = esimdata.to_offer(raw, "JP", self.brands, {"USD": 1.04})
        self.assertEqual(offer["provider"], "Airwaily")
        self.assertEqual(offer["currency"], "EUR")
        self.assertEqual(offer["terms"]["price"], 4.11)
        self.assertEqual(offer["terms"]["data_gb"], 5.0)
        self.assertFalse(offer["terms"]["unlimited"])
        self.assertEqual(offer["terms"]["validity_days"], 7)
        self.assertEqual(offer["terms"]["scope"], "country")
        self.assertIsNone(offer["terms"]["kyc"])
        self.assertTrue(offer["url"].startswith("https://esimdata.app/go/"))
        self.assertEqual(offer["id"], "esimdata-jp-airwaily-jp-5gb-30days-weekly")

    def test_uk_keeps_uk_and_unknown_currency_falls_back_to_usd(self):
        raw = plan("x", price="7.44 CHF", usd=8.6)
        offer = esimdata.to_offer(raw, "UK", {}, fx={"USD": 1.04})
        self.assertEqual(offer["country"], "UK")
        self.assertTrue(offer["id"].startswith("esimdata-uk-p-"))
        self.assertEqual((offer["currency"], offer["terms"]["price"]), ("USD", 8.6))
        self.assertIn("country=GB", esimdata.plans_url("UK", esimdata.QUERIES[0]))

    def test_unlimited(self):
        raw = next(p for p in fixture("plans_jp_unlimited.json")["plans"] if p.get("throttle"))
        offer = validate(normalise(esimdata.to_offer(raw, "JP", self.brands, {"USD": 1.04}), {"USD": 1.04}))
        self.assertTrue(offer["terms"]["unlimited"])
        self.assertIsNone(offer["terms"]["data_gb"])
        self.assertIsNone(offer["terms"]["price_per_gb_eur"])
        self.assertIn("Mbps", offer["note"])

    def test_daily_plan_note(self):
        raw = next(p for p in fixture("plans_jp_small.json")["plans"] if "a day" in p["data"])
        offer = esimdata.to_offer(raw, "JP", self.brands)
        self.assertIn("a day", offer["note"])

    def test_detail_gives_direct_url_and_topup(self):
        detail = fixture("plan_detail.json")["plan"]
        offer = esimdata.to_offer(detail, "JP", self.brands, detail=detail)
        self.assertEqual(offer["url"], "https://airwaily.com/japan-esim/100mb-7days/")
        self.assertEqual(offer["terms"]["networks"], "NTT docomo, Rakuten Mobile, KDDI/au, SoftBank")
        self.assertEqual(offer["terms"]["data_gb"], 0.1)

    def test_previous_direct_url_reused(self):
        raw = plan("a")
        old = {"url": "https://p.example/a", "terms": {"topup": True}}
        offer = esimdata.to_offer(raw, "JP", {}, previous=old)
        self.assertEqual(offer["url"], "https://p.example/a")
        self.assertTrue(offer["terms"]["topup"])

    def test_name_fallback_and_long_id(self):
        raw = plan("y" * 300)
        raw["name"] = ""
        raw["data"] = "3 GB"
        self.assertEqual(esimdata.plan_name(raw), "3 GB / 7 days")
        oid = esimdata.offer_id("JP", "p", raw["id"])
        self.assertLessEqual(len(oid), 150)
        self.assertRegex(oid, r"^[a-z0-9-]+$")
        self.assertEqual(oid, esimdata.offer_id("JP", "p", raw["id"]))

    def test_networks_text_is_short(self):
        nets = [{"operator": f"Op{i}"} for i in range(7)]
        self.assertEqual(esimdata.networks_text(nets), "Op0, Op1, Op2, Op3 +3 more")
        self.assertIsNone(esimdata.networks_text([]))


class Selection(unittest.TestCase):
    def test_dominated_plans_dropped(self):
        plans = [
            plan("a", mb=5120, days=30, usd=5),
            plan("b", mb=3072, days=7, usd=6),       # dominated by a
            plan("c", mb=10240, days=7, usd=4),      # more data, fewer days than a: kept
            plan("d", mb=3072, days=7, usd=4, provider="q"),  # other provider: kept
            plan("e", unlimited=True, days=30, usd=5),        # same price, more data: dominates a
        ]
        kept = {p["id"] for p in esimdata.undominated(plans)}
        self.assertEqual(kept, {"p:c", "q:d", "p:e"})

    def test_equal_plans_keep_one(self):
        kept = esimdata.undominated([plan("a"), plan("b")])
        self.assertEqual([p["id"] for p in kept], ["p:a"])

    def test_buckets(self):
        self.assertEqual(esimdata.bucket(plan("a", mb=3072, days=7)), ("small", "week"))
        self.assertEqual(esimdata.bucket(plan("a", mb=5120, days=15)), ("5gb", "fortnight"))
        self.assertEqual(esimdata.bucket(plan("a", mb=10240, days=30)), ("10gb", "month"))
        self.assertEqual(esimdata.bucket(plan("a", mb=20480, days=30)), ("20gb", "month"))
        self.assertEqual(esimdata.bucket(plan("a", unlimited=True, days=7)), ("unlimited", "week"))

    def test_spread_and_cap(self):
        plans = [plan(f"s{i}", provider=f"s{i}", mb=1024, days=7, usd=1 + i / 100) for i in range(100)]
        plans += [plan("u", provider="u", unlimited=True, days=30, usd=40)]
        plans += [plan("big", provider="b", mb=51200, days=30, usd=30)]
        chosen = esimdata.select(plans, limit=10)
        ids = [p["id"] for p in chosen]
        self.assertEqual(len(chosen), 10)
        self.assertIn("u:u", ids)
        self.assertIn("b:big", ids)
        self.assertEqual(ids[0], "s0:s0")
        self.assertEqual([p["price_usd"] for p in chosen], sorted(p["price_usd"] for p in chosen))

    def test_select_on_fixtures(self):
        raw = [p for name in ("plans_jp_week_5gb.json", "plans_jp_unlimited.json", "plans_jp_small.json")
               for p in fixture(name)["plans"]]
        raw += raw[:3]  # duplicates across answers
        chosen = esimdata.select(raw)
        self.assertEqual(len({p["id"] for p in chosen}), len(chosen))
        self.assertLessEqual(len(chosen), 60)
        self.assertTrue(any(p["unlimited"] for p in chosen))

    def test_unusable_skipped(self):
        self.assertEqual(esimdata.select([plan("a", usd=None), plan("b", days=0), plan("c", mb=None)]), [])


class FakeFetch:
    def __init__(self, answers, missing=(), blocked=False):
        self.answers, self.missing, self.blocked, self.urls = answers, set(missing), blocked, []
        self.bad_request = set()

    def json(self, url, headers=None, **options):
        self.urls.append(url)
        if self.blocked:
            raise Blocked("403 " + url)
        if url.endswith("/providers"):
            return fixture("providers.json")
        if "/plans/" in url:
            pid = re.sub(r".*/plans/", "", url).replace("%3A", ":")
            if pid in self.missing:
                raise FetchError("400 " + url, 400, b'{"error": "No plan with id ' + pid.encode() + b'"}')
            if pid in self.bad_request:
                raise FetchError("400 " + url, 400, b'{"error": "invalid parameter"}')
            return {"plan": {"id": pid, "url": f"https://direct.example/{pid}", "topup": True}}
        country = parse_qs(urlsplit(url).query)["country"][0]
        return self.answers.get(country, {"page": None, "plans": []})


class FakeCtx:
    def __init__(self, fetch, previous=None, quick=True):
        self.fetch, self.previous, self.quick, self.fx = fetch, previous or {}, quick, {"USD": 1.04}
        self.removed, self.messages = set(), []

    def log(self, message):
        self.messages.append(message)

    def gone(self, offer_id):
        self.removed.add(offer_id)


class Collect(unittest.TestCase):
    def previous(self, pid, country="JP"):
        oid = esimdata.offer_id(country, pid.split(":")[0], pid)
        return {oid: {"id": oid, "country": country, "url": "https://esimdata.app/go/x",
                      "source": {"id": "esimdata", "plan_id": pid}}}

    def test_quick_run(self):
        answers = {"JP": fixture("plans_jp_week_5gb.json")}
        previous = {**self.previous("p:vanished"), **self.previous("p:still-sold"),
                    **self.previous("p:vanished", country="IT")}
        fetch = FakeFetch(answers, missing={"p:vanished"})
        ctx = FakeCtx(fetch, previous)
        offers = list(esimdata.collect(ctx))
        self.assertEqual(len(offers), 10)
        # quick: 3 destinations x one request per query
        self.assertEqual(sum("/plans?" in url for url in fetch.urls), 3 * len(esimdata.QUERIES))
        # JP succeeded and the API says the plan is gone; IT is not fetched in quick mode
        self.assertEqual(ctx.removed, {esimdata.offer_id("JP", "p", "p:vanished")})
        details = [url for url in fetch.urls if "/plans/" in url]
        self.assertLessEqual(len(details), esimdata.QUICK_DETAIL_BUDGET)
        self.assertTrue(any(o["url"].startswith("https://direct.example/") for o in offers))

    def test_other_bad_requests_remove_nothing(self):
        fetch = FakeFetch({"JP": fixture("plans_jp_week_5gb.json")})
        fetch.bad_request = {"p:vanished"}
        ctx = FakeCtx(fetch, self.previous("p:vanished"))
        list(esimdata.collect(ctx))
        self.assertEqual(ctx.removed, set())

    def test_failed_destination_removes_nothing(self):
        class Failing(FakeFetch):
            def json(self, url, headers=None, **options):
                if "/plans?" in url and "country=JP" in url:
                    raise FetchError("500 " + url)
                return super().json(url)
        ctx = FakeCtx(Failing({}, missing={"p:vanished"}), self.previous("p:vanished"))
        list(esimdata.collect(ctx))
        self.assertEqual(ctx.removed, set())

    def test_blocked_propagates(self):
        with self.assertRaises(Blocked):
            list(esimdata.collect(FakeCtx(FakeFetch({}, blocked=True))))


if __name__ == "__main__":
    unittest.main()
