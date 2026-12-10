"""
Crawl engine — fetches a site and extracts the signals the audits need.

Brought over from SAGEO (beacon-fullstack/beacon/engine.py). The only changes:
every request goes through _net (public internet only, body size capped) and
the crawler identifies itself as BikerTechie.

Everything here is best-effort and defensive: a failed fetch or a missing API
key never raises; the caller falls back to the demo status for that check.

Fetch-based signals (no API key needed): HTTPS, robots.txt + AI-bot rules,
the sitemap (wherever robots.txt says it is), title, meta description,
viewport, canonical, H1s, hreflang, image alt coverage, word count,
phone-in-text, JSON-LD schema types, X-Robots-Tag, compression, response time,
how a missing URL answers (soft 404s), and whether the www and http:// twins
of the site redirect to it.

The crawl is breadth-first and keeps the link graph, so click depth, inbound
links, orphan pages, duplicate titles/descriptions, anchor-text quality and
hreflang return tags are all measured across the page set rather than guessed
at from the home page.

Optional signals (need keys): Core Web Vitals (PageSpeed), SERP features
(serper.dev), malware/phishing listings (Google Web Risk), and per-engine AI
citations (OpenAI / Anthropic / Google / Perplexity).
"""
import os
import re
import gzip
import json
import datetime
import urllib.parse
from collections import Counter

from ._net import requests

try:
    import anthropic
except ImportError:  # optional: Claude checks report "not measured" without it
    anthropic = None

UA = "Mozilla/5.0 (compatible; BikerTechieAuditor/1.0; +https://bikertechie.com/audit)"
TIMEOUT = 12

# Hosts/TLDs we treat as credible outbound citations (a strong AI-citation signal).
_CREDIBLE_TLDS = (".gov", ".edu", ".gov.uk", ".ac.uk", ".int")
_CREDIBLE_HOSTS = ("wikipedia.org", "wikidata.org", "doi.org", "ncbi.nlm.nih.gov",
                   "who.int", "nih.gov", "arxiv.org", "jstor.org", "nature.com",
                   "sciencedirect.com", "europa.eu")
_SOCIAL_HOSTS = ("facebook.com", "instagram.com", "twitter.com", "x.com",
                 "linkedin.com", "youtube.com", "tiktok.com", "pinterest.com",
                 "yelp.com", "threads.net")
# Query/host fragments that mark a link as paid or affiliate.
_AFFILIATE_HINTS = ("affiliate", "aff_id", "affiliateid", "utm_medium=affiliate",
                    "amzn.to", "clickbank", "shareasale", "partner_id")
_LEGACY_IMG = re.compile(r"\.(?:jpe?g|png|gif|bmp)(?:\?|$)", re.I)
_NEXTGEN_IMG = re.compile(r"\.(?:webp|avif)(?:\?|$)", re.I)


def norm_url(url: str) -> str:
    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    return url


def domain_name(url: str) -> str:
    host = urllib.parse.urlparse(norm_url(url)).netloc.split(":")[0]
    return host[4:] if host.startswith("www.") else host


# --------------------------------------------------------------------------- #
#  Core fetch                                                                   #
# --------------------------------------------------------------------------- #
def fetch_site(url: str, deep: bool = False) -> dict:
    """Fetch the homepage + robots.txt + sitemap and parse everything."""
    ctx = {"input_url": norm_url(url), "ok": False}
    try:
        r = requests.get(ctx["input_url"], headers={"User-Agent": UA},
                         timeout=TIMEOUT, allow_redirects=True)
        ctx.update(ok=True, status=r.status_code, final_url=r.url,
                   https=r.url.startswith("https://"), html=r.text[:1_000_000],
                   redirect_hops=len(r.history),
                   headers={k.lower(): v for k, v in r.headers.items()})
    except Exception as e:  # noqa: BLE001
        ctx["error"] = str(e)
        return ctx

    base = ctx["final_url"]
    ctx["robots"] = _get_text(urllib.parse.urljoin(base, "/robots.txt"))
    declared = re.findall(r"^\s*sitemap:\s*(\S+)", ctx["robots"] or "", re.I | re.M)
    ctx["sitemap_declared"] = declared
    ctx["sitemap_url"], sm = _find_sitemap(base, declared)
    ctx["sitemap_exists"] = bool(sm)
    ctx["sitemap_in_robots"] = ctx["sitemap_url"] in declared
    yrs = [int(y) for y in re.findall(r"<lastmod>\s*(\d{4})", sm or "")]
    ctx["sitemap_lastmod_year"] = max(yrs) if yrs else 0
    ctx["llms_txt"] = bool((_get_text(urllib.parse.urljoin(base, "/llms.txt")) or "").strip())

    h = ctx.get("headers", {})
    ctx["hsts"] = "strict-transport-security" in h
    ctx["csp"] = "content-security-policy" in h
    ctx["nosniff"] = h.get("x-content-type-options", "").lower() == "nosniff"
    ctx["frame_guard"] = ("x-frame-options" in h or "frame-ancestors"
                          in h.get("content-security-policy", "").lower())
    ctx["x_robots_noindex"] = "noindex" in h.get("x-robots-tag", "").lower()
    ctx["x_robots_nosnippet"], ctx["x_robots_max_snippet"] = \
        _snippet_rules(h.get("x-robots-tag", ""))
    enc = h.get("content-encoding", "").lower()
    ctx["content_encoding"] = next((e for e in ("br", "zstd", "gzip", "deflate") if e in enc), "")
    # requests stops the clock once the response headers have arrived, which is
    # time-to-first-byte for the final hop, measured from wherever this runs.
    el = getattr(r, "elapsed", None)
    ctx["ttfb"] = el.total_seconds() if el is not None else None

    ctx["soft404"] = _soft_404(base)
    ctx["host_variants"] = _host_variants(base)

    _parse_html(ctx)
    ctx["favicon"] = _favicon(ctx.get("html", ""), base)
    _crawl_and_aggregate(ctx, base, max_extra=(50 if deep else 4),
                         use_sitemap=deep, deep=deep)
    return ctx


_SITEMAP_PATHS = ("/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml")


def _find_sitemap(base, declared):
    """(url, xml) for the first sitemap that loads, robots.txt's own list first.

    Only robots.txt and the three paths CMSs actually use are tried, and a hit
    must be real sitemap XML — a server that answers every path with its home
    page does not have a sitemap at /sitemap_index.xml.
    """
    for u in list(declared) + [urllib.parse.urljoin(base, p) for p in _SITEMAP_PATHS]:
        txt = _get_xml(u)
        if txt and re.search(r"<(?:urlset|sitemapindex)\b", txt, re.I):
            return u, txt
    return None, None


def _get_xml(u):
    """_get_text, plus gzipped sitemaps (.xml.gz), which arrive as raw bytes."""
    if not u.lower().split("?")[0].endswith(".gz"):
        return _get_text(u)
    try:
        r = requests.get(u, headers={"User-Agent": UA}, timeout=TIMEOUT)
        return gzip.decompress(r.content).decode("utf-8", "replace") \
            if r.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return None


def _soft_404(base):
    """What a URL that cannot exist returns: {"status", "to_home"}, or None."""
    probe = urllib.parse.urljoin(base, "/sageo-missing-page-" + os.urandom(4).hex())
    try:
        r = requests.get(probe, headers={"User-Agent": UA}, timeout=8,
                         allow_redirects=True, stream=True)
        r.close()
    except Exception:  # noqa: BLE001
        return None
    return {"status": r.status_code,
            "to_home": bool(r.history) and _canon(r.url) == _canon(base)}


def _host_variants(final):
    """[(url, outcome)] for the www/non-www twin and the http:// version.

    outcome is "redirects" (lands on the final host and scheme), "duplicate"
    (loads on its own, so the site exists twice) or "unreachable".
    """
    p = urllib.parse.urlsplit(final)
    host, scheme = p.netloc.lower(), p.scheme.lower()
    twin = host[4:] if host.startswith("www.") else "www." + host
    tries = [urllib.parse.urlunsplit((scheme, twin, "/", "", ""))]
    if scheme == "https":
        tries.append(urllib.parse.urlunsplit(("http", host, "/", "", "")))
    out = []
    for u in tries:
        try:
            r = requests.get(u, headers={"User-Agent": UA}, timeout=8,
                             allow_redirects=True, stream=True)
            r.close()
        except Exception:  # noqa: BLE001
            out.append((u, "unreachable"))
            continue
        land = urllib.parse.urlsplit(r.url)
        if land.netloc.lower() == host and land.scheme.lower() == scheme:
            out.append((u, "redirects"))
        elif r.status_code >= 400:
            out.append((u, "unreachable"))
        else:
            out.append((u, "duplicate"))
    return out


def _favicon(html, base):
    """"declared" (a <link rel=icon>), "default" (/favicon.ico loads) or ""."""
    for tag in re.findall(r"<link\b[^>]*>", html or "", re.I):
        if re.search(r'rel=["\']?[^"\'>]*\bicon\b', tag, re.I):
            return "declared"
    st = _probe(urllib.parse.urljoin(base, "/favicon.ico"))
    return "default" if st and st[0] == 200 else ""


