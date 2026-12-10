# Ported from SAGEO (beacon-fullstack/tests/test_geo_checks.py): the crawl engine and checks
# now live in backend/sageo/. Tests of SAGEO-only modules were left behind.
"""GEO checks — local presence, the Business Profile, NAP and locale structure.

Same rule as everywhere: verdicts come from the pages, Google Maps results or
markup we actually read, or they say "not measured" — and local checks say
"not applicable" for a site that isn't a local business.
Run with:  python -m unittest discover tests
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sageo import audits, engine  # noqa: E402
from test_seo_checks import page, scan, v  # noqa: E402


def ld(obj):
    return '<script type="application/ld+json">%s</script>' % json.dumps(obj)


PLACES = {"places": [
    {"position": 1, "title": "Rival Plumbing", "phoneNumber": "(512) 555-9999",
     "website": "https://notacme.com/", "rating": 4.9, "ratingCount": 400},
    {"position": 2, "title": "Acme Plumbing", "address": "1 Main St, Austin, TX 78701",
     "phoneNumber": "(512) 555-1234", "website": "https://www.acme.com/", "rating": 4.6,
     "ratingCount": 120, "category": "Plumber"},
]}


class PhoneTest(unittest.TestCase):
    def test_versions_and_dates_are_not_phone_numbers(self):
        self.assertEqual(engine._phones("Python 3.13.0 released 2025-10-07, build 3.12.7.1"), set())
        self.assertEqual(engine._phones("Released on 2024/11/05 at 10:30"), set())

    def test_real_numbers_in_common_formats(self):
        got = engine._phones("Call (512) 555-1234 or +44 20 7946 0958 or +91 98765 43210")
        self.assertEqual(got, {"5125551234", "2079460958", "9876543210"})

    def test_tel_links_and_schema_telephone(self):
        html = '<a href="tel:+15125551234">Call</a>' + ld({"@type": "Plumber", "telephone": "512.555.9876"})
        self.assertEqual(engine._phones("", html), {"5125551234", "5125559876"})


class LocalScopeTest(unittest.TestCase):
    def test_local_business_subtypes(self):
        for t in ("Dentist", "Plumber", "ShoeStore", "HVACBusiness", "MedicalClinic", "LocalBusiness"):
            self.assertTrue(engine.is_local_type(t), t)
        for t in ("OnlineStore", "OnlineBusiness", "Service", "Organization", "WebSite"):
            self.assertFalse(engine.is_local_type(t), t)
        s, d = v("LocalBusiness schema", {"ok": True, "location": "Austin", "schema_types_all": ["Dentist"]})
        self.assertEqual(s, "pass")
        self.assertIn("Dentist", d)

    def test_local_checks_do_not_apply_to_a_non_local_site(self):
        ctx = {"ok": True, "schema_types_all": ["WebSite"], "phone_pages": 6, "phone_variants": 19}
        for name in ("Review volume", "Reviews", "Local reviews", "NAP consistency (site and Business Profile)",
                     "NAP consistency", "NAP consistency / citations", "LocalBusiness schema",
                     "Dedicated location page", "Local pack ranking", "Google Business Profile found"):
            self.assertEqual(v(name, ctx)[0], "na", name)
        # general checks in the same pillar still run
        self.assertNotEqual(v("Location-data privacy (GDPR/CCPA)", ctx)[0], "na")

    def test_any_local_signal_makes_it_local(self):
        for extra in ({"location": "Austin, Texas"}, {"schema_types_all": ["Bakery"]},
                      {"postal_addresses": [{"postalCode": "78701"}]}, {"gbp": {"title": "Acme"}}):
            self.assertTrue(audits._is_local(dict({"ok": True}, **extra)), extra)


class BusinessProfileTest(unittest.TestCase):
    def test_parse_and_match_the_listing(self):
        places = engine.parse_places(PLACES)
        self.assertEqual(engine.match_place(places, "acme.com")["title"], "Acme Plumbing")
        # no website on the listing: the site's phone number identifies it
        nosite = [dict(p, website=None) for p in places]
        self.assertEqual(engine.match_place(nosite, "acme.com", ["5125551234"])["title"], "Acme Plumbing")
        self.assertIsNone(engine.match_place(places, "cme.com"))
        self.assertIsNone(engine.parse_places({"error": "quota"}))     # no answer, not "no listings"

    def lookups(self, places=PLACES):
        ctx = {"ok": True, "location": "Austin, Texas", "site_phones": ["5125551234"]}
        with mock.patch.object(engine, "serper_places", lambda q: engine.parse_places(places)):
            audits._local_lookups(ctx, "acme.com", "Acme", "plumber", "Austin, Texas")
        return ctx

    def test_profile_reviews_and_local_pack(self):
        ctx = dict(self.lookups(), final_url="https://acme.com/")
        self.assertEqual(ctx["gbp_query"], "Acme Austin")
        s, d = v("Google Business Profile found", ctx)
        self.assertEqual(s, "pass")
        self.assertIn("4.6", d)
        self.assertEqual(v("Review volume", ctx)[0], "pass")             # 120 reviews
        self.assertEqual(v("Average rating", ctx)[0], "pass")            # 4.6
        s, d = v("Local pack ranking", ctx)
        self.assertEqual(s, "pass")                                      # #2 is in the 3-pack
        self.assertIn("#2", d)

    def test_not_in_maps_results(self):
        ctx = dict(self.lookups({"places": PLACES["places"][:1]}), final_url="https://acme.com/")
        self.assertEqual(v("Google Business Profile found", ctx)[0], "fail")
        self.assertEqual(v("Local pack ranking", ctx)[0], "fail")
        self.assertEqual(v("Review volume", ctx)[0], "nd")              # no double penalty

    def test_self_marked_up_stars_are_not_google_reviews(self):
        ctx = {"ok": True, "location": "Austin", "rating": {"value": 5.0, "count": 900}}
        s, d = v("Review volume", ctx)
        self.assertEqual(s, "nd")
        self.assertIn("SERPER_API_KEY", d)

    def test_nap_against_the_profile(self):
        base = {"ok": True, "location": "Austin", "phone_pages": 3, "phone_variants": 1,
                "phone_dominant": 1.0, "gbp_search": [], "page_texts": [("https://acme.com/", "austin 78701")]}
        g = {"title": "Acme", "phone": "(512) 555-1234", "address": "1 Main St, Austin, TX 78701"}
        s, d = v("NAP consistency (site and Business Profile)", dict(base, site_phones=["5125550000"], gbp=g))
        self.assertEqual(s, "fail")
        self.assertIn("(512) 555-1234", d)
        moved = dict(base, site_phones=["5125551234"], gbp=dict(g, address="9 Elm St, Austin, TX 78704"))
        self.assertEqual(v("NAP consistency (site and Business Profile)", moved)[0], "warn")
        self.assertEqual(v("NAP consistency (site and Business Profile)",
                           dict(base, site_phones=["5125551234"], gbp=g))[0], "pass")

    def test_multi_location_business_is_not_inconsistent(self):
        """Joe's Pizza: several locations, one number each, all linked to one site."""
        ctx = {"ok": True, "location": "New York", "phone_pages": 3, "phone_variants": 6,
               "phone_dominant": 0.3, "gbp_search": [], "site_phones": ["2122670860", "7183882216"],
               "gbp_listings": [{"title": "Joe's Broadway", "phone": "(212) 267-0860"},
                                {"title": "Joe's Williamsburg", "phone": "(718) 388-2216"},
                                {"title": "Joe's Carmine", "phone": None}]}
        s, d = v("NAP consistency (site and Business Profile)", ctx)
        self.assertEqual(s, "pass")
        self.assertIn("3 locations", d)
        ctx["site_phones"] = ["2122670860"]
        s, d = v("NAP consistency (site and Business Profile)", ctx)
        self.assertEqual(s, "warn")
        self.assertIn("Williamsburg", d)

    def test_listings_on_the_site_are_collected_across_both_searches(self):
        two = {"places": PLACES["places"] + [{"title": "Acme East", "address": "9 Elm St",
                                              "website": "https://acme.com/east"}]}
        ctx = BusinessProfileTest.lookups(self, two)
        self.assertEqual(sorted(l["title"] for l in ctx["gbp_listings"]), ["Acme East", "Acme Plumbing"])

    def test_profile_address_means_a_storefront(self):
        ctx = {"ok": True, "location": "New York", "gbp": {"address": "1435 Broadway"}}
        s, d = v("Service-area handled correctly", ctx)
        self.assertEqual(s, "pass")
        self.assertIn("1435 Broadway", d)
        self.assertEqual(v("Service-area (areaServed) markup", ctx)[0], "na")

    def test_postcodes(self):
        self.assertEqual(audits._postcode("1 Main St, Austin, TX 78701"), "78701")
        self.assertEqual(audits._postcode("10 Downing St, London SW1A 2AA, UK"), "SW1A 2AA")
        self.assertEqual(audits._postcode("MG Road, Bengaluru, Karnataka 560001"), "560001")


