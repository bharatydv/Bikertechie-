# Ported from SAGEO (beacon-fullstack/tests/test_seo_checks.py): the crawl engine and checks
# now live in backend/sageo/. Tests of SAGEO-only modules were left behind.
"""SEO checks added or rewired in the October 2026 coverage pass, run with no network.

Each one is held to the product rule: the verdict comes from something we
fetched (or a connected source), and says "not measured" when it can't.
Run with:  python -m unittest discover tests
"""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/

from sageo import audits, engine  # noqa: E402


def page(title, body="", head="", h1=True, words=200):
    return ('<html lang="en"><head><title>%s</title>'
            '<meta name="description" content="A description long enough to sit in the range Google shows.">'
            '%s</head><body>%s<p>%s</p>%s</body></html>'
            % (title, head, "<h1>%s</h1>" % title if h1 else "", "word " * words, body))


def sitemap(urls):
    return "<urlset>" + "".join("<url><loc>%s</loc></url>" % u for u in urls) + "</urlset>"


class Web:
    """URL -> HTML, or URL -> {"status", "text", "headers", "to"} for anything fancier.

    Unknown URLs are 404s; "to" is a redirect that requests would follow.
    """

    def __init__(self, pages, elapsed=None):
        self.pages, self.elapsed = pages, elapsed
        self._real = engine.requests

    def look(self, u):
        for k in (u, u + "/", u.rstrip("/")):
            if k in self.pages:
                v = self.pages[k]
                return v if isinstance(v, dict) else {"text": v}
        return None

    def __enter__(self):
        web = self

        class R:
            def __init__(self, u, **k):
                self.history, hops = [], 0
                spec = web.look(u)
                while spec and spec.get("to") and hops < 5:
                    self.history.append(u)
                    u, spec, hops = spec["to"], web.look(spec["to"]), hops + 1
                self.url = u
                self.status_code = (spec or {}).get("status", 200 if spec else 404)
                self.text = (spec or {}).get("text", "")
                self.content = self.text.encode()
                self.headers = (spec or {}).get("headers", {})
                if web.elapsed is not None:
                    self.elapsed = datetime.timedelta(seconds=web.elapsed)

            def close(self):
                pass

        engine.requests = type("m", (), {"get": staticmethod(R), "head": staticmethod(R)})()
        return self

    def __exit__(self, *exc):
        engine.requests = self._real
        return False


def scan(pages, deep=True, **kw):
    with Web(pages, **kw):
        return engine.fetch_site("https://ex.com", deep=deep)


def v(name, ctx):
    return audits._evaluate(name, ctx)