def _schema_types(html):
    types = set()
    for b in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]*?)</script>',
                        html or "", re.I):
        try:
            for t in _types(json.loads(b.strip())):
                types.add(t)
        except Exception:  # noqa: BLE001
            pass
    return types


def _outbound(anchors, url):
    """Credible citations, social profiles and undisclosed paid links on one page."""
    host = urllib.parse.urlparse(url).netloc.lower() if url else ""
    credible = paid = 0
    socials = set()
    for a in anchors:
        m = re.search(r'href=["\']([^"\']+)["\']', a, re.I)
        if not m:
            continue
        href = m.group(1)
        if not href.lower().startswith(("http://", "https://")):
            continue
        h = urllib.parse.urlparse(href).netloc.lower()
        if not h or h == host or (host and h.endswith("." + host)):
            continue
        rm = re.search(r'rel=["\']([^"\']*)["\']', a, re.I)
        rel = rm.group(1).lower() if rm else ""
        if h.endswith(_CREDIBLE_TLDS) or any(c in h for c in _CREDIBLE_HOSTS):
            credible += 1
        for s in _SOCIAL_HOSTS:
            if h == s or h.endswith("." + s):
                socials.add(s)
        if any(k in href.lower() for k in _AFFILIATE_HINTS) and \
                not any(r in rel for r in ("sponsored", "nofollow", "ugc")):
            paid += 1
    return credible, paid, socials


def _collect_keys(o, out):
    if isinstance(o, dict):
        for k, v in o.items():
            out.add(k)
            _collect_keys(v, out)
    elif isinstance(o, list):
        for x in o:
            _collect_keys(x, out)


def _product_fields(html):
    """(has_product, {every property present under a Product node}).

    Shopping surfaces and AI product answers read these fields directly, so
    which ones exist is the whole story.
    """
    found, has = set(), False
    for b in re.findall(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]*?)</script>',
            html or "", re.I):
        try:
            data = json.loads(b.strip())
        except Exception:  # noqa: BLE001
            continue
        stack = [data]
        while stack:
            o = stack.pop()
            if isinstance(o, list):
                stack.extend(o)
                continue
            if not isinstance(o, dict):
                continue
            t = o.get("@type")
            ts = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
            if any(x in ("Product", "ProductGroup") for x in ts):
                has = True
                _collect_keys(o, found)
            stack.extend(v for v in o.values() if isinstance(v, (dict, list)))
    return has, found


def _named_things(html):
    """Names of the Products, Services and Offers a page marks up in JSON-LD.

    This is the site telling us, in its own words, what it sells — a far better
    keyword seed than anything we could infer from prose.
    """
    out, want = [], ("Product", "ProductGroup", "Service", "Offer", "Course", "Event",
                     "MenuItem", "SoftwareApplication")
    for b in re.findall(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]*?)</script>',
            html or "", re.I):
        try:
            data = json.loads(b.strip())
        except Exception:  # noqa: BLE001
            continue
        stack = [data]
        while stack:
            o = stack.pop()
            if isinstance(o, list):
                stack.extend(o)
                continue
            if not isinstance(o, dict):
                continue
            t = o.get("@type")
            ts = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
            n = o.get("name")
            if any(x in want for x in ts) and isinstance(n, str) and 2 < len(n) < 90:
                out.append(n.strip())
            stack.extend(v for v in o.values() if isinstance(v, (dict, list)))
    return out


def _headings(html, level="h1"):
    """Visible text of the given heading level."""
    out = []
    for m in re.findall(r"<%s\b[^>]*>([\s\S]{0,300}?)</%s>" % (level, level), html or "", re.I):
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m)).strip()
        if 2 < len(t) < 120:
            out.append(t)
    return out


def _rating(html):
    """AggregateRating values, so review score/volume can be graded from schema."""
    v = re.search(r'"ratingValue"\s*:\s*"?([\d.]+)', html or "", re.I)
    if not v:
        return None
    c = re.search(r'"(?:reviewCount|ratingCount)"\s*:\s*"?(\d+)', html or "", re.I)
    try:
        return {"value": float(v.group(1)), "count": int(c.group(1)) if c else None}
    except ValueError:
        return None


# A phone number in prose: grouped digits with separators, never touching other
# digits or dots, so version strings (3.13.0) and ISO dates (2025-10-07) don't count.
_PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[\s.\-]?)?(?:\(\d{2,5}\)[\s.\-]?|\d{2,5}[\s.\-])"
                    r"\d{3,5}(?:[\s.\-]?\d{3,4})?(?![\w.])")
_DATE = re.compile(r"^(?:19|20)\d\d[\s./\-]\d{1,2}(?:[\s./\-]\d{1,2})?$")


def _phones(text, html=""):
    """Normalised phone numbers (last 10 digits) for cross-page NAP consistency.

    tel: links and schema "telephone" values are what the site says its number
    is; the text pattern only adds numbers written out in prose.
    """
    out = set()
    found = re.findall(r'href=["\']tel:([^"\']+)', html or "", re.I)
    found += re.findall(r'"telephone"\s*:\s*"([^"]+)"', html or "", re.I)
    found += [m for m in _PHONE.findall(text or "") if not _DATE.match(m.strip())]
    for m in found:
        d = re.sub(r"\D", "", m)
        if 9 <= len(d) <= 15:
            out.add(d[-10:])
    return out


# schema.org's LocalBusiness subtypes that sites actually use. Anything ending in
# one of _LOCAL_SUFFIXES counts too (ShoeStore, HVACBusiness, MedicalClinic ...).
_LOCAL_TYPES = {
    "LocalBusiness", "AnimalShelter", "AutoRepair", "AutoDealer", "ChildCare", "Dentist",
    "DryCleaningOrLaundry", "Electrician", "EmergencyService", "EmploymentAgency",
    "FoodEstablishment", "Bakery", "BarOrPub", "Brewery", "CafeOrCoffeeShop", "Winery",
    "GeneralContractor", "GovernmentOffice", "HairSalon", "BeautySalon", "NailSalon",
    "DaySpa", "HealthClub", "HousePainter", "Hotel", "Motel", "Hostel", "BedAndBreakfast",
    "Resort", "InsuranceAgency", "Locksmith", "MovingCompany", "Notary", "Attorney",
    "LegalService", "Library", "Optician", "Pharmacy", "Physician", "Plumber",
    "RealEstateAgent", "RecyclingCenter", "RoofingContractor", "SelfStorage",
    "ShoppingCenter", "SportsActivityLocation", "TouristInformationCenter", "TravelAgency",
    "VeterinaryCare", "AccountingService", "FinancialService", "ProfessionalService",
    "MedicalClinic", "Restaurant", "Store", "LodgingBusiness",
}
_LOCAL_SUFFIXES = ("Store", "Restaurant", "Business", "Clinic", "Contractor", "Salon")
_NOT_LOCAL = {"OnlineBusiness", "OnlineStore", "Service"}


def is_local_type(t):
    return t not in _NOT_LOCAL and (t in _LOCAL_TYPES or t.endswith(_LOCAL_SUFFIXES))


def _addresses(nodes):
    """PostalAddress objects anywhere in the page's JSON-LD."""
    out = []
    for o in nodes:
        if "PostalAddress" in _ntypes(o):
            out.append({k: o.get(k) for k in ("streetAddress", "addressLocality",
                                              "addressRegion", "postalCode", "addressCountry")
                        if o.get(k)})
    return out


def _newest_year(html, text):
    """Newest *dated* signal - schema dates, <time>, or "updated ... 2026" in text.

    Bare years are ignored on purpose so a footer copyright cannot fake freshness.
    """
    now = datetime.date.today().year
    ys = [int(y) for y in re.findall(
        r'"date(?:Modified|Published)"\s*:\s*"?(\d{4})', html or "", re.I)]
    ys += [int(y) for y in re.findall(r'<time[^>]+datetime=["\'](\d{4})', html or "", re.I)]
    ys += [int(y) for y in re.findall(
        r"(?:updated|published|posted|last\s+modified|revised)[^.<>]{0,40}?(20\d\d)",
        text or "", re.I)]
    ys = [y for y in ys if 2000 <= y <= now]
    return max(ys) if ys else 0


def _answer_first(html):
    """True when a short, self-contained paragraph directly follows the H1."""
    m = re.search(r"<h1[\s\S]*?</h1>([\s\S]{0,1200})", html or "", re.I)
    if not m:
        return False
    pm = re.search(r"<p[^>]*>([\s\S]{0,1500}?)</p>", m.group(1), re.I)
    if not pm:
        return False
    return 15 <= len(re.sub(r"<[^>]+>", " ", pm.group(1)).split()) <= 120


def _forms_labelled(html):
    """Every visible form control has a <label> or an accessible name."""
    fields = [i for i in re.findall(r"<(?:input|select|textarea)\b[^>]*>", html or "", re.I)
              if not re.search(r'type=["\'](?:hidden|submit|button|image|reset)', i, re.I)]
    if not fields:
        return True
    named = sum(1 for i in fields
                if re.search(r"\b(?:aria-label|aria-labelledby|title)=", i, re.I))
    return named + len(re.findall(r"<label[\s>]", html or "", re.I)) >= len(fields)


# Link text that tells a reader (or a model) nothing about the target page.
_GENERIC_ANCHORS = {
    "click here", "here", "read more", "more", "learn more", "this", "link",
    "this page", "this link", "continue", "continue reading", "details",
    "see more", "find out more", "go", "info", "more info", "view", "open",
}