PLUMBER = ld({"@context": "https://schema.org", "@type": "Plumber", "name": "Acme Plumbing",
              "telephone": "+1-512-555-1234", "url": "https://ex.com/",
              "address": {"@type": "PostalAddress", "streetAddress": "1 Main St",
                          "addressLocality": "Austin", "postalCode": "78701"}})
MAP = '<iframe src="https://www.google.com/maps/embed?pb=1"></iframe>'
LOCAL_SITE = {
    "https://ex.com/": page("Acme Plumbing in Austin",
                            '<p>Plumbers serving Austin since 1999.</p><a href="/contact">Contact</a>'
                            '<a href="/services/drains">Drains</a><a href="/services/boilers">Boilers</a>'
                            '<a href="/blog/austin-water">Blog</a>', head=PLUMBER),
    "https://ex.com/contact": page("Contact Acme", "<p>1 Main St, Austin 78701</p>" + MAP),
    "https://ex.com/services/drains": page("Drain repair"),
    "https://ex.com/services/boilers": page("Boiler repair"),
    "https://ex.com/blog/austin-water": page("Hard water in Austin homes", "<p>Austin water is hard.</p>"),
}


class LocalPagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = dict(scan(LOCAL_SITE), location="Austin, Texas")

    def test_on_page_checks_are_four_different_measurements(self):
        verdicts = {n: v(n, self.ctx) for n in ("Local keywords in content", "Dedicated location page",
                                                 "Service / service-area pages", "Local content (blog / FAQs)")}
        self.assertEqual(len({d for _, d in verdicts.values()}), 4)
        self.assertEqual(verdicts["Dedicated location page"][0], "pass")
        self.assertIn("/contact", verdicts["Dedicated location page"][1])
        self.assertEqual(verdicts["Service / service-area pages"][0], "pass")
        self.assertEqual(verdicts["Local content (blog / FAQs)"][0], "pass")
        self.assertEqual(verdicts["Local keywords in content"][0], "pass")

    def test_local_schema_details(self):
        self.assertEqual(self.ctx["local_name"], "Acme Plumbing")
        s, d = v("PostalAddress markup", self.ctx)
        self.assertEqual(s, "warn")
        self.assertIn("addressCountry", d)
        s, d = v("LocalBusiness details complete (address, phone, hours, geo)", self.ctx)
        self.assertEqual(s, "fail")                  # hours, geo and image are missing
        self.assertIn("opening hours", d)
        self.assertEqual(v("Service-area handled correctly", self.ctx)[0], "pass")
        self.assertEqual(v("Service-area (areaServed) markup", self.ctx)[0], "na")

    def test_nap_text_includes_the_address(self):
        self.assertEqual(self.ctx["site_phones"], ["5125551234"])
        self.assertEqual(v("NAP in crawlable text on site", self.ctx)[0], "pass")
        no_addr = dict(self.ctx, page_texts=[(u, t.replace("78701", "")) for u, t in self.ctx["page_texts"]])
        self.assertEqual(v("NAP in crawlable text on site", no_addr)[0], "warn")

    def test_no_city_means_not_measured_not_failed(self):
        ctx = dict(self.ctx, location="")
        self.assertEqual(v("Local keywords in content", ctx)[0], "nd")


