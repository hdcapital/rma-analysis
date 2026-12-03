import copy
import csv
import datetime as dt
import gzip
import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from rma.analyse import aggregate, cohort_table, load_raw, report_html, run, transitions, write_csv
from rma.demo import generate, record
from rma.document import embedded
from rma.http import Blocked, validate_url, get
from rma.normalise import day, normalise, number, select
from rma.profiles import in_shard, page_urls
from rma.sitemaps import child_sitemaps, iter_urls, fetch, main as sitemap_main

CONFIG = json.loads(Path("config/analysis.json").read_text())


class ExtractorTests(unittest.TestCase):
    def test_script_attribute_order_and_single_quotes(self):
        html = """<html><head><script type='application/json' nonce='x' id='ng-state'>{"agentCode":"a","isPremium":true}</script><script type='application/ld+json'>{"@type":"Person"}</script><meta content='hello &amp; world' property='og:title'><link href='https://example.test' rel='canonical'></head></html>"""
        r = embedded(html)
        self.assertTrue(r["ng_state"]["isPremium"])
        self.assertEqual(r["meta"]["og:title"], "hello & world")
        self.assertEqual(len(r["ld_json"]), 1)

    def test_competitor_data_does_not_contaminate(self):
        r = record("a", 12, None)
        r["ng_state"]["competitors"] = [{"agentCode": "b", "planName": "attract", "reviewCount": 9000}]
        n = normalise(r, CONFIG)
        self.assertEqual(n["tier"], "unknown")
        self.assertEqual(n["review_count"], 24)

    def test_missing_or_false_features_do_not_mean_free(self):
        r = record("a", 12, None, isPremium=False, isBranded=False)
        self.assertIsNone(normalise(r, CONFIG)["paid_proxy"])

    def test_premium_not_exact_plan(self):
        r = record("a", 12, None, isPremium=True)
        n = normalise(r, CONFIG)
        self.assertEqual(n["tier"], "paid_unknown")
        self.assertTrue(n["paid_proxy"])

    def test_generic_gallery_is_not_paid_evidence(self):
        n = normalise(record("a", 12, None, mediaGallery=["photo"]), CONFIG)
        self.assertIsNone(n["paid_proxy"])
        self.assertTrue(n["signals"]["gallery"])

    def test_conflicting_subject_values_are_unknown(self):
        r = record("a", 12, "attract")
        r["ng_state"]["stale"] = {"agentCode": "a", "planName": "free"}
        n = normalise(r, CONFIG)
        self.assertEqual(n["tier"], "unknown")
        self.assertIn("explicit_tier", n["conflicts"])

    def test_free_and_premium_conflict(self):
        self.assertEqual(normalise(record("a", 12, "free", isPremium=True), CONFIG)["tier"], "unknown")

    def test_review_dates_only_in_subject(self):
        r = record("a", 12, "build", reviews=[{"datePublished": "2026-12-01", "id": "r1"}])
        r["ng_state"]["competitor"] = {"agentCode": "b", "reviews": [{"datePublished": "2026-12-03"}]}
        n = normalise(r, CONFIG)
        self.assertEqual(n["latest_observed_review"], "2026-12-01")
        self.assertFalse(n["review_history_complete"])

    def test_errors_and_bot_challenge_rejected(self):
        for status in (403, 404, 429, 500):
            r = record("a", 12, "build"); r["status"] = status
            self.assertIsNone(normalise(r, CONFIG))
        r = record("a", 12, "build"); r["meta"]["title"] = "Just a moment..."
        self.assertIsNone(normalise(r, CONFIG))

    def test_empty_shell_not_a_profile(self):
        r = record("a", 12); r["ng_state"] = {}; r["raw_html"] = "<h1>Welcome</h1>"
        self.assertIsNone(normalise(r, CONFIG))

    def test_canonical_other_agent_is_rejected(self):
        r = record("a", 12, "build")
        r["meta"]["canonical"] = "https://www.ratemyagent.com.au/real-estate-agent/other-b/sales/overview"
        self.assertIsNone(normalise(r, CONFIG))

    def test_configured_paths_still_subject_checked(self):
        r = record("a", 12, None)
        r["ng_state"]["competitor"] = {"agentCode": "b", "billing": {"label": "attract"}}
        cfg = copy.deepcopy(CONFIG)
        cfg["profile_object_paths"] = ["/ng_state/*"]
        cfg["field_paths"] = {"explicit_tier": ["/billing/label"]}
        self.assertEqual(normalise(r, cfg)["tier"], "unknown")

    def test_dom_review_and_sold_card(self):
        r = record("a", 12); r["ng_state"] = {}
        r.update(embedded('''<title>Example - Verified Reviews &amp; Properties For Sale</title><h1>Example</h1><div>Agent at <a href="/real-estate-agency/ex-aa/sales/overview">Agency Example</a></div><span>(12 reviews)</span><h2>About Example</h2><p>2000 reviews elsewhere</p><h2>Example's reviews</h2><div><time datetime="2026-12-01">2 days ago</time></div><h2>Example's properties</h2><p>Example has 3 properties for sale and sold 21 properties in the last 12 months</p><article>Sold Sep 3, 2026 $691,000 <a href="/property/address-nsw-2000-x">Address</a></article><article>For Sale Guide $900,000 <a href="/property/other-nsw-2000-y">Other</a></article><footer>1 day ago</footer>'''))
        n = normalise(r, CONFIG)
        self.assertEqual(n["review_count"], 12)
        self.assertEqual(n["latest_observed_review"], "2026-12-01")
        self.assertEqual(n["agency"], "Agency Example")
        self.assertEqual(n["sold_12m"], 21)
        self.assertEqual(len(n["properties"]), 1)
        self.assertEqual(n["properties"][0]["sold_price"], 691000)
        self.assertEqual(n["state"], "UNKNOWN")  # A sold property is not the agent's home state.

    def test_date_precision_and_future_rejection(self):
        now = dt.date(2026, 12, 3)
        self.assertEqual(day("about 2 months ago", now), ("2026-10-04", "approximate"))
        self.assertEqual(day("2030-01-01", now), (None, None))
        self.assertEqual(day("2026-12-01T09:23:00Z", now)[1], "exact")

    def test_numeric_and_paths(self):
        self.assertEqual(number("$1.4m"), 1400000)
        self.assertIsNone(number("Price withheld"))
        self.assertIsNone(number(True))
        self.assertEqual(select({"x": [{"value": 1}, {"value": 2}]}, "/x/*/value"), [("/x/0/value", 1), ("/x/1/value", 2)])