def _canon(u):
    """A URL's identity in the link graph: no fragment, no www, no trailing slash."""
    try:
        p = urllib.parse.urlsplit((u or "").split("#")[0])
    except ValueError:
        return (u or "").split("#")[0]
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/{2,}", "/", p.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    return urllib.parse.urlunsplit((p.scheme.lower(), host, path or "/", p.query, ""))


def _hreflang_alts(html, url=""):
    """[(lang, absolute href)] declared by <link rel="alternate" hreflang="..">."""
    out = []
    for tag in re.findall(r"<link\b[^>]*>", html or "", re.I):
        if not re.search(r'rel=["\']?alternate', tag, re.I):
            continue
        lm = re.search(r'hreflang=["\']([^"\']+)["\']', tag, re.I)
        hm = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
        if lm and hm:
            out.append((lm.group(1).strip().lower(),
                        urllib.parse.urljoin(url or "", hm.group(1).strip())))
    return out


def _meta_noindex(html):
    """A robots/googlebot meta tag that says noindex, whatever the attribute order."""
    for tag in re.findall(r"<meta\b[^>]*>", html or "", re.I):
        if re.search(r'name=["\']?(?:robots|googlebot)\b', tag, re.I) and \
                re.search(r'content=["\'][^"\']*noindex', tag, re.I):
            return True
    return False


def _canonicals(html, url=""):
    """Absolute hrefs of every <link rel="canonical"> on the page."""
    out = []
    for tag in re.findall(r"<link\b[^>]*>", html or "", re.I):
        if re.search(r'rel=["\']?canonical\b', tag, re.I):
            hm = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
            if hm:
                out.append(urllib.parse.urljoin(url or "", hm.group(1).strip()))
    return out


def _meta_props(html):
    """The property/name of every <meta> tag (og:title, twitter:card, ...)."""
    out = set()
    for tag in re.findall(r"<meta\b[^>]*>", html or "", re.I):
        m = re.search(r'(?:property|name)=["\']([^"\']+)["\']', tag, re.I)
        if m:
            out.add(m.group(1).strip().lower())
    return out


def _heading_skips(html):
    """True when the outline jumps down more than one level (H1 straight to H3)."""
    levels = [int(x) for x in re.findall(r"<h([1-6])[\s>]", html or "", re.I)]
    return any(b > a + 1 for a, b in zip(levels, levels[1:]))


def _mixed(html, url):
    """(active, passive) http:// subresources on an https:// page.

    Browsers block active mixed content (scripts, stylesheets, frames) outright;
    passive content (images, media) is upgraded or flagged as not secure.
    """
    if not (url or "").lower().startswith("https://"):
        return 0, 0
    active = len(re.findall(r'<(?:script|iframe)\b[^>]*\bsrc=["\']http://', html, re.I))
    active += sum(1 for t in re.findall(r"<link\b[^>]*>", html, re.I)
                  if re.search(r'rel=["\']?stylesheet', t, re.I)
                  and re.search(r'href=["\']http://', t, re.I))
    passive = len(re.findall(r'<(?:img|video|audio|source)\b[^>]*\bsrc=["\']http://',
                             html, re.I))
    return active, passive


# --- answer-engine signals ----------------------------------------------------- #
def _jsonld(html):
    """(every typed JSON-LD node on the page, blocks that failed to parse, blocks)."""
    nodes, errors = [], 0
    blocks = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]*?)</script>',
        html or "", re.I)
    for b in blocks:
        try:
            stack = [json.loads(b.strip())]
        except Exception:  # noqa: BLE001
            errors += 1
            continue
        while stack:
            o = stack.pop()
            if isinstance(o, list):
                stack.extend(o)
                continue
            if not isinstance(o, dict):
                continue
            if o.get("@type"):
                nodes.append(o)
            stack.extend(v for v in o.values() if isinstance(v, (dict, list)))
    return nodes, errors, len(blocks)


def _ntypes(node):
    t = node.get("@type")
    return [t] if isinstance(t, str) else [x for x in (t or []) if isinstance(x, str)]


def _first(v):
    return v[0] if isinstance(v, list) and v else v


_ARTICLE_TYPES = ("Article", "BlogPosting", "NewsArticle", "TechArticle", "Report")
_ORG_HINTS = ("Organization", "Business", "Corporation", "LocalBusiness", "Store",
              "Restaurant", "Dentist", "Physician", "ProfessionalService", "NGO")


def _is_org(ts):
    return any(t.endswith(_ORG_HINTS) for t in ts)


def _schema_problems(nodes):
    """The properties Google's rich-result rules require, missing per node."""
    out = []
    for o in nodes:
        ts = _ntypes(o)
        if "FAQPage" in ts:
            qs = o.get("mainEntity")
            qs = qs if isinstance(qs, list) else [qs] if qs else []
            if not qs:
                out.append("FAQPage with no questions")
            for q in qs:
                a = _first(q.get("acceptedAnswer")) if isinstance(q, dict) else None
                if not isinstance(q, dict) or not q.get("name"):
                    out.append("FAQ Question with no name")
                elif not (isinstance(a, dict) and a.get("text")):
                    out.append("FAQ Question with no acceptedAnswer text")
        if "QAPage" in ts:
            q = _first(o.get("mainEntity"))
            if not (isinstance(q, dict) and (q.get("acceptedAnswer") or q.get("suggestedAnswer"))):
                out.append("QAPage question with no answer")
        if any(t in _ARTICLE_TYPES for t in ts) and not o.get("headline"):
            out.append(ts[0] + " with no headline")
        if "BreadcrumbList" in ts:
            items = o.get("itemListElement")
            items = items if isinstance(items, list) else [items] if items else []
            if not items:
                out.append("BreadcrumbList with no items")
            elif any(isinstance(i, dict) and "position" not in i for i in items):
                out.append("breadcrumb item with no position")
        if any(t in ("Product", "ProductGroup") for t in ts):
            if not o.get("name"):
                out.append("Product with no name")
            if not any(o.get(k) for k in ("offers", "review", "aggregateRating")):
                out.append("Product with no offers, review or rating (Google needs one)")
        if "VideoObject" in ts:
            miss = [k for k in ("name", "thumbnailUrl", "uploadDate") if not o.get(k)]
            if miss:
                out.append("VideoObject missing " + ", ".join(miss))
        if "HowTo" in ts and not o.get("step"):
            out.append("HowTo with no steps")
        if "Event" in ts:
            miss = [k for k in ("name", "startDate", "location") if not o.get(k)]
            if miss:
                out.append("Event missing " + ", ".join(miss))
        if "Recipe" in ts:
            miss = [k for k in ("name", "image") if not o.get(k)]
            if miss:
                out.append("Recipe missing " + ", ".join(miss))
        if _is_org(ts) and not o.get("name"):
            out.append(ts[0] + " with no name")
        if "LocalBusiness" in ts and not o.get("address"):
            out.append("LocalBusiness with no address")
    return list(dict.fromkeys(out))


def _snippet_rules(directives):
    """(nosnippet, max-snippet characters or None) from robots meta/header text."""
    d = (directives or "").lower()
    m = re.search(r"max-snippet\s*:\s*(-?\d+)", d)
    limit = int(m.group(1)) if m else None
    return "nosnippet" in d, (None if limit is None or limit < 0 else limit)


def _robots_meta(html):
    """Every directive in the page's robots/googlebot meta tags, joined."""
    out = []
    for tag in re.findall(r"<meta\b[^>]*>", html or "", re.I):
        if re.search(r'name=["\']?(?:robots|googlebot)\b', tag, re.I):
            m = re.search(r'content=["\']([^"\']*)["\']', tag, re.I)
            if m:
                out.append(m.group(1))
    return ",".join(out)


def _text(fragment):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment or "")).strip()


def _question_answers(html):
    """(question headings, how many are followed straight away by a snippet-length
    answer: a 20-80 word paragraph, or a list)."""
    qs = ok = 0
    for m in re.finditer(r"<h([2-4])\b[^>]*>([\s\S]{0,300}?)</h\1>", html or "", re.I):
        if not _text(m.group(2)).endswith("?"):
            continue
        qs += 1
        nxt = re.search(r"<(p|ul|ol)\b[^>]*>([\s\S]{0,4000}?)</\1>",
                        html[m.end():m.end() + 4000], re.I)
        if not nxt:
            continue
        if nxt.group(1).lower() in ("ul", "ol") or 20 <= len(_text(nxt.group(2)).split()) <= 80:
            ok += 1
    return qs, ok


def _content_lists(html):
    """Lists of 3+ items in the page body, with navigation, header and footer removed."""
    body = re.sub(r"<(nav|header|footer)\b[\s\S]*?</\1>", " ", html or "", flags=re.I)
    return sum(1 for m in re.findall(r"<(?:ol|ul)\b[^>]*>([\s\S]*?)</(?:ol|ul)>", body, re.I)
               if len(re.findall(r"<li[\s>]", m, re.I)) >= 3)


def _syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(1, n)