ALT = ('<link rel="alternate" hreflang="en" href="https://ex.com/">'
       '<link rel="alternate" hreflang="de" href="https://ex.com/de/">')


class LocaleStructureTest(unittest.TestCase):
    def test_single_language_is_not_applicable(self):
        ctx = scan({"https://ex.com/": page("Home")})
        self.assertEqual(v("ccTLD / subfolder structure", ctx)[0], "na")
        self.assertEqual(v("URL structure for locales (ccTLD/subdomain/subfolder)", ctx)[0], "na")
        self.assertEqual(v("Localized content per locale", ctx)[0], "na")

    def test_subfolders_and_a_page_in_the_wrong_language(self):
        site = {"https://ex.com/": page("Home", '<a href="/de/">Deutsch</a>', head=ALT),
                # claims to be German, is marked up as English
                "https://ex.com/de/": page("Startseite", head=ALT)}
        ctx = scan(site)
        self.assertEqual(v("ccTLD / subfolder structure", ctx)[0], "pass")
        self.assertEqual(ctx["locale_checked"], 2)
        s, d = v("Localized content per locale", ctx)
        self.assertEqual(s, "fail")
        self.assertIn("/de/", d)

    def test_language_parameters(self):
        ctx = {"ok": True, "final_url": "https://ex.com/",
               "hreflang_urls": ["https://ex.com/?lang=de", "https://ex.com/?lang=fr"]}
        self.assertEqual(v("ccTLD / subfolder structure", ctx)[0], "warn")


if __name__ == "__main__":
    unittest.main()
