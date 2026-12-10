"""The multi-page crawl merged into the analyzer report, and the network guard
under it. No network: the crawl runs against the fake web from test_seo_checks.

Run from the repo root:  python -m pytest backend/tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import auditor  # noqa: E402
import full_audit  # noqa: E402
from sageo import _net, engine  # noqa: E402
from test_seo_checks import Web, page  # noqa: E402

C = auditor._check


def page_report(extra=()):
    """A single-page report as auditor.audit_site shapes it (checks + scores)."""
    checks = [
        C("title", "seo", "Title tag", auditor.FAIL, "No title."),
        C("lang", "seo", "Language attribute", auditor.PASS, "en"),
        C("direct_answers", "aeo", "Direct answers under questions", auditor.WARN, "…"),
        C("ai_crawlers", "geo", "AI answer crawlers allowed", auditor.PASS, "…"),
        C("llms_txt", "geo", "llms.txt", auditor.WARN, "None."),
        C("aio_googlebot", "aio", "Googlebot allowed", auditor.PASS, "…"),
        C("https", "security", "HTTPS", auditor.PASS, "…"),
        C("ttfb", "performance", "Server response time", auditor.PASS, "120 ms"),
        *extra,
    ]
    categories, overall = auditor.score_checks(checks)
    return {"domain": "ex.com", "checks": checks, "categories": categories,
            "overall_score": overall, "overall_grade": auditor._grade(overall)}


def crawl_result(is_local=False):
    def pillar(name, *groups):
        return {"overall": 0, "cats": [{"name": g, "checks": cks} for g, cks in groups]}
    return {
        "ok": True, "pages_crawled": 5, "is_local": is_local, "final_url": "https://ex.com/",
        "pillars": {
            "seo": pillar("seo",
                          ("On-Page SEO", [{"n": "Unique title tags (50–60 chars)", "s": "pass", "d": "5 unique.", "fix": "Write one per page."},
                                           {"n": "Thin content", "s": "fail", "d": "3 of 5 pages are thin.", "fix": "Add depth."}]),
                          ("Technical & Architecture", [{"n": "Server response time (TTFB)", "s": "pass", "d": "fast"},
                                                        {"n": "Core Web Vitals", "s": "nd", "d": "Not measured yet"}])),
            "aeo": pillar("aeo", ("Answer content & formatting", [{"n": "Question-style headings", "s": "warn", "d": "Only 1."}])),
            "ai": pillar("ai", ("AI crawler access", [{"n": "GPTBot allowed (OpenAI)", "s": "pass", "d": "Allowed."},
                                                      {"n": "Googlebot allowed", "s": "pass", "d": "Allowed."}])),
            "geo": pillar("geo", ("Local schema & structured data", [{"n": "LocalBusiness schema", "s": "fail", "d": "None."},
                                                                     {"n": "Review volume", "s": "na", "d": "n/a"}])),
        },
    }


class MergeTest(unittest.TestCase):
    def test_crawl_checks_replace_the_single_page_ones_they_cover(self):
        merged = full_audit.merge(page_report(), crawl_result())
        ids = {c["id"] for c in merged["checks"]}
        self.assertNotIn("title", ids)            # covered by the crawl
        self.assertNotIn("direct_answers", ids)
        self.assertNotIn("ai_crawlers", ids)
        self.assertIn("seo:thin_content", ids)
        self.assertIn("ai:gptbot_allowed_openai", ids)
        self.assertEqual(next(c for c in merged["checks"] if c["id"] == "seo:thin_content")["category"], "seo")
        self.assertEqual(next(c for c in merged["checks"] if c["id"] == "ai:gptbot_allowed_openai")["category"], "geo")

    def test_single_page_checks_with_no_crawl_equivalent_are_kept(self):
        ids = {c["id"] for c in full_audit.merge(page_report(), crawl_result())["checks"]}
        self.assertTrue({"lang", "llms_txt", "aio_googlebot", "https", "ttfb"} <= ids)

    def test_duplicates_of_kept_checks_are_dropped(self):
        names = [c["name"] for c in full_audit.merge(page_report(), crawl_result())["checks"]]
        self.assertNotIn("Server response time (TTFB)", names)
        self.assertEqual(names.count("Googlebot allowed"), 1)

    def test_paid_data_checks_survive_the_merge(self):
        cited = C("aio_citations", "aio", "Cited in Google AI Overviews", auditor.FAIL, "0 citations.")
        cited["data_driven"] = True
        ids = {c["id"] for c in full_audit.merge(page_report([cited]), crawl_result())["checks"]}
        self.assertIn("aio_citations", ids)

    def test_unmeasured_checks_are_counted_not_scored(self):
        merged = full_audit.merge(page_report(), crawl_result())
        self.assertEqual(merged["crawl"]["not_measured"], {"seo": 1})
        self.assertNotIn("Core Web Vitals", [c["name"] for c in merged["checks"]])

    def test_fix_and_group_travel_with_each_check(self):
        thin = next(c for c in full_audit.merge(page_report(), crawl_result())["checks"] if c["id"] == "seo:thin_content")
        self.assertEqual(thin["fix"], "Add depth.")
        self.assertEqual(thin["group"], "On-Page SEO")

    def test_local_category_only_for_local_businesses(self):
        self.assertNotIn("local", full_audit.merge(page_report(), crawl_result(is_local=False))["categories"])
        merged = full_audit.merge(page_report(), crawl_result(is_local=True))
        self.assertEqual(merged["categories"]["local"]["failed"], 1)
        self.assertNotIn("geo:review_volume", {c["id"] for c in merged["checks"]})  # n/a is left out

    def test_scores_are_recomputed(self):
        before = page_report()
        merged = full_audit.merge(before, crawl_result())
        self.assertNotEqual(merged["categories"]["seo"], before["categories"]["seo"])
        self.assertEqual(merged["overall_grade"], auditor._grade(merged["overall_score"]))

    def test_a_failed_crawl_keeps_the_single_page_report(self):
        before = page_report()
        merged = full_audit.merge(before, {"ok": False, "error": "timed out"})
        self.assertEqual(merged["checks"], before["checks"])
        self.assertEqual(merged["crawl"], {"ok": False, "error": "timed out"})

    def test_a_blocked_report_is_never_merged(self):
        blocked = {**page_report(), "blocked": True}
        self.assertEqual(full_audit.merge(blocked, crawl_result())["checks"], blocked["checks"])


class CrawlTest(unittest.TestCase):
    def setUp(self):
        full_audit._cache._data.clear()

    def test_crawls_several_pages_of_a_site(self):
        links = "".join(f'<a href="/p{i}">Page {i}</a>' for i in range(1, 6))
        pages = {"https://ex.com": page("Home", body=links)}
        pages.update({f"https://ex.com/p{i}": page(f"Page {i}") for i in range(1, 6)})
        with Web(pages):
            out = full_audit.crawl("https://ex.com")
        self.assertTrue(out["ok"])
        self.assertEqual(out["pages_crawled"], 5)
        self.assertEqual(set(out["pillars"]), {"seo", "aeo", "geo", "ai"})

    def test_an_error_page_is_not_audited(self):
        with Web({"https://ex.com": {"status": 403, "text": "Forbidden"}}):
            out = full_audit.crawl("https://ex.com")
        self.assertFalse(out["ok"])
        self.assertIn("403", out["error"])

    def test_cached_crawl_never_raises(self):
        real = full_audit.crawl
        full_audit.crawl = lambda url: 1 / 0
        try:
            self.assertFalse(full_audit.cached_crawl("https://boom.example")["ok"])
        finally:
            full_audit.crawl = real


class NetworkGuardTest(unittest.TestCase):
    def test_private_and_reserved_addresses_are_not_public(self):
        for ip in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254",
                   "::1", "fe80::1", "::ffff:127.0.0.1", "0.0.0.0", "100.64.0.1"):
            self.assertFalse(_net._is_public_ip(ip), ip)
        self.assertTrue(_net._is_public_ip("8.8.8.8"))

    def test_loopback_host_is_refused(self):
        with self.assertRaises(_net.BlockedAddress):
            _net.public_address("localhost", 80)

    def test_engine_will_not_fetch_internal_addresses(self):
        for url in ("http://127.0.0.1:9/", "http://169.254.169.254/latest/meta-data/", "http://localhost:9/"):
            ctx = engine.fetch_site(url)
            self.assertFalse(ctx["ok"], url)
            self.assertIn("private or reserved", ctx["error"], url)


if __name__ == "__main__":
    unittest.main()