def _readability(html):
    """(sentences, words, syllables) over the page's paragraphs, for Flesch reading ease."""
    text = " ".join(_text(p) for p in re.findall(r"<p\b[^>]*>([\s\S]*?)</p>", html or "", re.I))
    words = re.findall(r"[A-Za-z][A-Za-z'\-]*", text)
    if not words:
        return 0, 0, 0
    sentences = max(1, len(re.findall(r"[.!?]+(?:\s|$)", text)))
    return sentences, len(words), sum(_syllables(w) for w in words)


_ARTICLE_URL = re.compile(r"/(?:blog|news|articles?|posts?|insights|guides?|stories)/"
                          r"|/(?:19|20)\d\d/\d\d/", re.I)
# QAPage is for one question with user answers. Forum threads and community hubs
# are DiscussionForumPosting territory, so /forum and /community don't count.
_QA_URL = re.compile(r"/(?:questions?|answers?)/[^/?#]+", re.I)
_AUTHOR_LINK = re.compile(r'href=["\'][^"\']*/(?:authors?|team|people|our-team|contributors?)/',
                          re.I)
# What makes a page an article is a publication date; <article> alone is just a
# layout element plenty of static pages use.
_PUBLISHED = re.compile(r'<time[^>]+datetime=|"datepublished"|article:published_time', re.I)


def _rel_author(html):
    """A rel=author link to a real author page (not the site-wide humans.txt)."""
    for tag in re.findall(r"<(?:a|link)\b[^>]*>", html or "", re.I):
        if re.search(r'rel=["\']?author\b', tag, re.I):
            hm = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
            if hm and not hm.group(1).lower().endswith("humans.txt"):
                return True
    return False


def _answer_signals(html, url, low, types):
    """What an answer engine looks at on one page: snippet permissions, answer
    shape, entity and authorship markup, and what kind of page it is."""
    nodes, errors, blocks = _jsonld(html)
    nosnip, max_snip = _snippet_rules(_robots_meta(html))
    qs, concise = _question_answers(html)
    sent, words, syl = _readability(html)
    org, art, same, local = set(), [], set(), set()
    for o in nodes:
        ts = _ntypes(o)
        if _is_org(ts):
            org |= set(o)
        if any(is_local_type(t) for t in ts):
            local |= set(o)
            if isinstance(o.get("name"), str):
                local.add("name=" + o["name"].strip()[:80])
        if any(t in _ARTICLE_TYPES for t in ts):
            art.append(set(o))
        sa = o.get("sameAs")
        for s in (sa if isinstance(sa, list) else [sa]):
            if isinstance(s, str) and s.startswith("http"):
                same.add(s.strip())
    h2 = len(re.findall(r"<h2[\s>]", low))
    jumps = len(set(re.findall(r'href=["\']#([a-z0-9][\w\-]{1,60})["\']', low))
                - {"main", "content", "top", "skip", "main-content", "maincontent"})
    return {
        "nosnippet": nosnip,
        "max_snippet": max_snip,
        "data_nosnippet": len(re.findall(r"\bdata-nosnippet\b", low)),
        "q_count": qs,
        "q_concise": concise,
        "content_lists": _content_lists(html),
        "has_video": bool(re.search(r"<video[\s>]|<iframe[^>]+(?:youtube(?:-nocookie)?\.com/embed|"
                                    r"player\.vimeo\.com|fast\.wistia)", low)),
        "long_page": h2 >= 4 and len(_text(html).split()) >= 800,
        "jump_links": jumps,
        "article_page": bool(_ARTICLE_URL.search(url or "")
                             or any(t in _ARTICLE_TYPES for t in types)
                             or "article:published_time" in low
                             or (re.search(r"<article[\s>]", low) and _PUBLISHED.search(html))),
        "howto_page": bool(re.search(r"<h[1-3][^>]*>\s*how to\b", low)
                           or re.search(r"<h[2-4][^>]*>\s*step\s*\d", low)),
        "qa_page": bool(_QA_URL.search(url or "") or re.search(r"accepted answer|\bupvote", low)),
        "ld_nodes": len(nodes),
        "ld_errors": errors,
        "ld_blocks": blocks,
        "ld_problems": _schema_problems(nodes),
        "org_fields": org,
        "article_fields": art,
        "sameas_urls": same,
        "author_markup": any("author" in o for o in nodes) or "Person" in types
                         or _rel_author(html) or bool(_AUTHOR_LINK.search(html)),
        "byline": bool(re.search(r"written by|\bby\s+[A-Z][a-z]+\s+[A-Z][a-z]+|byline", html)),
        "read_sentences": sent,
        "read_words": words,
        "read_syllables": syl,
        "headings": [_text(h) for h in re.findall(r"<h[2-4]\b[^>]*>([\s\S]{0,300}?)</h[2-4]>",
                                                  html, re.I)],
        # local presence
        "local_fields": local,
        "postal": _addresses(nodes),
        "map_embed": bool(re.search(r"<iframe[^>]+(?:google\.[a-z.]+/maps|maps\.google\.|"
                                    r"/maps/embed)|(?:maps\.app\.goo\.gl|goo\.gl/maps|"
                                    r"google\.[a-z.]+/maps/(?:dir|place))", low)),
        "service_page": bool(re.search(r"/(?:services?|service-areas?|areas?(?:-we-serve)?|"
                                       r"locations?)/[^/?#]+", url or "", re.I)),
    }


def _page_signals(html, url=""):
    """Everything one page's HTML can tell us - no API keys involved."""
    html = html or ""
    low = html.lower()
    flat = low.replace(" ", "")
    types = _schema_types(html)
    qh = bool(re.search(r"<h[2-4][^>]*>[^<]*\?\s*</h[2-4]>", html, re.I))
    text = re.sub(r"<[^>]+>", " ",
                  re.sub(r"<(script|style)[\s\S]*?</\1>", " ", html, flags=re.I))
    imgs = re.findall(r"<img[^>]*>", html, re.I)
    anchors = re.findall(r"<a\b[^>]*>", html, re.I)
    srcs = " ".join(re.findall(r'\bsrc(?:set)?=["\']([^"\']+)["\']', " ".join(imgs), re.I))
    credible, paid, socials = _outbound(anchors, url)
    hm = re.search(r"<head[\s\S]*?</head>", html, re.I)
    head = hm.group(0) if hm else html[:5000]
    props = _meta_props(html)
    mixed_active, mixed_passive = _mixed(html, url)

    return dict(_answer_signals(html, url, low, types), **{
        "types": types,
        "img_total": len(imgs),
        "img_missing_alt": sum(1 for i in imgs if not re.search(r"\balt=", i, re.I)),
        "img_no_dims": sum(1 for i in imgs
                           if not (re.search(r"\bwidth=", i, re.I)
                                   and re.search(r"\bheight=", i, re.I))),
        "img_legacy": len(_LEGACY_IMG.findall(srcs)),
        "img_nextgen": len(_NEXTGEN_IMG.findall(srcs)) + len(re.findall(r"<picture[\s>]", low)),
        "faq_schema": "FAQPage" in types,
        "faq_visible": bool(re.search(r"frequently\s+asked\s+questions", low)) or qh,
        "q_headings": qh,
        "has_table": bool(re.search(r"<table[\s>]", low)),
        "tel_link": bool(re.search(r'href=["\']tel:', low)),
        "author": ("Person" in types) or bool(re.search(r"\bauthor\b|written by|byline", low)),
        "word_count": len(text.split()),
        # outbound link profile
        "credible_out": credible,
        "unmarked_paid": paid,
        "socials": socials,
        # analytics / conversion tags
        "ga4": bool(re.search(r"gtag/js\?id=G-|googletagmanager\.com/gtag|[\"']G-[A-Z0-9]{6,}[\"']", html)),
        "gtm": bool(re.search(r"googletagmanager\.com/gtm\.js|GTM-[A-Z0-9]{4,}", html)),
        "pixel": bool(re.search(r"connect\.facebook\.net|fbq\(|clarity\.ms|static\.hotjar", low)),
        "conversion": bool(re.search(
            r"gtag\(\s*[\"']event[\"']|dataLayer\.push|fbq\(\s*[\"']track[\"']", html)),
        # structured-data extras
        "speakable": "speakable" in low,
        "area_served": '"areaserved"' in flat,
        "review_schema": bool({"Review", "AggregateRating"} & types) or '"aggregaterating"' in flat,
        "rating": _rating(html),
        "geo_meta": bool(re.search(r'name=["\'](?:geo\.position|geo\.placename|icbm)["\']', low)),
        # trust, compliance, accessibility
        "privacy_link": bool(re.search(r'href=["\'][^"\']*(?:privacy|datenschutz|gdpr)', low)),
        "cookie_banner": bool(re.search(
            r"cookie[-_ ]?(?:consent|banner|notice)|cookiebot|onetrust", low)),
        "lang_attr": bool(re.search(r"<html[^>]+\blang=", html, re.I)),
        "skip_link": bool(re.search(r'href=["\']#(?:main|content|skip)', low)),
        "a11y_forms": _forms_labelled(html),
        # render-blocking resources in <head>
        "blocking": len(re.findall(
            r"<script(?![^>]*\b(?:async|defer))(?![^>]*ld\+json)[^>]*\bsrc=", head, re.I))
        + len(re.findall(r'<link[^>]+rel=["\']stylesheet["\']', head, re.I)),
        "answer_first": _answer_first(html),
        "product_schema": _product_fields(html)[0],
        "product_fields": _product_fields(html)[1],
        "shop_markers": bool(re.search(
            r"add[- ]to[- ]cart|/cart|/checkout|woocommerce|shopify|add to basket|"
            r'itemprop=["\']price["\']|data-product-id', low)),
        "phones": _phones(text, html),
        "text_low": re.sub(r"\s+", " ", text).lower()[:30000],
        "lang": ((re.search(r'<html[^>]+\blang=["\']?([a-zA-Z]{2,3}(?:-[a-zA-Z0-9]+)?)', html)
                  or [None, ""])[1]).lower(),
        "visible_year": _newest_year(html, text),
        "title": _tag(html, "title") or "",
        "meta_desc": _meta(html, "description") or "",
        "hreflang_alts": _hreflang_alts(html, url),
        "h1s": _headings(html, "h1"),
        "h1_count": len(re.findall(r"<h1[\s>]", low)),
        "heading_skip": _heading_skips(html),
        "offer_names": _named_things(html),
        # indexing, sharing and transport
        "noindex": _meta_noindex(html),
        "canonicals": _canonicals(html, url),
        "og_card": "og:title" in props and "og:image" in props,
        "mixed_active": mixed_active,
        "mixed_passive": mixed_passive,
    })