class AnalyticalTests(unittest.TestCase):
    def snap(self, month, rows, config_hash="x"):
        return {"snapshot_id": f"s{month}", "as_of": f"2026-{month:02d}-03", "config_hash": config_hash,
                "config": CONFIG, "agents": [normalise(r, CONFIG) for r in rows]}

    def test_missing_is_not_churn(self):
        a = self.snap(11, [record("a", 11, "build")]); b = self.snap(12, [])
        self.assertEqual(transitions(a, b, CONFIG)[0]["event"], "not_observed")

    def test_possible_churn_requires_explicit_free(self):
        a = self.snap(11, [record("a", 11, "build")])
        for plan, event in ((None, "paid_signal_unobservable"), ("free", "possible_churn")):
            b = self.snap(12, [record("a", 12, plan)])
            self.assertEqual(transitions(a, b, CONFIG)[0]["event"], event)

    def test_upgrade_conversion_and_first_seen_distinct(self):
        a = self.snap(11, [record("a", 11, "build"), record("b", 11, "free")])
        b = self.snap(12, [record("a", 12, "attract"), record("b", 12, "build"), record("c", 12, "build")])
        self.assertEqual([r["event"] for r in transitions(a, b, CONFIG)], ["upgrade", "possible_conversion", "first_observed_paid"])

    def test_schema_change_and_long_gap_not_churn(self):
        a = self.snap(11, [record("a", 11, "build")])
        b = self.snap(12, [record("a", 12, "free")], "different")
        self.assertEqual(transitions(a, b, CONFIG)[0]["event"], "not_comparable")
        b["config_hash"] = "x"; a["agents"][0]["observed_at"] = "2026-01-01T00:00:00+00:00"
        self.assertEqual(transitions(a, b, CONFIG)[0]["event"], "not_comparable")

    def test_review_delta_correction(self):
        a = self.snap(11, [record("a", 11, "build", reviewCount=30)])
        b = self.snap(12, [record("a", 12, "build", reviewCount=20)])
        row = transitions(a, b, CONFIG)[0]
        self.assertTrue(row["review_count_correction"])
        self.assertIsNone(row["reviews_added_per_30d_proxy"])

    def test_arr_excludes_unknown_and_does_not_extrapolate(self):
        agents = [normalise(record("a", 12, "build"), CONFIG), normalise(record("b", 12), CONFIG)]
        row = aggregate(agents, "state", CONFIG)[0]
        self.assertEqual(row["list_price_annual_value_low_aud"], 648)
        self.assertEqual(row["unknown_tier_agents"], 1)

    def test_cohort_denominator_excludes_missing_but_reports_coverage(self):
        a = self.snap(11, [record("a", 11, "build"), record("b", 11, "build")])
        b = self.snap(12, [record("a", 12, "build")])
        row = cohort_table([a, b])[-1]
        self.assertEqual(row["observable_retention_proxy"], 1)
        self.assertEqual(row["cohort_status_coverage"], .5)

    def test_csv_formula_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.csv"
            write_csv(path, [{"name": "=1+2"}], ["name"])
            with path.open(encoding="utf-8-sig") as f:
                self.assertEqual(next(csv.DictReader(f))["name"], "'=1+2")

    def test_end_to_end_two_month_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            generate(tmp)
            p = Path(tmp) / "analysis/demo-2026-12"
            summary = json.loads((p / "summary.json").read_text())
            self.assertEqual(summary["observed_agents"], 5)
            self.assertEqual(summary["event_counts"]["possible_churn"], 1)
            self.assertEqual(summary["event_counts"]["not_observed"], 1)
            self.assertIn("NOT LIVE DATA", (p / "report.html").read_text())
            self.assertTrue((p / "snapshot.json.gz").exists())

    def test_empty_raw_does_not_write_false_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "No valid"):
                run(tmp, Path(tmp) / "out", "config/analysis.json", "config/licensed_agents.csv", "config/reported_revenue.csv", "empty")
            self.assertFalse((Path(tmp) / "out").exists())

    def test_corrupt_raw_fails_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            with gzip.open(Path(tmp) / "bad.jsonl.gz", "wt") as f:
                f.write('{"broken":')
            with self.assertRaises(json.JSONDecodeError):
                load_raw(tmp)


