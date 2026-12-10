# Ported from SAGEO (beacon-fullstack/tests/test_aeo_checks.py): the crawl engine and checks
# now live in backend/sageo/. Tests of SAGEO-only modules were left behind.
"""AEO checks — answer features, answer shape, schema applicability and validity.

Same rule as everywhere: a verdict comes from the page, the real results page
or Search Console, or it says "not measured". Run with:
python -m unittest discover tests
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sageo import audits, engine  # noqa: E402
from test_seo_checks import page, scan, sitemap, v  # noqa: E402


def ld(obj):
    import json
    return '<script type="application/ld+json">%s</script>' % json.dumps(obj)


SERP = {
    "organic": [{"link": "https://other.com/a", "position": 1}],
    "answerBox": {"link": "https://other.com/a", "snippet": "..."},
    "peopleAlsoAsk": [
        {"question": "How long do blue widgets last?", "link": "https://www.ex.com/faq"},
        {"question": "Are widgets safe for children?", "link": "https://other.com/safe"},
    ],
    "aiOverview": {"text": "...", "references": [{"link": "https://blog.ex.com/guide"}]},
    "knowledgeGraph": {"title": "Ex Ltd", "website": "https://ex.com/"},
}


class AnswerFeaturesTest(unittest.TestCase):
    def test_ai_overview_citation_comes_from_the_results_page_not_gemini(self):
        serp = engine._parse_serper(SERP, "ex.com", "blue widgets")
        self.assertTrue(serp["ai_overview_cited"])
        s, d = v("Cited in Google AI Overviews (SGE)", {"ok": True, "serp": serp})
        self.assertEqual(s, "pass")
        # a Gemini answer alone proves nothing about AI Overviews
        self.assertIsNone(v("Cited in Google AI Overviews (SGE)", {"ok": True, "ai": {"gemini": True}}))
        other = dict(SERP, aiOverview={"references": [{"link": "https://notex.com/x"}]})
        self.assertEqual(v("Cited in Google AI Overviews (SGE)",
                           {"ok": True, "serp": engine._parse_serper(other, "ex.com")})[0], "fail")
        none = dict(SERP, aiOverview=None)
        self.assertEqual(v("Cited in Google AI Overviews",
                           {"ok": True, "serp": engine._parse_serper(none, "ex.com")})[0], "nd")

    def test_paa_presence_means_your_site_answers_one(self):
        serp = engine._parse_serper(SERP, "ex.com", "blue widgets")
        self.assertEqual(serp["paa_you"], ["How long do blue widgets last?"])
        self.assertEqual(v("People Also Ask (PAA) presence", {"ok": True, "serp": serp})[0], "pass")
        theirs = engine._parse_serper(dict(SERP, peopleAlsoAsk=SERP["peopleAlsoAsk"][1:]), "ex.com", "q")
        s, d = v("People Also Ask (PAA) presence", {"ok": True, "serp": theirs})
        self.assertEqual(s, "warn")
        self.assertIn("Are widgets safe", d)

    def test_featured_snippet_with_none_shown_is_not_a_failure(self):
        serp = engine._parse_serper(dict(SERP, answerBox=None), "ex.com", "q")
        self.assertEqual(v("Featured snippets owned", {"ok": True, "serp": serp})[0], "nd")
        serp = engine._parse_serper(SERP, "ex.com", "q")
        self.assertEqual(v("Featured snippets owned", {"ok": True, "serp": serp})[0], "fail")

    def test_knowledge_panel_is_read_from_the_brand_search(self):
        topic = engine._parse_serper(dict(SERP, knowledgeGraph={}), "ex.com", "blue widgets")
        brand = engine._parse_serper(SERP, "ex.com", "ex")
        s, d = v("Knowledge Panel / entity presence",
                 {"ok": True, "serp": topic, "serp_brand": brand, "brand": "ex"})
        self.assertEqual(s, "pass")
        self.assertIn("“ex”", d)
        someone = engine._parse_serper(dict(SERP, knowledgeGraph={"title": "Ex (band)",
                                                                  "website": "https://exband.com"}), "ex.com")
        s, d = v("Knowledge Panel / entity presence",
                 {"ok": True, "serp": topic, "serp_brand": someone, "brand": "ex"})
        self.assertEqual(s, "warn")
        self.assertIn("Ex (band)", d)

    def test_lookalike_domains_are_not_you(self):
        self.assertTrue(engine._on_site("https://www.ex.com/a", "ex.com"))
        self.assertFalse(engine._on_site("https://notex.com/a", "ex.com"))
        self.assertFalse(engine._on_site("https://ex.com.evil.io/a", "ex.com"))

    def test_gemini_is_not_asked_during_an_audit(self):
        def boom(*a, **k):
            raise AssertionError("Gemini should not be called by the audit")
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": "x"}, clear=True), \
                mock.patch.object(engine, "ask_gemini", boom):
            ctx = {"ok": True}
            audits._augment(ctx, "https://ex.com", "", deep=True)
        self.assertEqual(ctx["ai"], {})

    def test_paa_questions_answered_by_headings(self):
        serp = engine._parse_serper(SERP, "ex.com", "blue widgets")
        ctx = {"ok": True, "serp": serp,
               "site_headings": ["How long do blue widgets last?", "Our story"]}
        s, d = v("People Also Ask questions answered on your site", ctx)
        self.assertEqual(s, "pass")                  # 1 of 2 is half
        ctx["site_headings"] = ["Our story"]
        self.assertEqual(v("People Also Ask questions answered on your site", ctx)[0], "warn")


FAQ_GOOD = ld({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
    {"@type": "Question", "name": "How long do widgets last?",
     "acceptedAnswer": {"@type": "Answer", "text": "About ten years."}}]})
FAQ_BAD = ld({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": "Do they rust?"}]})
ORG = ld({"@type": "Organization", "name": "Ex", "url": "https://ex.com",
          "sameAs": ["https://en.wikipedia.org/wiki/Ex", "https://www.linkedin.com/company/ex"]})
ARTICLE = ld({"@type": "BlogPosting", "headline": "Widget care", "datePublished": "2026-01-02"})

ANSWER_SITE = {
    "https://ex.com/": page("Home", '<a href="/faq">FAQ</a><a href="/blog/care">Care</a>'
                                    '<a href="/how-to-fit">Fit</a>', head=ORG),
    "https://ex.com/faq": page("Widget FAQ", "<h2>How long do widgets last?</h2><p>%s</p>"
                                             "<h2>Do they rust?</h2><div>Long answer elsewhere</div>"
                                             % ("word " * 45), head=FAQ_GOOD + FAQ_BAD),
    "https://ex.com/blog/care": page("Widget care", '<iframe src="https://www.youtube.com/embed/x"></iframe>'
                                                    "<ol><li>a</li><li>b</li><li>c</li></ol>",
                                     head=ARTICLE + '<meta name="robots" content="max-snippet:20">'),
    "https://ex.com/how-to-fit": page("How to fit a widget",
                                      '<script type="application/ld+json">{broken</script>',
                                      head='<meta name="robots" content="nosnippet">'),
    "https://ex.com/sitemap.xml": sitemap(["https://ex.com/", "https://ex.com/blog/care",
                                           "https://ex.com/how-to-fit"]),
}


class AnswerShapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = scan(ANSWER_SITE)

    def test_snippet_blocks(self):
        self.assertEqual(self.ctx["nosnippet_urls"], ["https://ex.com/how-to-fit"])
        self.assertEqual(self.ctx["max_snippet_min"], 20)
        s, d = v("Snippets allowed (no nosnippet / max-snippet limits)", self.ctx)
        self.assertEqual(s, "fail")
        self.assertIn("nosnippet", d)

    def test_max_snippet_limit_alone(self):
        ctx = dict(self.ctx, nosnippet_urls=[])
        s, d = v("Snippets allowed (no nosnippet / max-snippet limits)", ctx)
        self.assertEqual(s, "fail")                  # 20 characters is under 50
        self.assertIn("max-snippet:20", d)

    def test_concise_answers_under_question_headings(self):
        self.assertEqual((self.ctx["q_count_all"], self.ctx["q_concise_all"]), (2, 1))
        self.assertEqual(v("Snippet-length answers under question headings", self.ctx)[0], "warn")

    def test_lists_and_video(self):
        self.assertEqual(v("Lists for steps and rankings", self.ctx)[0], "pass")
        s, d = v("VideoObject schema on video content", self.ctx)
        self.assertEqual(s, "warn")
        self.assertIn("1 page", d)

    def test_schema_validity_is_site_wide_and_checks_required_properties(self):
        self.assertEqual(self.ctx["ld_errors_all"], 1)
        self.assertIn(("https://ex.com/faq", "FAQ Question with no acceptedAnswer text"),
                      self.ctx["ld_problems"])
        self.assertEqual(v("Schema valid (Rich Results Test)", self.ctx)[0], "fail")
        fixed = dict(self.ctx, ld_errors_all=0)
        s, d = v("Schema valid (Rich Results Test)", fixed)
        self.assertEqual(s, "warn")
        self.assertIn("acceptedAnswer", d)

    def test_entity_markup(self):
        s, d = v("sameAs to authoritative sources", self.ctx)
        self.assertEqual(s, "pass")
        self.assertIn("wikipedia", d)
        s, d = v("Organization details complete (logo, url, contact)", self.ctx)
        self.assertEqual(s, "warn")
        self.assertIn("logo", d)
        self.assertIn("contact", d)

    def test_article_dates_and_author(self):
        s, d = v("Article dates and author in schema", self.ctx)
        self.assertEqual(s, "warn")
        self.assertIn("dateModified", d)
        self.assertIn("author", d)

    def test_schema_applicability(self):
        self.assertEqual(v("Article / BlogPosting schema", self.ctx)[0], "pass")
        self.assertEqual(v("HowTo schema", self.ctx)[0], "warn")       # /how-to-fit has no HowTo
        self.assertEqual(v("QAPage / Question / Answer schema", self.ctx)[0], "na")
        self.assertEqual(v("Speakable schema (voice)", self.ctx)[0], "na")
        self.assertEqual(v("FAQPage schema", self.ctx)[0], "pass")
        plain = scan({"https://ex.com/": page("Plain home page")})
        for name in ("HowTo schema", "Article / BlogPosting schema", "Article schema on blog",
                     "QAPage / Question / Answer schema", "Speakable schema (voice)"):
            self.assertEqual(v(name, plain)[0], "na", name)

    def test_answer_pages_missing_from_the_sitemap(self):
        self.assertEqual(self.ctx["answer_page_urls"], ["https://ex.com/faq"])
        s, d = v("Sitemap includes answer pages", self.ctx)
        self.assertEqual(s, "warn")
        self.assertIn("/faq", d)
        partial = dict(self.ctx, sitemap_complete=False)
        self.assertEqual(v("Sitemap includes answer pages", partial)[0], "nd")
        shallow = scan(ANSWER_SITE, deep=False)
        self.assertEqual(v("Sitemap includes answer pages", shallow)[0], "nd")

    def test_authorship(self):
        # an article with no byline and no author markup
        self.assertEqual(v("Expert authorship & bios", self.ctx)[0], "fail")
        with_author = scan(dict(ANSWER_SITE, **{"https://ex.com/blog/care": page(
            "Widget care", '<a href="/authors/sam">Sam Lee</a>')}))
        self.assertEqual(v("Expert authorship & bios", with_author)[0], "pass")

    def test_lookalikes_from_a_real_crawl_are_not_counted(self):
        """python.org: <article> on static pages, /community/, rel=author -> humans.txt."""
        site = {
            "https://ex.com/": page("Home", '<a href="/about/legal/">Legal</a><a href="/community/">Community</a>',
                                    head='<link rel="author" href="/humans.txt">'),
            "https://ex.com/about/legal/": page("Legal", "<article><p>Terms.</p></article>"),
            "https://ex.com/community/": page("Community", "<p>Join the mailing lists.</p>"),
        }
        ctx = scan(site)
        self.assertEqual(ctx["article_pages"], 0)
        self.assertEqual(ctx["qa_pages"], 0)
        self.assertFalse(ctx["author_markup"])
        self.assertEqual(v("Article / BlogPosting schema", ctx)[0], "na")
        self.assertEqual(v("QAPage / Question / Answer schema", ctx)[0], "na")
        dated = scan({"https://ex.com/": page("Post", '<article><time datetime="2026-05-01">May 1</time></article>')})
        self.assertEqual(dated["article_pages"], 1)
        qa = scan({"https://ex.com/": page("Home", '<a href="/questions/how-do-i">Q</a>'),
                   "https://ex.com/questions/how-do-i": page("How do I?")})
        self.assertEqual(qa["qa_pages"], 1)

    def test_jump_links_on_long_pages(self):
        body = "".join("<h2 id='s%d'>Section %d</h2><p>%s</p>" % (i, i, "word " * 250) for i in range(4))
        no_toc = scan({"https://ex.com/": page("Long guide", body)})
        self.assertEqual(v("Jump links on long answers", no_toc)[0], "warn")
        toc = "".join('<a href="#s%d">Section %d</a>' % (i, i) for i in range(4))
        with_toc = scan({"https://ex.com/": page("Long guide", toc + body)})
        self.assertEqual(v("Jump links on long answers", with_toc)[0], "pass")
        self.assertEqual(v("Jump links on long answers", self.ctx)[0], "nd")


class ReadabilityTest(unittest.TestCase):
    def test_plain_and_dense_text(self):
        plain = "<p>%s</p>" % ("We fix cars. It is quick. You can wait here. " * 20)
        dense = "<p>%s</p>" % ("Comprehensive organisational transformation necessitates "
                               "interdepartmental collaboration notwithstanding considerable "
                               "institutional complexity and administrative fragmentation. " * 12)
        self.assertEqual(v("Readable answers (plain language)",
                           scan({"https://ex.com/": page("Home", plain, words=0)}, deep=False))[0], "pass")
        self.assertEqual(v("Readable answers (plain language)",
                           scan({"https://ex.com/": page("Home", dense, words=0)}, deep=False))[0], "fail")

    def test_not_scored_for_other_languages(self):
        ctx = {"ok": True, "html_lang": "de", "read_totals": (20, 400, 600)}
        self.assertEqual(v("Readable answers (plain language)", ctx)[0], "nd")


class QuestionRanksTest(unittest.TestCase):

    def test_not_the_main_query_rank(self):
        ctx = {"ok": True, "serp": {"position": 4, "page1": True}}
        self.assertEqual(v("Rank tracking for snippets / questions", ctx)[0], "nd")


if __name__ == "__main__":
    unittest.main()