def _internal_links(html, base):
    host = urllib.parse.urlparse(base).netloc
    out, seen = [], set()
    for m in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>([\s\S]*?)</a>', html or "", re.I):
        href = m[0]
        anchor = re.sub(r"<[^>]+>", " ", m[1]).strip().lower()
        if not href or href[0] in "#?" or href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        full = urllib.parse.urljoin(base, href).split("#")[0]
        if urllib.parse.urlparse(full).netloc != host:
            continue
        if full.rstrip("/") == base.rstrip("/") or full in seen:
            continue
        seen.add(full)
        out.append((full, anchor))
    return out


def _priority_pages(links):
    kw = ("faq", "frequently", "contact", "about", "service", "pricing", "price",
          "location", "book", "appointment", "reviews", "products", "blog")
    pri, rest = [], []
    for full, anchor in links:
        blob = (full + " " + anchor).lower()
        (pri if any(k in blob for k in kw) else rest).append(full)
    ordered = []
    for u in pri + rest:
        if u not in ordered:
            ordered.append(u)
    return ordered


def _sitemap_urls(sitemap_url, base, cap=80, ctx=None):
    """(first `cap` same-host URLs the sitemap lists, how many it lists).

    With `ctx`, also records every listed URL (canonical form) and whether the
    whole sitemap was read — an index with more children than we fetch is not.
    """
    host = urllib.parse.urlparse(base).netloc
    try:
        txt = _get_xml(sitemap_url) if sitemap_url else None
        if not txt:
            return [], 0
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", txt, re.I)
        subs = [u for u in locs if u.lower().split("?")[0].endswith((".xml", ".xml.gz"))]
        complete = True
        if subs:                                    # sitemap index -> read a few child sitemaps
            locs, complete = [], len(subs) <= 8
            for su in subs[:8]:
                t2 = _get_xml(su)
                if t2:
                    locs += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", t2, re.I)
                else:
                    complete = False
        seen, allu = set(), []
        for u in locs:
            u = u.split("#")[0]
            if urllib.parse.urlparse(u).netloc != host or u in seen:
                continue
            seen.add(u)
            allu.append(u)
        if ctx is not None:
            ctx["sitemap_listed"] = {_canon(u) for u in allu}
            ctx["sitemap_complete"] = complete
        return allu[:cap], len(allu)
    except Exception:  # noqa: BLE001
        return [], 0


# Signals that are true for the site if they are true on any page we read...
_AGG_ANY = ("faq_schema", "faq_visible", "q_headings", "has_table", "tel_link",
            "speakable", "area_served", "review_schema", "ga4", "gtm", "pixel",
            "conversion", "privacy_link", "cookie_banner", "geo_meta", "skip_link",
            "answer_first")
# ...and the ones we total across pages.
_AGG_SUM = ("img_total", "img_missing_alt", "img_no_dims", "img_legacy",
            "img_nextgen", "credible_out", "unmarked_paid", "mixed_active",
            "mixed_passive")


def _probe(u):
    """(final status, redirect hops) for one URL, or None if it couldn't be reached."""
    try:
        r = requests.head(u, headers={"User-Agent": UA}, timeout=8,
                          allow_redirects=True)
        if r.status_code in (403, 405, 501):          # some servers refuse HEAD
            r = requests.get(u, headers={"User-Agent": UA}, timeout=8,
                             allow_redirects=True, stream=True)
            r.close()
    except Exception:  # noqa: BLE001
        return None                                   # transient - don't blame the site
    return r.status_code, len(r.history)


def _check_links(urls, limit=15):
    """Sample internal links for 4xx/5xx and multi-hop redirects (deep scan only)."""
    checked = broken = chains = 0
    for u in urls[:limit]:
        st = _probe(u)
        if st is None:
            continue
        checked += 1
        if st[0] >= 400:
            broken += 1
        elif st[1] > 1:
            chains += 1
    return checked, broken, chains


def _crawl_and_aggregate(ctx, base, max_extra=4, use_sitemap=False, deep=False):
    """Breadth-first crawl, then everything the page set can tell us together.

    The crawl is level-ordered so every URL we meet carries a real click depth,
    and we keep the whole link graph so inbound counts, orphans and anchor text
    are measured rather than inferred from the home page alone.
    """
    try:
        home = ctx.get("html", "") or ""
        cbase = _canon(base)
        home_links = _internal_links(home, base)
        ctx["internal_links"] = len(home_links)
        sm_urls, sm_total = _sitemap_urls(ctx.get("sitemap_url"), base, ctx=ctx) \
            if use_sitemap else ([], 0)

        pages = [(base, _page_signals(home, base))]
        depth = {cbase: 0}                       # canon url -> clicks from home
        graph = {cbase: [_canon(u) for u, _ in home_links]}
        anchors = list(home_links)               # (url, anchor text) everywhere
        seen_raw = {cbase: base}                 # canon url -> a fetchable form

        frontier = _priority_pages(home_links)
        for u, _ in home_links:
            depth.setdefault(_canon(u), 1)
            seen_raw.setdefault(_canon(u), u)
        if use_sitemap:                          # pages the sitemap claims exist
            frontier += [u for u in sm_urls if _canon(u) not in seen_raw]
            for u in sm_urls:
                seen_raw.setdefault(_canon(u), u)

        done, fetched = {cbase}, 0
        while frontier and fetched < max_extra:
            u = frontier.pop(0)
            cu = _canon(u)
            if cu in done:
                continue
            done.add(cu)
            fetched += 1
            h = _get_text(u)
            if not h:
                continue
            pages.append((u, _page_signals(h, u)))
            links = _internal_links(h, u)
            anchors += links
            graph[cu] = [_canon(t) for t, _ in links]
            d = depth.get(cu)
            for t, _ in links:
                ct = _canon(t)
                seen_raw.setdefault(ct, t)
                if d is not None and depth.get(ct, 10 ** 6) > d + 1:
                    depth[ct] = d + 1
                if ct not in done:
                    frontier.append(t)
        # Ran out of pages, not out of budget: depth is then final, not a floor.
        ctx["crawl_complete"] = not [u for u in frontier if _canon(u) not in done]

        sigs = [s for _, s in pages]
        urls = [u for u, _ in pages]
        for k in _AGG_ANY:
            ctx[k] = any(s[k] for s in sigs)
        for k in _AGG_SUM:
            ctx[k + "_all"] = sum(s[k] for s in sigs)

        types_all, socials = set(), set()
        for s in sigs:
            types_all |= s["types"]
            socials |= s["socials"]

        ctx["pages_crawled"] = len(pages)
        ctx["pages_total"] = max(sm_total, len(seen_raw), len(pages))
        ctx["page_urls"] = urls
        ctx["page_titles"] = [s["title"] for s in sigs]
        ctx["page_h1s"] = [h for s in sigs for h in s["h1s"]]
        ctx["offer_names"] = [n for s in sigs for n in s["offer_names"]]
        ctx["schema_types_all"] = sorted(types_all)
        ctx["socials"] = sorted(socials)
        ctx["faq_found"] = ctx["faq_schema"] or ctx["faq_visible"]
        ctx["author_signal"] = any(s["author"] for s in sigs)
        ctx["rating"] = next((s["rating"] for s in sigs if s["rating"]), None)
        pf = set()
        for s in sigs:
            pf |= s["product_fields"]
        ctx["product_fields"] = sorted(pf)
        ctx["product_schema"] = any(s["product_schema"] for s in sigs)
        ctx["is_shop"] = ctx["product_schema"] or any(s["shop_markers"] for s in sigs)
        ctx["fresh_year"] = max(s["visible_year"] for s in sigs)
        ctx["blocking_max"] = max(s["blocking"] for s in sigs)
        # accessibility basics must hold on *every* page, not just one
        ctx["lang_attr"] = all(s["lang_attr"] for s in sigs)
        ctx["a11y_forms"] = all(s["a11y_forms"] for s in sigs)

        wcs = [s["word_count"] for s in sigs]
        ctx["max_word_count"] = max(wcs)
        ctx["min_word_count"] = min(wcs)
        ctx["avg_word_count"] = round(sum(wcs) / len(wcs))
        ctx["thin_pages"] = sum(1 for w in wcs if w < 300)

        # heading outline, social cards and mixed content, page by page
        ctx["h1_missing_pages"] = sum(1 for s in sigs if s["h1_count"] == 0)
        ctx["h1_multi_pages"] = sum(1 for s in sigs if s["h1_count"] > 1)
        ctx["heading_skip_pages"] = sum(1 for s in sigs if s["heading_skip"])
        ctx["og_missing_pages"] = sum(1 for s in sigs if not s["og_card"])
        ctx["mixed_pages"] = sum(1 for s in sigs if s["mixed_active"] or s["mixed_passive"])

        # noindex, and the sitemap URLs that contradict it
        listed = {_canon(u) for u in sm_urls}
        ctx["noindex_urls"] = [u for u, s in pages if s["noindex"]]
        ctx["noindex_in_sitemap"] = [u for u in ctx["noindex_urls"] if _canon(u) in listed]

        _aggregate_canonicals(ctx, pages, deep)
        _aggregate_answers(ctx, pages)
        _aggregate_local(ctx, pages)

        _aggregate_graph(ctx, base, pages, depth, graph, anchors,
                         seen_raw, sm_urls, sm_total, deep)

        # phone-number (NAP) consistency across the pages we actually read
        cnt = Counter(ph for s in sigs for ph in s["phones"])
        with_phone = sum(1 for s in sigs if s["phones"])
        ctx["phone_pages"] = with_phone
        ctx["phone_variants"] = len(cnt)
        ctx["phone_dominant"] = (cnt.most_common(1)[0][1] / with_phone) if with_phone else 0.0

        # URL shape, measured over every URL we know about
        pool = list(seen_raw.values())[:120]
        if pool:
            ctx["url_query_frac"] = sum(1 for u in pool if "?" in u) / len(pool)
            ctx["url_long_frac"] = sum(
                1 for u in pool if len(urllib.parse.urlparse(u).path) > 80) / len(pool)

        if deep:
            others = [r for c, r in seen_raw.items() if c != cbase]
            if others:
                ctx["links_checked"], ctx["broken_links"], ctx["redirect_chains"] = \
                    _check_links(others)
            if sm_urls:
                _probe_sitemap(ctx, sm_urls)
    except Exception:  # noqa: BLE001
        ctx.setdefault("pages_crawled", 1)


