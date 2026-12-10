# Ported from SAGEO (beacon-fullstack/tests/test_crawl_graph.py): the crawl engine and checks
# now live in backend/sageo/. Tests of SAGEO-only modules were left behind.
"""Crawl-graph checks, run against a hand-built site with no network.

The point of these is the product rule: every verdict here has to come from the
link graph we actually crawled, and has to say "not measured" when the crawl
can't support it. Run with:  python -m unittest discover tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/

from sageo import audits, engine  # noqa: E402


def page(title, desc, links=(), head=""):
    body = "".join('<a href="%s">%s</a>' % (h, t) for h, t in links)
    return ('<html lang="en"><head><title>%s</title>'
            '<meta name="description" content="%s">%s</head>'
            "<body><h1>%s</h1><p>%s</p>%s</body></html>"
            % (title, desc, head, title, "word " * 200, body))


def sitemap(urls):
    return "<urlset>" + "".join(
        "<url><loc>%s</loc><lastmod>2026-01-01</lastmod></url>" % u for u in urls
    ) + "</urlset>"


class FakeWeb:
    """Serves a dict of URL -> HTML in place of requests/_get_text."""

    def __init__(self, pages):
        self.pages = pages
        self._real = (engine.requests, engine._get_text)

    def look(self, u):
        return (self.pages.get(u) or self.pages.get(u + "/")
                or self.pages.get(u.rstrip("/")))

    def __enter__(self):
        web = self

        class R:
            def __init__(self, u):
                self.url = u
                self.text = web.look(u) or ""
                self.status_code = 200 if web.look(u) is not None else 404
                self.history = []
                self.headers = {}

            def close(self):
                pass

        engine.requests = type("m", (), {
            "get": staticmethod(lambda u, **k: R(u)),
            "head": staticmethod(lambda u, **k: R(u))})()
        engine._get_text = self.look
        return self

    def __exit__(self, *exc):
        engine.requests, engine._get_text = self._real
        return False


LINKED = {
    "https://ex.com/": page(
        "Home page of the Ex company", "The home page of Ex, which sells widgets to people who need them today.",
        [("/a", "Widgets for sale"), ("/b", "click here"), ("/c", "About us")]),
    # /a and /b are deliberate duplicates of each other
    "https://ex.com/a": page(
        "Widgets you can buy from Ex", "Our widget range explained in full, with sizes, prices and delivery times.",
        [("/", "Home"), ("/d", "read more"), ("/c", "About us")]),
    "https://ex.com/b": page(
        "Widgets you can buy from Ex", "Our widget range explained in full, with sizes, prices and delivery times.",
        [("/", "Home")]),
    "https://ex.com/c": page(
        "About Ex and the team behind it", "Who we are, where we started and why we still make widgets by hand.",
        [("/", "Home"), ("/a", "Widgets for sale")]),
    "https://ex.com/d": page(
        "Delivery options and costs at Ex", "How delivery works, what it costs and how long each option takes to arrive.",
        [("/e", "Returns policy")]),
    "https://ex.com/e": page(
        "Returning a widget you bought", "How to return a widget, the window you have, and how refunds are paid out.",
        [("/f", "Terms and conditions")]),
    # four clicks from home, and nothing links to /orphan at all
    "https://ex.com/f": page(
        "Terms and conditions of sale", "The terms and conditions that apply when you buy a widget from us today.", []),
    "https://ex.com/orphan": page(
        "A page nobody links to here", "A page listed in the sitemap that nothing on the site links to at all.", []),
    "https://ex.com/robots.txt": "User-agent: *\nAllow: /\n",
    "https://ex.com/sitemap.xml": sitemap([
        "https://ex.com/", "https://ex.com/a", "https://ex.com/b", "https://ex.com/c",
        "https://ex.com/d", "https://ex.com/e", "https://ex.com/f", "https://ex.com/orphan"]),
}

ALT_EN = ('<link rel="alternate" hreflang="en" href="https://ex.com/">'
          '<link rel="alternate" hreflang="fr" href="https://ex.com/fr/">'
          '<link rel="alternate" hreflang="de" href="https://ex.com/de/">'
          '<link rel="alternate" hreflang="x-default" href="https://ex.com/">')
ALT_FR = ('<link rel="alternate" hreflang="en" href="https://ex.com/">'
          '<link rel="alternate" hreflang="fr" href="https://ex.com/fr/">')
ALT_DE = '<link rel="alternate" hreflang="de" href="https://ex.com/de/">'

INTL = {
    "https://ex.com/": page("Home page of the Ex company", "A description of the home page long enough to sit inside the sensible range.",
                            [("/fr/", "French site"), ("/de/", "German site")], ALT_EN),
    "https://ex.com/fr/": page("Accueil du site Ex en francais", "Une description de la page d accueil assez longue pour rester dans la plage.",
                               [("/", "English site")], ALT_FR),
    "https://ex.com/de/": page("Startseite der Firma Ex hier", "Eine Beschreibung der Startseite die lang genug ist um im Bereich zu bleiben.",
                               [("/", "English site")], ALT_DE),
    "https://ex.com/robots.txt": "User-agent: *\nAllow: /\n",
    "https://ex.com/sitemap.xml": sitemap(
        ["https://ex.com/", "https://ex.com/fr/", "https://ex.com/de/"]),
}


class CrawlGraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with FakeWeb(LINKED):
            cls.ctx = engine.fetch_site("https://ex.com", deep=True)
        with FakeWeb(INTL):
            cls.intl = engine.fetch_site("https://ex.com", deep=True)
        with FakeWeb({"https://ex.com/": page("Only page here at all", "The only page this site has, with nothing else to link to anywhere.")}):
            cls.solo = engine.fetch_site("https://ex.com", deep=True)

    def verdict(self, name, ctx=None):
        return audits._evaluate(name, ctx if ctx is not None else self.ctx)

    # --- click depth ------------------------------------------------------ #
    def test_depth_is_measured_breadth_first(self):
        self.assertEqual(self.ctx["max_depth"], 4)       # / -> a -> d -> e -> f
        self.assertEqual(self.ctx["deep_page_count"], 1)
        self.assertTrue(self.ctx["crawl_complete"])
        s, d = self.verdict("site architecture / crawl depth")
        self.assertEqual(s, "warn")
        self.assertIn("4+ clicks", d)

    def test_depth_not_claimed_from_a_shallow_sample(self):
        with FakeWeb(LINKED):
            shallow = engine.fetch_site("https://ex.com", deep=False)
        self.assertFalse(shallow["crawl_complete"])      # budget ran out first
        self.assertEqual(self.verdict("site architecture / crawl depth", shallow)[0], "nd")

    def test_single_page_site_reads_sensibly(self):
        self.assertEqual(self.verdict("site architecture / crawl depth", self.solo)[0], "pass")

    def test_shallow_depth_is_not_a_clean_bill_of_health(self):
        """A crawl stopped by its page budget cannot say nothing sits deeper."""
        wide = {"https://ex.com/": page(
            "A wide site with many pages", "A home page that links straight out to more pages than the crawler will read.",
            [("/p%d" % i, "Page number %d" % i) for i in range(60)])}
        for i in range(60):
            wide["https://ex.com/p%d" % i] = page(
                "Page number %d of the site" % i,
                "A description of page %d that is long enough to sit inside the sensible range." % i,
                [("/", "Home")])
        with FakeWeb(wide):
            ctx = engine.fetch_site("https://ex.com", deep=True)
        self.assertFalse(ctx["crawl_complete"])
        self.assertEqual(ctx["deep_page_count"], 0)      # nothing deep was *found*
        s, d = self.verdict("site architecture / crawl depth", ctx)
        self.assertEqual(s, "nd")
        self.assertIn("page limit", d)

    def test_one_thinly_linked_page_is_not_a_finding(self):
        """A single page hanging off one link is normal; a quarter of them is not."""
        names = ["/p%d" % i for i in range(10)]
        site = {"https://ex.com/": page(
            "Home page of a cross-linked site", "A home page linking out to every section, plus one page nobody else links to.",
            [(u, "Section %s" % u) for u in names] + [("/lonely", "The lonely page")])}
        for u in names:                      # every section links to all the others
            site["https://ex.com" + u] = page(
                "Section page %s of the site" % u,
                "A description of section %s that is long enough to sit inside the sensible range." % u,
                [("/", "Home")] + [(o, "Section %s" % o) for o in names if o != u])
        site["https://ex.com/lonely"] = page(
            "The one page linked once here", "The only page on this site that a single other page links to, and no more.",
            [("/", "Home")])
        with FakeWeb(site):
            ctx = engine.fetch_site("https://ex.com", deep=True)
        self.assertEqual(ctx["thin_inbound"], 1)
        self.assertEqual(self.verdict("internal linking", ctx)[0], "pass")

    # --- orphans ---------------------------------------------------------- #
    def test_orphan_page_is_found(self):
        self.assertEqual(self.ctx["orphan_candidates"], ["https://ex.com/orphan"])
        self.assertTrue(self.ctx["orphan_full_coverage"])
        s, d = self.verdict("important pages are crawlable")
        self.assertEqual(s, "fail")                      # 1 of 8 is over the 10% line
        self.assertIn("/orphan", d)

    def test_no_orphans_claimed_without_full_coverage(self):
        with FakeWeb(LINKED):
            shallow = engine.fetch_site("https://ex.com", deep=False)
        self.assertFalse(shallow.get("orphan_full_coverage"))
        self.assertEqual(self.verdict("important pages are crawlable", shallow)[0], "nd")

    def test_orphans_not_claimed_without_a_sitemap(self):
        self.assertIsNone(self.solo.get("orphan_candidates"))
        self.assertEqual(self.verdict("important pages are crawlable", self.solo)[0], "nd")

    # --- duplicate titles and descriptions --------------------------------- #
    def test_duplicate_titles_and_descriptions(self):
        self.assertEqual(self.ctx["dup_title_pages"], 2)
        self.assertEqual(self.ctx["dup_meta_pages"], 2)
        self.assertEqual(self.verdict("duplicate content resolved")[0], "fail")
        self.assertEqual(self.verdict("unique title tags (50-60 chars)")[0], "fail")

    def test_duplicates_not_judged_from_one_page(self):
        self.assertEqual(self.verdict("duplicate content resolved", self.solo)[0], "nd")

    def test_distinct_pages_pass(self):
        self.assertEqual(self.verdict("duplicate content resolved", self.intl)[0], "pass")

    # --- internal link graph ------------------------------------------------ #
    def test_inbound_links_and_anchor_text(self):
        self.assertEqual(self.ctx["thin_inbound"], 5)
        self.assertEqual(self.ctx["anchor_generic"], 2)   # "click here", "read more"
        self.assertEqual(self.verdict("internal linking")[0], "warn")
        self.assertEqual(self.verdict("descriptive internal linking")[0], "warn")

    # --- hreflang ----------------------------------------------------------- #
    def test_missing_return_tag_fails(self):
        # en -> de is declared, but /de/ never points back at /
        self.assertEqual(self.intl["hreflang_return_ok"], 2)
        self.assertEqual(self.intl["hreflang_return_bad"], 1)
        self.assertNotIn("x-default", self.intl["hreflang_langs"])
        s, d = self.verdict("hreflang tags", self.intl)
        self.assertEqual(s, "fail")
        self.assertIn("return tag", d)

    def test_x_default_reported_separately(self):
        self.assertTrue(self.intl["hreflang_xdefault"])
        self.assertEqual(self.verdict("x-default fallback", self.intl)[0], "pass")

    def test_no_hreflang_is_not_a_failure(self):
        self.assertEqual(self.verdict("hreflang tags")[0], "nd")
        self.assertEqual(self.verdict("x-default fallback")[0], "nd")


if __name__ == "__main__":
    unittest.main()