class CollectionTests(unittest.TestCase):
    def test_http_refusal_stops_without_retry(self):
        error = urllib.error.HTTPError("https://www.ratemyagent.com.au/a", 403, "Forbidden", {}, None)
        with patch("rma.http.robots_delay", return_value=0), patch("rma.http._opener.open", side_effect=error) as request:
            with self.assertRaises(Blocked):
                get("https://www.ratemyagent.com.au/a")
            self.assertEqual(request.call_count, 1)

    def test_entity_only_does_not_replace_broader_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
            out = Path(tmp) / "sitemaps" / today
            out.mkdir(parents=True)
            (out / "manifest.json").write_text(json.dumps({"entity_scope_complete": True, "entities_only": False}))
            (out / "agency_listings.csv").write_text("preserve this broader snapshot")
            with patch("rma.sitemaps.config.DATA_DIR", tmp), patch("sys.argv", ["sitemaps", "--entities-only"]), patch("rma.sitemaps.get") as request:
                sitemap_main()
                request.assert_not_called()
            self.assertEqual((out / "agency_listings.csv").read_text(), "preserve this broader snapshot")

    def test_only_allowed_host(self):
        validate_url("https://www.ratemyagent.com.au/real-estate-agent/a/sales/overview")
        for url in ("http://www.ratemyagent.com.au/", "https://api.ratemyagent.com.au/", "https://evil.test", "https://u:p@www.ratemyagent.com.au/"):
            with self.assertRaises(ValueError):
                validate_url(url)

    def test_namespaced_sitemap_and_escaped_urls(self):
        xml = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://x.test?a=1&amp;b=2</loc><lastmod>2026-12-01</lastmod></url></urlset>'
        self.assertEqual(list(iter_urls(xml)), [("https://x.test?a=1&b=2", "2026-12-01")])
        self.assertEqual(child_sitemaps('<sitemapindex><sitemap>\n<loc>https://x.test/1.xml</loc></sitemap></sitemapindex>'), ['https://x.test/1.xml'])

    def test_failed_sitemap_cannot_look_empty(self):
        with patch("rma.sitemaps.get", return_value=(500, None)):
            with self.assertRaises(RuntimeError):
                fetch("https://www.ratemyagent.com.au/sitemap.xml")

    def test_shards_disjoint_and_complete(self):
        for code in ("aa111", "bb222", "cc333"):
            self.assertEqual(sum(in_shard(code, n, 10) for n in range(10)), 1)

    def test_url_generation(self):
        row = {"entity_type": "agent", "slug": "example-abc", "verticals": "sales"}
        self.assertEqual(len(list(page_urls(row, ["overview", "reviews"]))), 2)


if __name__ == "__main__":
    unittest.main()