class MisroutedChecksTest(unittest.TestCase):
    """The checks that used to answer a different question than their name."""

    def test_pagespeed_score_reads_pagespeed_not_the_viewport(self):
        ctx = {"ok": True, "viewport": True, "psi": {"score": 31}}
        s, d = v("PageSpeed score (mobile)", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("31/100", d)
        self.assertIsNone(v("PageSpeed score (mobile)", {"ok": True, "viewport": True}))

    def test_mobile_usability_is_not_a_second_viewport_check(self):
        base = {"ok": True, "viewport": True}
        self.assertEqual(v("Mobile usability", dict(base, viewport_content="width=1024"))[0], "warn")
        s, d = v("Mobile usability", dict(base, viewport_content="width=device-width, maximum-scale=1"))
        self.assertEqual(s, "warn")
        self.assertIn("zoom", d)
        self.assertEqual(v("Mobile usability", dict(
            base, viewport_content="width=device-width, initial-scale=1, maximum-scale=5"))[0], "pass")
        # the responsive check is still its own thing
        self.assertEqual(v("Mobile-first / responsive", dict(base, viewport_content="width=1024"))[0], "pass")

    def test_more_than_one_h1_is_not_a_pass(self):
        ctx = scan({
            "https://ex.com/": page("Home", '<a href="/a">Two headings here</a>'),
            "https://ex.com/a": page("Page A", "<h1>A second main heading</h1>"),
        })
        self.assertEqual(ctx["h1_multi_pages"], 1)
        s, d = v("Heading structure (single H1)", ctx)
        self.assertEqual(s, "warn")
        self.assertIn("more than one H1", d)

    def test_skipped_heading_levels(self):
        ctx = scan({"https://ex.com/": page("Home", "<h3>Straight to three</h3>")})
        self.assertEqual(ctx["heading_skip_pages"], 1)
        self.assertIn("skip", v("Heading structure (single H1)", ctx)[1])


class SitemapDiscoveryTest(unittest.TestCase):
    def test_sitemap_found_through_robots_txt(self):
        ctx = scan({
            "https://ex.com/": page("Home"),
            "https://ex.com/robots.txt": "User-agent: *\nAllow: /\nSitemap: https://ex.com/maps/main.xml\n",
            "https://ex.com/maps/main.xml": sitemap(["https://ex.com/"]),
        }, deep=False)
        self.assertTrue(ctx["sitemap_exists"])
        s, d = v("XML sitemap submitted", ctx)
        self.assertEqual(s, "pass")
        self.assertIn("/maps/main.xml", d)
        self.assertIn("listed in robots.txt", d)

    def test_yoast_sitemap_index_without_robots_line(self):
        ctx = scan({
            "https://ex.com/": page("Home"),
            "https://ex.com/sitemap_index.xml": "<sitemapindex><sitemap><loc>https://ex.com/post-sitemap.xml</loc></sitemap></sitemapindex>",
            "https://ex.com/post-sitemap.xml": sitemap(["https://ex.com/"]),
        }, deep=False)
        s, d = v("XML sitemap submitted", ctx)
        self.assertEqual(s, "pass")
        self.assertIn("Sitemap: line", d)

    def test_html_answer_is_not_a_sitemap(self):
        ctx = scan({"https://ex.com/": page("Home"),
                    "https://ex.com/sitemap.xml": page("A catch-all page, not XML")}, deep=False)
        self.assertFalse(ctx["sitemap_exists"])
        self.assertEqual(v("XML sitemap submitted", ctx)[0], "fail")

    def test_robots_points_at_a_missing_sitemap(self):
        ctx = scan({"https://ex.com/": page("Home"),
                    "https://ex.com/robots.txt": "Sitemap: https://ex.com/gone.xml\n"}, deep=False)
        s, d = v("XML sitemap submitted", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("gone.xml", d)


class IndexingTest(unittest.TestCase):
    SITE = {
        "https://ex.com/": page("Home", '<a href="/a">Alpha page</a><a href="/hidden">Hidden page</a>'),
        "https://ex.com/a": page("Alpha"),
        "https://ex.com/hidden": page("Hidden", head='<meta content="noindex, follow" name="robots">'),
        "https://ex.com/old": {"to": "https://ex.com/a"},
        "https://ex.com/sitemap.xml": sitemap(["https://ex.com/", "https://ex.com/a",
                                               "https://ex.com/hidden", "https://ex.com/old",
                                               "https://ex.com/missing"]),
    }

    @classmethod
    def setUpClass(cls):
        cls.ctx = scan(cls.SITE)

    def test_noindex_found_on_inner_pages_whatever_the_attribute_order(self):
        self.assertEqual(self.ctx["noindex_urls"], ["https://ex.com/hidden"])
        s, d = v("Pages indexable (no accidental noindex)", self.ctx)
        self.assertEqual(s, "pass")                  # the home page is fine
        self.assertIn("/hidden", d)

    def test_sitemap_lists_broken_redirected_and_noindexed_urls(self):
        self.assertEqual(self.ctx["sitemap_broken"], ["https://ex.com/missing"])
        self.assertEqual(self.ctx["sitemap_redirects"], ["https://ex.com/old"])
        s, d = v("Sitemap URLs are live and indexable", self.ctx)
        self.assertEqual(s, "fail")
        self.assertIn("/missing", d)
        self.assertIn("noindex", d)

    def test_sitemap_health_needs_a_deep_scan(self):
        shallow = scan(self.SITE, deep=False)
        self.assertEqual(v("Sitemap URLs are live and indexable", shallow)[0], "nd")

    def test_x_robots_tag_header_on_home(self):
        ctx = scan({"https://ex.com/": {"text": page("Home"),
                                        "headers": {"x-robots-tag": "noindex"}}}, deep=False)
        s, d = v("Pages indexable (no accidental noindex)", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("X-Robots-Tag", d)

    def test_soft_404s(self):
        self.assertEqual(v("Missing pages return 404 (no soft 404s)", self.ctx)[0], "pass")
        catch_all = dict(self.SITE)
        with Web(catch_all):
            real = Web.look
            Web.look = lambda self, u: real(self, u) or {"text": page("Anything at all")}
            try:
                ctx = engine.fetch_site("https://ex.com", deep=False)
            finally:
                Web.look = real
        s, d = v("Missing pages return 404 (no soft 404s)", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("200", d)

    def test_soft_404_redirect_to_home(self):
        with Web(self.SITE):
            real = Web.look
            Web.look = lambda self, u: real(self, u) or (
                {"to": "https://ex.com/"} if "sageo-missing" in u else None)
            try:
                ctx = engine.fetch_site("https://ex.com", deep=False)
            finally:
                Web.look = real
        s, d = v("Missing pages return 404 (no soft 404s)", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("home page", d)

    def test_canonicals_across_the_crawl(self):
        ctx = scan({
            "https://ex.com/": page("Home", '<a href="/a">A</a><a href="/b">B</a>',
                                    head='<link rel="canonical" href="https://ex.com/">'),
            "https://ex.com/a": page("A", head='<link rel="canonical" href="/a">'
                                               '<link rel="canonical" href="/b">'),
            "https://ex.com/b": page("B"),
        })
        self.assertEqual(ctx["canon_conflict"], 1)
        self.assertEqual(ctx["canon_missing"], 1)
        self.assertEqual(v("Canonical tags set", ctx)[0], "fail")

    def test_canonical_pointing_at_a_dead_page(self):
        ctx = scan({
            "https://ex.com/": page("Home", '<a href="/a">A</a>', head='<link rel="canonical" href="/">'),
            "https://ex.com/a": page("A", head='<link rel="canonical" href="/deleted">'),
        })
        self.assertEqual(ctx["canon_broken"], ["https://ex.com/deleted"])
        s, d = v("Canonical tags set", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("/deleted", d)


class TechnicalTest(unittest.TestCase):
    def test_www_twin_serving_its_own_copy(self):
        ctx = scan({"https://ex.com/": page("Home"), "https://www.ex.com/": page("Home")}, deep=False)
        s, d = v("HTTP and www versions redirect to one URL", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("https://www.ex.com", d)

    def test_twins_that_redirect(self):
        ctx = scan({"https://ex.com/": page("Home"),
                    "https://www.ex.com/": {"to": "https://ex.com/"},
                    "http://ex.com/": {"to": "https://ex.com/"}}, deep=False)
        s, d = v("HTTP and www versions redirect to one URL", ctx)
        self.assertEqual(s, "pass")
        self.assertIn("http://ex.com", d)

    def test_mixed_content(self):
        ctx = scan({
            "https://ex.com/": page("Home", '<img src="http://cdn.ex.com/a.png" alt="a">'),
        }, deep=False)
        self.assertEqual(v("No mixed content on HTTPS pages", ctx)[0], "warn")
        ctx = scan({
            "https://ex.com/": page("Home", head='<script src="http://cdn.ex.com/app.js"></script>'),
        }, deep=False)
        self.assertEqual(v("No mixed content on HTTPS pages", ctx)[0], "fail")

    def test_ttfb_and_compression_come_from_the_real_response(self):
        big = page("Home", words=2000)
        ctx = scan({"https://ex.com/": big}, deep=False, elapsed=2.4)
        self.assertEqual(v("Server response time (TTFB)", ctx)[0], "fail")
        self.assertEqual(v("Text compression (gzip / brotli)", ctx)[0], "warn")
        ctx = scan({"https://ex.com/": {"text": big, "headers": {"content-encoding": "br"}}},
                   deep=False, elapsed=0.3)
        self.assertEqual(v("Server response time (TTFB)", ctx)[0], "pass")
        self.assertEqual(v("Text compression (gzip / brotli)", ctx), ("pass", "HTML is sent br-compressed."))

    def test_ttfb_not_measured_without_a_timing(self):
        ctx = scan({"https://ex.com/": page("Home")}, deep=False)
        self.assertIsNone(v("Server response time (TTFB)", ctx))

    def test_favicon(self):
        ctx = scan({"https://ex.com/": page("Home")}, deep=False)
        self.assertEqual(v("Favicon set", ctx)[0], "warn")
        ctx = scan({"https://ex.com/": page("Home", head='<link rel="shortcut icon" href="/i.png">')}, deep=False)
        self.assertEqual(v("Favicon set", ctx)[0], "pass")

    def test_web_risk_listing_fails_security(self):
        ctx = {"ok": True, "https": True, "web_risk": {"threats": ["SOCIAL_ENGINEERING"]}}
        s, d = v("Security issues", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("social engineering", d)
        self.assertIn("not checked", v("Security issues", {"ok": True, "https": True})[1])


class ContentTest(unittest.TestCase):
    def test_thin_content_is_judged_across_the_site(self):
        ctx = scan({
            "https://ex.com/": page("Home", '<a href="/a">A</a><a href="/b">B</a>', words=900),
            "https://ex.com/a": page("A", words=40),
            "https://ex.com/b": page("B", words=40),
        })
        self.assertEqual(ctx["thin_pages"], 2)
        s, d = v("Thin content", ctx)
        self.assertEqual(s, "fail")                  # 2 of 3 is over half
        self.assertIn("2 of the 3", d)

    def test_open_graph(self):
        og = '<meta property="og:title" content="t"><meta content="i.png" property="og:image">'
        ctx = scan({"https://ex.com/": page("Home", '<a href="/a">A</a>', head=og),
                    "https://ex.com/a": page("A")})
        self.assertEqual(ctx["og_missing_pages"], 1)
        self.assertIn("1 of the 2", v("Open Graph / social share tags", ctx)[1])

    def test_cannibalization_needs_search_console(self):
        self.assertEqual(v("Keyword cannibalization (Search Console)", {"ok": True})[0], "nd")


class SearchConsoleIndexTest(unittest.TestCase):
    def test_index_verdicts(self):
        rows = [{"url": "https://ex.com/", "indexed": True, "state": "Submitted and indexed"},
                {"url": "https://ex.com/a", "indexed": False, "state": "Crawled - currently not indexed"}]
        ctx = {"ok": True, "gsc": {"verified": True}, "gsc_index": rows}
        s, d = v("Pages indexed in Google (Search Console)", ctx)
        self.assertEqual(s, "fail")                  # 1 of 2 is over 20%
        self.assertIn("Crawled - currently not indexed", d)

    def test_not_measured_without_inspection(self):
        self.assertEqual(v("Pages indexed in Google (Search Console)", {"ok": True})[0], "nd")
        self.assertEqual(v("Pages indexed in Google (Search Console)",
                           {"ok": True, "gsc": {"verified": True}})[0], "nd")


LINKS = {
    "summary": {"backlinks": 900, "referring_domains": 42, "broken_backlinks": 7,
                "backlinks_spam_score": 12},
    "referring_domains": [{"domain": "a.com", "spam": 70}, {"domain": "b.com", "spam": 5}],
    "anchors": [{"anchor": "Ex", "backlinks": 300}, {"anchor": "ex.com", "backlinks": 200},
                {"anchor": "cheap blue widgets", "backlinks": 400}, {"anchor": "", "backlinks": 50}],
    "new_lost": [{"date": "2026-08-01", "new_domains": 1, "lost_domains": 4},
                 {"date": "2026-09-01", "new_domains": 0, "lost_domains": 3},
                 {"date": "2026-10-01", "new_domains": 1, "lost_domains": 2},
                 {"date": "2025-01-01", "new_domains": 99, "lost_domains": 0}],
}


class BacklinkChecksTest(unittest.TestCase):
    ctx = {"ok": True, "final_url": "https://ex.com/", "backlinks": LINKS}

    def test_profile_verdicts(self):
        self.assertEqual(v("Referring domains", self.ctx)[0], "pass")
        s, d = v("Spammy / toxic backlinks", self.ctx)
        self.assertEqual(s, "pass")
        self.assertIn("1 of your top referring domains", d)
        s, d = v("Anchor text distribution", self.ctx)
        self.assertEqual(s, "warn")                  # 400 of 950 on one keyword anchor
        self.assertIn("cheap blue widgets", d)
        self.assertEqual(v("Backlinks to broken pages", self.ctx)[0], "warn")
        s, d = v("Link growth (new vs lost referring domains)", self.ctx)
        self.assertEqual(s, "warn")                  # the 2025 month is outside the window
        self.assertIn("lost 9", d)

    def test_not_measured_without_data(self):
        for name in ("Referring domains", "Spammy / toxic backlinks", "Anchor text distribution",
                     "Backlinks to broken pages", "Link growth (new vs lost referring domains)"):
            s, d = v(name, {"ok": True})
            self.assertEqual(s, "nd")
            self.assertIn("active plan", d)
            self.assertEqual(v(name, {"ok": True, "backlinks": {"error": "Daily research limit reached"}}),
                             ("nd", "Daily research limit reached"))


if __name__ == "__main__":
    unittest.main()