def _aggregate_answers(ctx, pages):
    """Answer-engine signals rolled up across the page set."""
    sigs = [s for _, s in pages]
    ctx["nosnippet_urls"] = [u for u, s in pages if s["nosnippet"]]
    limits = [s["max_snippet"] for s in sigs if s["max_snippet"] is not None]
    ctx["max_snippet_min"] = min(limits) if limits else None
    ctx["data_nosnippet_all"] = sum(s["data_nosnippet"] for s in sigs)
    ctx["q_count_all"] = sum(s["q_count"] for s in sigs)
    ctx["q_concise_all"] = sum(s["q_concise"] for s in sigs)
    ctx["list_pages"] = sum(1 for s in sigs if s["content_lists"])
    ctx["video_pages"] = sum(1 for s in sigs if s["has_video"])
    ctx["long_pages"] = sum(1 for s in sigs if s["long_page"])
    ctx["long_pages_toc"] = sum(1 for s in sigs if s["long_page"] and s["jump_links"] >= 3)
    ctx["article_pages"] = sum(1 for s in sigs if s["article_page"])
    ctx["howto_pages"] = sum(1 for s in sigs if s["howto_page"])
    ctx["qa_pages"] = sum(1 for s in sigs if s["qa_page"])
    ctx["ld_blocks_all"] = sum(s["ld_blocks"] for s in sigs)
    ctx["ld_errors_all"] = sum(s["ld_errors"] for s in sigs)
    ctx["ld_problems"] = [(u, p) for u, s in pages for p in s["ld_problems"]]
    of = set()
    for s in sigs:
        of |= s["org_fields"]
    ctx["org_fields"] = sorted(of)
    ctx["article_nodes"] = [f for s in sigs for f in s["article_fields"]]
    sa = set()
    for s in sigs:
        sa |= s["sameas_urls"]
    ctx["sameas_urls"] = sorted(sa)
    ctx["author_markup"] = any(s["author_markup"] for s in sigs)
    ctx["byline"] = any(s["byline"] for s in sigs)
    ctx["read_totals"] = tuple(sum(s[k] for s in sigs)
                               for k in ("read_sentences", "read_words", "read_syllables"))
    ctx["site_headings"] = [h for s in sigs for h in s["headings"]][:2000]
    ctx["answer_page_urls"] = [u for u, s in pages
                               if s["q_headings"] or s["faq_schema"] or s["faq_visible"]]


def _aggregate_local(ctx, pages):
    """Local-business signals across the page set: NAP, addresses, maps, pages."""
    sigs = [s for _, s in pages]
    ctx["site_phones"] = sorted({p for s in sigs for p in s["phones"]})
    ctx["page_texts"] = [(u, s["text_low"]) for u, s in pages]
    ctx["map_pages"] = [u for u, s in pages if s["map_embed"]]
    ctx["service_pages"] = [u for u, s in pages if s["service_page"]]
    ctx["postal_addresses"] = [a for s in sigs for a in s["postal"]]
    lf = set()
    for s in sigs:
        lf |= s["local_fields"]
    ctx["local_name"] = next((f[5:] for f in sorted(lf) if f.startswith("name=")), None)
    ctx["local_fields"] = sorted(f for f in lf if not f.startswith("name="))


def _aggregate_canonicals(ctx, pages, deep):
    """Missing and conflicting canonicals, and whether the ones that point
    elsewhere point at a live page (deep scan: their targets are fetched)."""
    ctx["canon_missing"] = sum(1 for _, s in pages if not s["canonicals"])
    ctx["canon_conflict"] = sum(1 for _, s in pages
                                if len({_canon(c) for c in s["canonicals"]}) > 1)
    away = []
    for u, s in pages:
        for c in s["canonicals"][:1]:
            if _canon(c) != _canon(u) and c not in away:
                away.append(c)
    ctx["canon_away"] = len(away)
    if deep and away:
        res = [(c, _probe(c)) for c in away[:10]]
        res = [(c, st) for c, st in res if st]
        ctx["canon_probed"] = len(res)
        ctx["canon_broken"] = [c for c, st in res if st[0] >= 400]
        ctx["canon_redirect"] = [c for c, st in res if st[0] < 400 and st[1]]


def _probe_sitemap(ctx, sm_urls, limit=15):
    """Fetch a sample of what the sitemap lists: it should be live, final URLs."""
    sample = sm_urls[:limit]
    res = [(u, _probe(u)) for u in sample]
    res = [(u, st) for u, st in res if st]
    ctx["sitemap_sample"] = sample
    ctx["sitemap_probed"] = len(res)
    ctx["sitemap_broken"] = [u for u, st in res if st[0] >= 400]
    ctx["sitemap_redirects"] = [u for u, st in res if st[0] < 400 and st[1]]


def _aggregate_graph(ctx, base, pages, depth, graph, anchors, seen_raw,
                     sm_urls, sm_total, deep):
    """Link graph, click depth, duplicate titles/meta and hreflang return tags."""
    cbase = _canon(base)
    crawled = {_canon(u) for u, _ in pages}

    # --- inbound links -------------------------------------------------- #
    inbound = Counter()
    for src_u, targets in graph.items():
        for t in set(targets):
            if t != src_u:
                inbound[t] += 1
    ctx["urls_known"] = len(seen_raw)
    others = [c for c in crawled if c != cbase]
    ctx["thin_inbound"] = sum(1 for c in others if inbound.get(c, 0) < 2)
    ctx["avg_outlinks"] = (round(sum(len(set(v)) for v in graph.values()) / len(graph))
                           if graph else 0)

    # --- click depth ----------------------------------------------------- #
    known_depths = [d for d in depth.values() if d is not None]
    ctx["max_depth"] = max(known_depths) if known_depths else 0
    ctx["deep_page_count"] = sum(1 for d in known_depths if d >= 4)
    ctx["depth_scope"] = len(known_depths)
    # Depth is only a fair verdict once the crawl either exhausted the site or
    # followed links well past the first level; a 4-page sample only sees depth 1.
    ctx["depth_measured"] = bool(ctx.get("crawl_complete") or len(pages) > 5)

    # --- orphan pages ----------------------------------------------------- #
    # An inbound link proves a page is not an orphan, so negatives are always
    # sound. Calling a page an orphan needs every page that could link it read,
    # which is why full coverage is reported separately.
    if sm_urls:
        cand = [seen_raw.get(_canon(u), u) for u in sm_urls
                if _canon(u) != cbase and inbound.get(_canon(u), 0) == 0]
        ctx["orphan_candidates"] = cand
        ctx["orphan_checked"] = len(sm_urls)
        ctx["orphan_full_coverage"] = 0 < sm_total <= len(pages)

    # --- internal anchor text --------------------------------------------- #
    texts = [(a or "").strip().lower().rstrip(" .!:>\u2192") for _, a in anchors]
    ctx["anchor_total"] = len(texts)
    ctx["anchor_generic"] = sum(1 for a in texts if a in _GENERIC_ANCHORS)
    ctx["anchor_empty"] = sum(1 for a in texts if not a)

    # --- duplicate / missing titles and descriptions ----------------------- #
    def _dupes(vals):
        c = Counter(v.strip().lower() for v in vals if v and v.strip())
        return sum(k for k in c.values() if k > 1)

    titles = [s["title"] for _, s in pages]
    metas = [s["meta_desc"] for _, s in pages]
    ctx["dup_title_pages"] = _dupes(titles)
    ctx["dup_meta_pages"] = _dupes(metas)
    ctx["missing_titles"] = sum(1 for t in titles if not (t or "").strip())
    ctx["missing_metas"] = sum(1 for m in metas if not (m or "").strip())
    ctx["title_len_bad"] = sum(1 for t in titles if t and not 15 <= len(t.strip()) <= 65)
    ctx["meta_len_bad"] = sum(1 for m in metas if m and not 70 <= len(m.strip()) <= 165)

    # --- hreflang, including return tags ----------------------------------- #
    alts = {}
    for u, s in pages:
        if s["hreflang_alts"]:
            alts[_canon(u)] = {l: _canon(h) for l, h in s["hreflang_alts"]}
    ctx["hreflang_pages"] = len(alts)
    ctx["hreflang_langs"] = sorted({l for m in alts.values() for l in m
                                    if l != "x-default"})
    ctx["hreflang_urls"] = sorted({h for m in alts.values()
                                   for l, h in m.items() if l != "x-default"})
    # Is each page really in the language its own hreflang entry claims?
    checked, wrong = 0, []
    for u, s in pages:
        m = alts.get(_canon(u)) or {}
        claimed = [l for l, h in m.items() if h == _canon(u) and l != "x-default"]
        if claimed and s["lang"]:
            checked += 1
            if claimed[0].split("-")[0] != s["lang"].split("-")[0]:
                wrong.append((u, claimed[0], s["lang"]))
    ctx["locale_checked"], ctx["locale_mismatch"] = checked, wrong
    ctx["hreflang_xdefault"] = any("x-default" in m for m in alts.values())
    if alts and deep:
        # Alternates usually live on another host (ccTLD/subdomain), so the only
        # way to see their return tags is to read them.
        need = {t for m in alts.values() for t in m.values()} - set(alts)
        for t in sorted(need)[:8]:
            h = _get_text(t)
            a = _hreflang_alts(h, t) if h else []
            if a:
                alts[_canon(t)] = {l: _canon(x) for l, x in a}
    ok = bad = unknown = 0
    for pg, m in alts.items():
        for t in set(m.values()):
            if t == pg:
                continue
            back = alts.get(t)
            if back is None:
                unknown += 1
            elif pg in back.values():
                ok += 1
            else:
                bad += 1
    ctx["hreflang_return_ok"] = ok
    ctx["hreflang_return_bad"] = bad
    ctx["hreflang_return_unknown"] = unknown


def _get_text(u):
    try:
        r = requests.get(u, headers={"User-Agent": UA}, timeout=TIMEOUT)
        return r.text if r.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- #
#  HTML parsing (regex-based, dependency-free)                                  #
# --------------------------------------------------------------------------- #
def _parse_html(ctx):
    html = ctx.get("html", "") or ""
    low = html.lower()

    ctx["title"] = _tag(html, "title")
    ctx["meta_description"] = _meta(html, "description")
    vp = re.search(r'<meta[^>]+name=["\']viewport["\'][^>]*>', low)
    ctx["viewport"] = bool(vp)
    vc = re.search(r'content=["\']([^"\']*)["\']', vp.group(0)) if vp else None
    ctx["viewport_content"] = vc.group(1) if vc else ""
    ctx["canonical"] = bool(re.search(r'<link[^>]+rel=["\']canonical["\']', low))
    ctx["h1_count"] = len(re.findall(r"<h1[\s>]", low))
    ctx["hreflang"] = bool(re.search(r"hreflang=", low))
    ctx["og"] = bool(re.search(r'property=["\']og:', low))
    ctx["h2_count"] = len(re.findall(r"<h[23][\s>]", low))
    ctx["wiki_link"] = bool(re.search(r"wikipedia\.org|wikidata\.org", low))
    ctx["noindex"] = _meta_noindex(html)
    ctx["html_lang"] = (re.search(r'<html[^>]+\blang=["\']([a-zA-Z-]+)', html) or [None, ""])[1] \
        if re.search(r'<html[^>]+\blang=', html) else ""

    imgs = re.findall(r"<img[^>]*>", html, re.I)
    ctx["img_total"] = len(imgs)
    ctx["img_missing_alt"] = sum(1 for i in imgs if not re.search(r"\balt=", i, re.I))

    text = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", html, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    ctx["word_count"] = len(text.split())
    ctx["has_phone"] = bool(_phones(text, html))

    # JSON-LD structured data
    types, same_as, valid = set(), False, True
    blocks = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]*?)</script>',
        html, re.I)
    for b in blocks:
        try:
            data = json.loads(b.strip())
            for t in _types(data):
                types.add(t)
            if "sameAs" in b:
                same_as = True
        except Exception:  # noqa: BLE001
            valid = False
    ctx["schema_types"] = sorted(types)
    ctx["schema_present"] = len(blocks) > 0
    ctx["schema_valid"] = len(blocks) > 0 and valid
    ctx["sameas"] = same_as


def _types(node):
    out = []

    def walk(o):
        if isinstance(o, dict):
            t = o.get("@type")
            if isinstance(t, str):
                out.append(t)
            elif isinstance(t, list):
                out.extend(x for x in t if isinstance(x, str))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(node)
    return out


def _tag(html, tag):
    m = re.search(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), html, re.I | re.S)
    return m.group(1).strip()[:300] if m else None


def _meta(html, name):
    m = re.search(r'<meta[^>]+name=["\']%s["\'][^>]*>' % name, html, re.I)
    if not m:
        return None
    m2 = re.search(r'content=["\'](.*?)["\']', m.group(0), re.I)
    return m2.group(1) if m2 else None


# --------------------------------------------------------------------------- #
#  robots.txt AI-bot rules                                                      #
# --------------------------------------------------------------------------- #
def bot_allowed(robots, bot):
    """True / False / None(unknown → default allow) for a given user-agent."""
    if robots is None:
        return None
    groups = _robot_groups(robots)
    rules = groups.get(bot.lower())
    if rules is None:
        rules = groups.get("*")
    if rules is None:
        return True
    blocked = any(t == "disallow" and p.strip() == "/" for t, p in rules)
    if not blocked:
        return True
    allowed_root = any(t == "allow" and p.strip() in ("/", "") for t, p in rules)
    return bool(allowed_root)


def _robot_groups(robots):
    groups, current = {}, []
    for line in robots.splitlines():
        line = line.split("#")[0].strip()
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k == "user-agent":
            current = groups.setdefault(v.lower(), [])
        elif k in ("disallow", "allow"):
            current.append((k, v))
    return groups


# --------------------------------------------------------------------------- #
#  Optional integrations (need API keys)                                        #
# --------------------------------------------------------------------------- #
def pagespeed(url):
    key = os.getenv("PAGESPEED_API_KEY")
    try:
        r = requests.get(
            "https://www.googleapis.com/pagespeedonline/v5/runPagespeed",
            params={"url": url, "strategy": "mobile", "key": key,
                    "category": "performance"}, timeout=45)
        d = r.json()
        lr = d.get("lighthouseResult", {})
        au = lr.get("audits", {})
        lcp = au.get("largest-contentful-paint", {}).get("numericValue")
        cls = au.get("cumulative-layout-shift", {}).get("numericValue")
        score = lr.get("categories", {}).get("performance", {}).get("score")
        # INP only exists as CrUX field data, not as a Lighthouse lab audit.
        field = (d.get("loadingExperience") or {}).get("metrics") or {}
        inp = (field.get("INTERACTION_TO_NEXT_PAINT") or {}).get("percentile")
        return {"lcp": lcp / 1000.0 if lcp else None, "cls": cls,
                "inp": inp / 1000.0 if inp else None,
                "score": round(score * 100) if score is not None else None}
    except Exception:  # noqa: BLE001
        return None


def web_risk(url):
    """Google Web Risk's verdict on a URL: {"threats": [...]}, empty when clean.

    Web Risk is the commercial-use counterpart of Safe Browsing - the lists
    behind Chrome's red "deceptive site" and malware warnings.
    """
    key = os.getenv("WEB_RISK_API_KEY")
    if not key:
        return None
    try:
        params = [("threatTypes", t) for t in
                  ("MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE")]
        r = requests.get("https://webrisk.googleapis.com/v1/uris:search",
                         params=params + [("uri", url), ("key", key)], timeout=TIMEOUT)
        if r.status_code != 200:
            return None
        return {"threats": (r.json().get("threat") or {}).get("threatTypes") or []}
    except Exception:  # noqa: BLE001
        return None


def serper_raw(query, gl=None, hl=None, num=20, location=None):
    """The unparsed serper.dev response - callers that need the full organic list.

    `gl` is a country code; `location` is a place string ("Austin, Texas, United
    States") that asks Google for that locale's results, which is what makes a
    state- or city-level competitor set different from the national one.
    """
    key = os.getenv("SERPER_API_KEY")
    if not key:
        return None
    try:
        body = {"q": query, "num": num}
        if gl:
            body["gl"] = gl
        if hl:
            body["hl"] = hl
        if location:
            body["location"] = location
        r = requests.post("https://google.serper.dev/search",
                          headers={"X-API-KEY": key, "Content-Type": "application/json"},
                          json=body, timeout=20)
        return r.json()
    except Exception:  # noqa: BLE001
        return None


def serper_places(query):
    """Google Maps listings (Business Profiles) for a query, via serper.dev /places.

    [{"position", "title", "address", "phone", "rating", "reviews", "category",
    "website"}], or None when there is no key or no usable answer — an empty
    list means Google really returned no listings.
    """
    key = os.getenv("SERPER_API_KEY")
    if not key:
        return None
    try:
        r = requests.post("https://google.serper.dev/places",
                          headers={"X-API-KEY": key, "Content-Type": "application/json"},
                          json={"q": query}, timeout=20)
        return parse_places(r.json())
    except Exception:  # noqa: BLE001
        return None


def parse_places(d):
    """Pure parser (unit-testable) for a serper.dev /places response."""
    if not isinstance(d, dict) or not isinstance(d.get("places"), list):
        return None
    out = []
    for i, p in enumerate(d["places"], 1):
        if not isinstance(p, dict):
            continue
        out.append({"position": p.get("position") or i, "title": p.get("title"),
                    "address": p.get("address"), "phone": p.get("phoneNumber"),
                    "rating": p.get("rating"), "reviews": p.get("ratingCount"),
                    "category": p.get("category"), "website": p.get("website")})
    return out


def match_place(places, domain, phones=()):
    """The listing that is this business: its website is on the domain, or its
    phone number is one the site shows."""
    for p in places or []:
        if _on_site(p.get("website"), domain):
            return p
    for p in places or []:
        d = re.sub(r"\D", "", p.get("phone") or "")
        if len(d) >= 9 and d[-10:] in set(phones):
            return p
    return None


def serper(query, domain=None, gl=None, hl=None):
    d = serper_raw(query, gl=gl, hl=hl)
    return _parse_serper(d, domain, query) if d else None


def _parse_serper(d, domain=None, query=""):
    """Pure parser (unit-testable) for a serper.dev /search response."""
    organic = d.get("organic", []) or []
    answer = d.get("answerBox") or {}
    kg = d.get("knowledgeGraph") or {}
    position, sitelinks, url = None, False, None
    if domain:
        for i, o in enumerate(organic, 1):
            if domain in (o.get("link", "") or ""):
                position = o.get("position") or i
                sitelinks = bool(o.get("sitelinks"))
                url = o.get("link")
                break
    paa = [q for q in (d.get("peopleAlsoAsk") or []) if isinstance(q, dict)]
    aio = d.get("aiOverview")
    return {
        "query": query,
        "position": position,                    # your Google rank (int) or None
        "url": url,                              # the page of yours that ranks
        "page1": bool(position and position <= 10),
        "sitelinks": sitelinks,
        "featured_snippet": bool(answer),
        "featured_snippet_is_you": bool(domain and domain in (answer.get("link", "") or "")),
        "paa": bool(paa),
        "paa_questions": [q.get("question") for q in paa if q.get("question")],
        "paa_you": [q.get("question") for q in paa if _on_site(q.get("link"), domain)],
        "ai_overview": bool(aio),
        # None when no AI Overview showed; otherwise whether any link inside it is yours
        "ai_overview_cited": (any(_on_site(u, domain) for u in _links_in(aio))
                              if aio and domain else None),
        "knowledge_panel": bool(kg),
        "kg_title": kg.get("title"),
        "kg_is_you": bool(kg and domain and (_on_site(kg.get("website"), domain)
                                             or _on_site(kg.get("descriptionLink"), domain))),
        "related": bool(d.get("relatedSearches")),
        "organic_count": len(organic),
    }


def _on_site(link, domain):
    """True when `link` is on `domain` or one of its subdomains."""
    if not link or not domain:
        return False
    host = urllib.parse.urlparse(link if "//" in link else "//" + link).netloc.lower()
    host = host.split(":")[0]
    return host == domain or host.endswith("." + domain)


def _links_in(o):
    """Every URL-looking string anywhere inside a parsed JSON value."""
    out, stack = [], [o]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            stack.extend(x.values())
        elif isinstance(x, list):
            stack.extend(x)
        elif isinstance(x, str) and x.startswith(("http://", "https://")):
            out.append(x)
    return out


def _mentions(text, brand, domain):
    t = (text or "").lower()
    return brand.lower() in t or (domain and domain.lower() in t)


# ---- AI engines ------------------------------------------------------------ #
# Each answer_* returns {"text": str, "sources": [url, ...]} or None when the
# engine has no key or the call failed. "sources" holds only pages the engine
# itself pulled in (Perplexity's citations, Claude's web search results) — an
# engine that doesn't search (ChatGPT and Gemini here) returns an empty list,
# never a guess.
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
AI_ENGINES = {"chatgpt": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY",
              "perplexity": "PERPLEXITY_API_KEY", "gemini": "GOOGLE_API_KEY"}


def _dedupe(urls):
    out = []
    for u in urls:
        if u and u not in out:
            out.append(u)
    return out


def answer_openai(q):
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        return None
    try:
        r = requests.post("https://api.openai.com/v1/chat/completions",
                          headers={"Authorization": f"Bearer {key}",
                                   "Content-Type": "application/json"},
                          json={"model": "gpt-4o-mini",
                                "messages": [{"role": "user", "content": q}],
                                "max_tokens": 800}, timeout=45)
        return {"text": r.json()["choices"][0]["message"]["content"], "sources": []}
    except Exception:  # noqa: BLE001
        return None


def _claude_sources(blocks):
    """Pages Claude's web search brought into the answer: inline citations first, then
    every search result it read. With dynamic filtering the final text usually carries
    no inline citations, so the search results are the record of what it consulted."""
    urls = []
    for b in blocks:
        if b.get("type") == "text":
            urls += [c.get("url") for c in (b.get("citations") or []) if isinstance(c, dict)]
    for b in blocks:
        if b.get("type") == "web_search_tool_result" and isinstance(b.get("content"), list):
            urls += [r.get("url") for r in b["content"] if isinstance(r, dict)]
    return _dedupe(urls)


def answer_anthropic(q):
    if not os.getenv("ANTHROPIC_API_KEY") or anthropic is None:
        return None
    try:
        client = anthropic.Anthropic()
        messages = [{"role": "user", "content": q}]
        blocks = []
        # Web search runs server-side; a long search loop can stop at pause_turn and
        # is resumed by sending the partial turn back unchanged.
        for _ in range(3):
            resp = client.beta.messages.create(
                model=CLAUDE_MODEL, max_tokens=16000, messages=messages,
                betas=["server-side-fallback-2026-07-01"],
                tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 3}],
                extra_body={"fallbacks": "default", "output_config": {"effort": "low"}},
                timeout=120)
            if resp.stop_reason == "refusal":
                return None
            part = [b.model_dump(exclude_none=True) for b in resp.content]
            blocks += part
            if resp.stop_reason != "pause_turn":
                break
            messages = [messages[0], {"role": "assistant", "content": part}]
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        return {"text": text, "sources": _claude_sources(blocks)}
    except Exception:  # noqa: BLE001
        return None


def answer_perplexity(q):
    key = os.getenv("PERPLEXITY_API_KEY")
    if not key:
        return None
    try:
        r = requests.post("https://api.perplexity.ai/chat/completions",
                          headers={"Authorization": f"Bearer {key}",
                                   "Content-Type": "application/json"},
                          json={"model": "sonar",
                                "messages": [{"role": "user", "content": q}]},
                          timeout=45)
        d = r.json()
        urls = list(d.get("citations") or [])
        urls += [x.get("url") for x in (d.get("search_results") or []) if isinstance(x, dict)]
        return {"text": d["choices"][0]["message"]["content"], "sources": _dedupe(urls)}
    except Exception:  # noqa: BLE001
        return None


def answer_gemini(q):
    key = os.getenv("GOOGLE_API_KEY")
    if not key:
        return None
    try:
        r = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-1.5-flash:generateContent?key={key}",
            json={"contents": [{"parts": [{"text": q}]}]}, timeout=45)
        return {"text": r.json()["candidates"][0]["content"]["parts"][0]["text"],
                "sources": []}
    except Exception:  # noqa: BLE001
        return None


ANSWER = {"chatgpt": answer_openai, "claude": answer_anthropic,
          "perplexity": answer_perplexity, "gemini": answer_gemini}


def _ask(fn, q, brand, domain):
    a = fn(q)
    return _mentions(a["text"], brand, domain) if a else None


def ask_openai(q, brand, domain):
    return _ask(answer_openai, q, brand, domain)


def ask_anthropic(q, brand, domain):
    return _ask(answer_anthropic, q, brand, domain)


def ask_perplexity(q, brand, domain):
    return _ask(answer_perplexity, q, brand, domain)


def ask_gemini(q, brand, domain):
    return _ask(answer_gemini, q, brand, domain)
