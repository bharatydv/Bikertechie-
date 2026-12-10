"""
Audit checks — turn a crawled site into scored SEO / AEO / Local / AI-Search results.

Brought over unchanged from SAGEO (beacon-fullstack/beacon/audits.py); the check
definitions live in data/audits.json. full_audit.py folds these into the report.

Every check has a live evaluator, matched by keywords in the check name. If an
evaluator returns a verdict we use it; if it returns None the check is reported
as "not measured" rather than guessed at. Checks with no honest data source have
been removed rather than faked, so a score always reflects real measurement.

Ordering matters: the evaluator chain is first-match-wins, so a specific check
("Honest lastmod dates") must be tested before a broader one ("lastmod").
"""
import os
import re
import json
import pathlib
import urllib.parse
from collections import Counter

from . import engine

_DATA = json.loads(
    (pathlib.Path(__file__).parent / "data" / "audits.json").read_text(encoding="utf-8")
)
PILLARS = ["seo", "aeo", "geo", "ai"]
KEYS = ["SERPER_API_KEY", "PAGESPEED_API_KEY", "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "PERPLEXITY_API_KEY", "DATAFORSEO_LOGIN",
        "WEB_RISK_API_KEY"]


def _short(u, n=44):
    """A URL trimmed to its path, so a verdict can name pages without shouting."""
    p = urllib.parse.urlparse(u or "")
    s = (p.path or "/") + (("?" + p.query) if p.query else "")
    return s if len(s) <= n else s[:n - 1] + "…"


def key_status():
    out = {k: bool(os.getenv(k)) for k in KEYS}
    out["DATAFORSEO_LOGIN"] = bool(os.getenv("DATAFORSEO_LOGIN") and os.getenv("DATAFORSEO_PASSWORD"))
    return out


def live_mode():
    return any(os.getenv(k) for k in KEYS)


def catalogue():
    """Every check's name, for the public check list. Names only: many `d` fields in
    audits.json are sample verdicts ("31 images are missing alt text"), and shown to
    a visitor they would read as results nobody measured."""
    return {p: {"title": _DATA[p]["title"],
                "cats": [{"name": c["name"], "icon": c.get("icon", ""),
                          "checks": [{"n": ch["n"]} for ch in c["checks"]]}
                         for c in _DATA[p]["cats"]]}
            for p in PILLARS}


# --------------------------------------------------------------------------- #
#  Public entry points                                                          #
# --------------------------------------------------------------------------- #
def run_all(url, location="", deep=False, keywords=None, gsc=None, backlinks=None,
            inspect=None):
    """`backlinks` is this site's DataForSEO backlink lookup (or {"error": why});
    `inspect(urls)` asks Search Console's URL Inspection whether Google indexed them."""
    ctx = engine.fetch_site(url, deep=deep) if url else {"ok": False}
    if keywords:
        ctx["keywords"] = keywords
    if gsc:
        ctx["gsc"] = gsc
    if backlinks is not None:
        ctx["backlinks"] = backlinks
    if inspect and deep and ctx.get("ok"):
        sample = []
        for u in [ctx.get("final_url")] + (ctx.get("sitemap_sample") or ctx.get("page_urls") or []):
            if u and u not in sample:
                sample.append(u)
        try:
            ctx["gsc_index"] = inspect(sample[:10])
        except Exception:  # noqa: BLE001
            pass
    _augment(ctx, url, location, deep=deep)
    pillars = {p: _pillar(p, ctx) for p in PILLARS}
    overalls = [pillars[p]["overall"] for p in PILLARS]
    return {
        "mode": "live" if ctx.get("ok") else "demo",
        "site": {"url": url, "location": location,
                 "final_url": ctx.get("final_url")},
        "fetch": {"ok": ctx.get("ok", False), "status": ctx.get("status"),
                  "error": ctx.get("error")},
        "keys": key_status(),
        "deep": deep,
        "pages_crawled": ctx.get("pages_crawled", 1),
        "pages_total": ctx.get("pages_total", ctx.get("pages_crawled", 1)),
        "combined": round(sum(overalls) / len(overalls)) if overalls else 0,
        "pillars": pillars,
    }


def run_pillar(pillar, url, location="", deep=False):
    ctx = engine.fetch_site(url, deep=deep) if url else {"ok": False}
    _augment(ctx, url, location, deep=deep)
    body = _pillar(pillar, ctx)
    body["mode"] = "live" if ctx.get("ok") else "demo"
    return body


# --------------------------------------------------------------------------- #
#  Optional external calls (only when keys are present, and only on deep scan)  #
# --------------------------------------------------------------------------- #
def _augment(ctx, url, location, deep=False):
    ctx["location"] = location
    if not ctx.get("ok") or not deep:
        return
    domain = engine.domain_name(url)
    if os.getenv("PAGESPEED_API_KEY"):
        ctx["psi"] = engine.pagespeed(ctx.get("final_url") or url)
    if os.getenv("WEB_RISK_API_KEY"):
        ctx["web_risk"] = engine.web_risk(ctx.get("final_url") or url)
    if os.getenv("SERPER_API_KEY"):
        brand = engine.domain_name(url).split(".")[0]
        kw = (ctx.get("title") or brand).split("|")[0].split("-")[0].strip()[:60]
        ctx["serp"] = engine.serper((kw + " " + location).strip(), engine.domain_name(url))
        # A knowledge panel answers a search for the brand, not for the topic.
        ctx["brand"] = brand
        ctx["serp_brand"] = engine.serper(brand, engine.domain_name(url))
        if _is_local(ctx):
            _local_lookups(ctx, domain, ctx.get("local_name") or brand, kw, location)
    # Gemini isn't asked here: no check reads it. "Cited in Google AI Overviews"
    # comes from the AI Overview on the real results page, which Gemini's API
    # answer is not. Gemini still runs in AI share of voice.
    ai = {}
    q = f"What is the best {ctx.get('title') or 'business'} in {location or 'the area'}? List a few options with sources."[:200]
    if os.getenv("OPENAI_API_KEY"):
        ai["chatgpt"] = engine.ask_openai(q, domain, domain)
    if os.getenv("ANTHROPIC_API_KEY"):
        ai["claude"] = engine.ask_anthropic(q, domain, domain)
    if os.getenv("PERPLEXITY_API_KEY"):
        ai["perplexity"] = engine.ask_perplexity(q, domain, domain)
    ctx["ai"] = ai


def _local_lookups(ctx, domain, name, kw, location):
    """The Business Profile (a Maps search for the business by name) and where it
    sits in the local results for the site's main query."""
    phones = ctx.get("site_phones") or []
    q = f"{name} {_city(ctx)}".strip()
    ctx["gbp_query"] = q
    ctx["gbp_search"] = engine.serper_places(q)
    ctx["gbp"] = engine.match_place(ctx["gbp_search"], domain, phones)
    seen = list(ctx["gbp_search"] or [])
    if location:
        pq = f"{kw} {location}".strip()
        places = engine.serper_places(pq)
        pos = None
        if places is not None:
            seen += places
            me = engine.match_place(places, domain, phones)
            pos = me["position"] if me else None
            if me and not ctx["gbp"]:
                ctx["gbp"] = me
        ctx["local_pack"] = {"query": pq, "count": len(places) if places is not None else None,
                             "position": pos}
    # Every listing that links to the site: two or more is a multi-location business.
    mine = {}
    for p in seen:
        if engine._on_site(p.get("website"), domain):
            # the same shop can carry different titles in different searches
            mine.setdefault((p.get("address") or p.get("title") or "").lower(), p)
    ctx["gbp_listings"] = list(mine.values())


def _city(ctx):
    return (ctx.get("location") or "").split(",")[0].strip()


def _is_local(ctx):
    """Whether the site is a local business: someone set its location, or it
    marks up a local business or a street address, or has a Business Profile."""
    types = ctx.get("schema_types_all") or ctx.get("schema_types") or []
    return bool((ctx.get("location") or "").strip()
                or any(engine.is_local_type(t) for t in types)
                or ctx.get("postal_addresses") or ctx.get("gbp"))


# --------------------------------------------------------------------------- #
#  Pillar assembly + scoring                                                    #
# --------------------------------------------------------------------------- #
def _pillar(pillar, ctx):
    meta = _DATA[pillar]
    cats = []
    for c in meta["cats"]:
        checks = []
        for ch in c["checks"]:
            status, detail = ch["s"], ch["d"]
            if ctx.get("ok"):
                live = _evaluate(ch["n"], ctx)
                if live:
                    status, detail = live
                elif status != "na":
                    status = "nd"
                    detail = "Not measured yet — connect a data source to check this."
            item = {"n": ch["n"], "s": status, "d": detail}
            if ch.get("fix"):
                item["fix"] = ch["fix"]
            checks.append(item)
        cat = {"name": c["name"], "icon": c["icon"], "checks": checks}
        if c.get("na"):
            cat["na"] = True
            cat["score"] = None
        else:
            cat["score"] = _score(checks)
        cats.append(cat)
    scored = [c["score"] for c in cats if c.get("score") is not None]
    overall = round(sum(scored) / len(scored)) if scored else 0
    return {"name": meta["name"], "title": meta["title"], "sub": meta["sub"],
            "acc": meta["acc"], "soft": meta["soft"], "accd": meta["accd"],
            "overall": overall, "cats": cats}


def _score(checks):
    gradable = [c for c in checks if c["s"] in ("pass", "warn", "fail")]
    if not gradable:
        return None
    val = sum(1 if c["s"] == "pass" else 0.5 if c["s"] == "warn" else 0
              for c in gradable)
    return round(100 * val / len(gradable))


# --------------------------------------------------------------------------- #
#  Live evaluators — matched by keywords in the check name                      #
#  Return (status, detail) to override, or None to keep the demo value.         #
# --------------------------------------------------------------------------- #
_BOTS = [("googlebot", "Googlebot"), ("oai-searchbot", "OAI-SearchBot"),
         ("gptbot", "GPTBot"), ("claude-searchbot", "Claude-SearchBot"),
         ("perplexitybot", "PerplexityBot"), ("bingbot", "Bingbot")]


def _evaluate(name, ctx):
    n = name.lower()
    types = ctx.get("schema_types_all") or ctx.get("schema_types", [])

    # Local-business checks don't apply to a site that isn't one.
    if n in _LOCAL_ONLY and not _is_local(ctx):
        return ("na", "No location is set and the site shows no sign of being a local "
                      "business (no LocalBusiness schema, street address or Business "
                      "Profile). Set a location for this site to audit it as one.")

    # Exact names first: these checks share words ("sitemap", "indexable",
    # "backlinks") with broader matchers below and must not fall into them.
    if n in _EXACT:
        return _EXACT[n](ctx)

    # --- AI crawler bots ---
    for kw, bot in _BOTS:
        if kw in n:
            a = engine.bot_allowed(ctx.get("robots"), bot)
            if a is True:
                return ("pass", f"{bot} is allowed to crawl your site.")
            if a is False:
                return ("fail", f"{bot} is blocked in robots.txt — you won\u2019t appear in that engine.")
            return ("pass", f"No robots.txt rule blocks {bot} (allowed by default).")
    if "accidental" in n and "block" in n:
        r = ctx.get("robots") or ""
        broad = bool(re.search(r"user-agent:\s*\*[\s\S]*?disallow:\s*/\s*(\n|$)", r, re.I))
        return ("warn", "robots.txt has a broad Disallow that may catch AI bots.") if broad \
            else ("pass", "No broad Disallow rule blocks AI crawlers.")
    if "llms.txt" in n or ("llms" in n and "txt" in n) or "llm file" in n or "llms file" in n:
        return ("pass", "An llms.txt file was found at /llms.txt.") if ctx.get("llms_txt") \
            else ("fail", "No llms.txt file found — AI models have no curated guide to your key pages.")

    # --- technical foundations ---
    if "lastmod" in n and "honest" not in n:
        y = ctx.get("sitemap_lastmod_year", 0)
        if not ctx.get("sitemap_exists"):
            return ("fail", "There is no sitemap, so there are no lastmod dates.")
        if not y:
            return ("warn", "Your sitemap has no <lastmod> dates \u2014 crawlers can\u2019t tell what changed.")
        return ("pass", f"Your sitemap carries <lastmod> dates (newest {y}).")
    if "location in title" in n or ("location" in n and "title" in n and "meta" in n):
        toks = [t.strip().lower() for t in re.split(r"[,/]", ctx.get("location") or "")
                if len(t.strip()) > 2]
        if not toks:
            return ("warn", "No location set for this site \u2014 add one to check local targeting.")
        blob = ((ctx.get("title") or "") + " " + (ctx.get("meta_description") or "")).lower()
        hit = [t for t in toks if t in blob]
        if hit:
            return ("pass", f"Your title/description mentions {', '.join(hit[:2])}.")
        return ("fail", f"Neither your title nor meta description mentions {toks[0]}.")
    if "https" in n:
        return ("pass", "All pages are served over HTTPS.") if ctx.get("https") \
            else ("fail", "The site is not served over HTTPS.")
    if "sitemap" in n:
        if ctx.get("sitemap_exists"):
            where = _short(ctx.get("sitemap_url"))
            return ("pass", f"An XML sitemap was found at {where}, listed in robots.txt.") \
                if ctx.get("sitemap_in_robots") \
                else ("pass", f"An XML sitemap was found at {where} — also list it in "
                              f"robots.txt with a Sitemap: line so every crawler finds it.")
        declared = ctx.get("sitemap_declared") or []
        if declared:
            return ("fail", f"robots.txt points to {declared[0]}, but it didn’t load as an "
                            f"XML sitemap.")
        return ("fail", "No sitemap found — robots.txt lists none, and /sitemap.xml, "
                        "/sitemap_index.xml and /wp-sitemap.xml don’t exist.")
    if "canonical" in n:
        pc = ctx.get("pages_crawled", 1)
        if pc < 2 or ctx.get("canon_missing") is None:
            return ("pass", "A canonical tag is present.") if ctx.get("canonical") \
                else ("warn", "The home page is missing a canonical tag.")
        miss, clash = ctx.get("canon_missing", 0), ctx.get("canon_conflict", 0)
        broken, redir = ctx.get("canon_broken") or [], ctx.get("canon_redirect") or []
        if clash:
            return ("fail", f"{clash} of the {pc} pages read declare two different canonical "
                            f"URLs — Google ignores both and picks its own.")
        if broken:
            return ("fail", f"{len(broken)} canonical tag(s) point at pages that return an "
                            f"error ({_short(broken[0])}) — Google drops a canonical "
                            f"it can’t load.")
        if redir:
            return ("warn", f"{len(redir)} canonical tag(s) point at a URL that redirects "
                            f"({_short(redir[0])}) — point them at the final URL.")
        if miss:
            return ("warn", f"{miss} of the {pc} pages read have no canonical tag, so Google "
                            f"guesses the preferred URL for them.")
        away = ctx.get("canon_away", 0)
        extra = f" ({away} deliberately point to another URL)" if away else ""
        return ("pass", f"All {pc} pages read declare one canonical URL{extra}.")
    if "robots.txt" in n or ("robots" in n and "configured" in n):
        r = ctx.get("robots")
        if r is None:
            return ("warn", "No robots.txt was found.")
        if re.search(r"disallow:\s*/(assets|css|js|static|scripts|styles)", r, re.I):
            return ("warn", "robots.txt blocks CSS/JS or assets — search engines need these to render pages.")
        if re.search(r"user-agent:\s*\*[\s\S]*?disallow:\s*/\s*(\n|$)", r, re.I):
            return ("warn", "robots.txt has a broad Disallow that may block important pages.")
        return ("pass", "robots.txt is present and not blocking important resources.")
    if ("crawlable" in n or ("crawl" in n and "access" in n)) and "bot" not in n \
            and "nap" not in n:
        cand, checked = ctx.get("orphan_candidates"), ctx.get("orphan_checked", 0)
        pc = ctx.get("pages_crawled", 1)
        if cand is None:
            if ctx.get("sitemap_exists"):
                return ("nd", "Orphan pages need the sitemap read alongside the crawl — "
                              "run a deep scan to check reachability.")
            return ("nd", "There is no sitemap, so there is no list of pages to compare "
                          "the internal links against.")
        if not cand:
            return ("pass", f"All {checked} sitemap URLs are linked from pages we "
                            f"crawled — no orphans found.")
        if not ctx.get("orphan_full_coverage"):
            return ("nd", f"{len(cand)} of {checked} sitemap URLs had no inbound link in "
                          f"the {pc} pages read — too little of the site was crawled to "
                          f"call them orphans.")
        sample = ", ".join(_short(u) for u in cand[:3])
        s = "fail" if len(cand) > checked * 0.1 else "warn"
        return (s, f"{len(cand)} of {checked} pages are orphaned — nothing on the site "
                   f"links to them ({sample}).")
    if "duplicate content" in n:
        pc = ctx.get("pages_crawled", 1)
        if pc < 2 or ctx.get("dup_title_pages") is None:
            return ("nd", "Only the home page was read — duplicate content can only be "
                          "judged across several pages.")
        dt, dm = ctx.get("dup_title_pages", 0), ctx.get("dup_meta_pages", 0)
        if not dt and not dm:
            return ("pass", f"All {pc} pages read have their own title and description — "
                            f"no duplicate-content signals.")
        parts = []
        if dt:
            parts.append(f"{dt} share a title")
        if dm:
            parts.append(f"{dm} share a meta description")
        return ("fail" if dt else "warn",
                f"Of the {pc} pages read, " + " and ".join(parts)
                + f" — these pages compete with each other for the same searches.")
    if "noindex" in n or "indexable" in n:
        if ctx.get("noindex"):
            return ("fail", "The home page has a noindex meta tag — it won't be indexed.")
        if ctx.get("x_robots_noindex"):
            return ("fail", "The home page sends an X-Robots-Tag: noindex header — it "
                            "won't be indexed, though nothing in the HTML shows it.")
        pc = ctx.get("pages_crawled", 1)
        others = [u for u in ctx.get("noindex_urls") or []
                  if engine._canon(u) != engine._canon(ctx.get("final_url"))]
        if others:
            return ("pass", f"The home page is indexable; {len(others)} of the {pc} pages "
                            f"read are noindexed ({_short(others[0])}) — confirm that "
                            f"is on purpose.")
        return ("pass", f"None of the {pc} pages read carry noindex, and the home page "
                        f"sends no X-Robots-Tag noindex header.")
    if "site architecture" in n or "crawl depth" in n:
        if not ctx.get("depth_measured"):
            pc = ctx.get("pages_crawled", 1)
            return ("nd", f"Only {pc} page(s) were read, all near the top of the site — "
                          f"run a deep scan to measure how many clicks your pages sit "
                          f"from the home page.")
        md, dp = ctx.get("max_depth", 0), ctx.get("deep_page_count", 0)
        kn, pc = ctx.get("depth_scope", 0), ctx.get("pages_crawled", 1)
        if kn <= 1:
            return ("pass", "The site is a single page, so nothing sits below the "
                            "home page.")
        if dp:
            return ("warn", f"{dp} of {kn} URLs sit 4+ clicks from the home page "
                            f"(deepest {md}) — link them closer to the top so they "
                            f"get crawled.")
        clicks = "1 click" if md == 1 else f"{md} clicks"
        if not ctx.get("crawl_complete"):
            # We stopped at the page budget, so pages deeper than the ones we
            # reached may well exist — that is not a clean bill of health.
            return ("nd", f"The {kn} URLs reached from {pc} crawled pages all sit "
                          f"within {clicks} of the home page, but the crawl stopped "
                          f"at its page limit before covering the whole site.")
        return ("pass", f"Every one of the {kn} URLs on the site sits within {clicks} "
                        f"of the home page.")
    if "url structure" in n and "locale" not in n:
        qf, lf = ctx.get("url_query_frac"), ctx.get("url_long_frac")
        if qf is None:
            return None
        if qf > 0.4:
            return ("warn", f"{round(qf*100)}% of URLs use query strings instead of clean paths.")
        if lf and lf > 0.4:
            return ("warn", "Many URLs are very long — prefer short, descriptive paths.")
        return ("pass", "URLs are mostly clean, descriptive paths.")
    if "broken link" in n or "redirect chain" in n:
        if ctx.get("links_checked") is None:
            return None
        b, ch2, tot = ctx.get("broken_links", 0), ctx.get("redirect_chains", 0), ctx["links_checked"]
        if b == 0 and ch2 == 0:
            return ("pass", f"No broken links or redirect chains in a {tot}-link sample.")
        if b > 0:
            return ("fail", f"{b} broken link(s) found in a {tot}-link sample.")
        return ("warn", f"{ch2} redirect chain(s) found — collapse to a single hop.")
    if "content freshness" in n or "content up-to-date" in n or "recently updated" in n:
        y = ctx.get("fresh_year", 0)
        if not y:
            return ("warn", "No visible last-updated dates were found on your pages.")
        import datetime as _dt
        age = _dt.date.today().year - y
        if age <= 1:
            return ("pass", f"Content shows recent dates ({y}).")
        return ("warn", f"Newest visible content date is {y} — refresh stale pages.")
    if "image optimization" in n:
        tot = ctx.get("img_total_all", 0)
        if not tot:
            return None
        nd_ = ctx.get("img_no_dims_all", 0)
        leg = ctx.get("img_legacy_all", 0)
        ng = ctx.get("img_nextgen_all", 0)
        if nd_ > tot * 0.5:
            return ("warn", f"{nd_} of {tot} images are missing width/height (causes layout shift).")
        if leg > 0 and ng == 0:
            return ("warn", f"{leg} images use legacy formats — serve WebP/AVIF for faster loads.")
        return ("pass", "Images mostly have dimensions and modern formats.")
    if "keyword research" in n or "keyword mapping" in n or ("keyword" in n and "map" in n):
        kws = ctx.get("keywords") or []
        if not kws:
            return ("warn", "No target keywords set — add them in Ranking targets so pages can be mapped.")
        blob = ((ctx.get("title") or "") + " " + (ctx.get("meta_description") or "") + " ").lower()
        hit = [k for k in kws if k.lower() in blob]
        if hit:
            return ("pass", f"Target keyword(s) {', '.join(hit[:3])} appear in your title/description.")
        return ("warn", "Your target keywords don't appear in the home page title or description.")

    # --- Google Search Console (user-connected) ---
    gsc = ctx.get("gsc")
    if gsc is not None and "search console" in n and "country" not in n and "generative" not in n:
        if gsc.get("verified") is None:
            return ("pass", "Google account connected — Search Console data loads on the deep scan.")
        if not gsc.get("verified"):
            return ("warn", "Google is connected, but this site isn't a verified property in your Search Console.")
        if gsc.get("clicks") is not None:
            return ("pass", f"Connected — {gsc['clicks']} clicks / {gsc['impressions']} impressions "
                            f"in the last 28 days (avg position {gsc.get('position', '—')}).")
        return ("pass", "Connected — this site is verified in your Search Console.")
    if gsc is not None and "rank tracking" in n and "local" not in n and "geolocated" not in n \
            and "snippet" not in n:
        if gsc.get("position") is not None:
            return ("pass", f"Average Google position {gsc['position']} over the last 28 days (Search Console).")
        return None

    # --- on-page ---
    if "title" in n and ("tag" in n or "meta" in n):
        pc = ctx.get("pages_crawled", 1)
        if pc < 2:
            return ("pass", "A title tag is present.") if ctx.get("title") \
                else ("fail", "The home page has no title tag.")
        miss, dup = ctx.get("missing_titles", 0), ctx.get("dup_title_pages", 0)
        bad = ctx.get("title_len_bad", 0)
        if miss:
            return ("fail", f"{miss} of the {pc} pages read have no title tag at all.")
        if dup:
            return ("fail", f"{dup} of the {pc} pages read share a title with another "
                            f"page — give each page its own.")
        if bad:
            return ("warn", f"{bad} of the {pc} titles read fall outside 15—65 characters, "
                            f"so Google will cut or pad them in results.")
        return ("pass", f"All {pc} pages read have a unique title of a sensible length.")
    if "meta description" in n:
        pc = ctx.get("pages_crawled", 1)
        if pc < 2:
            return ("pass", "A meta description is present on the home page.") \
                if ctx.get("meta_description") \
                else ("fail", "The home page is missing a meta description.")
        miss, dup = ctx.get("missing_metas", 0), ctx.get("dup_meta_pages", 0)
        bad = ctx.get("meta_len_bad", 0)
        if miss >= pc:
            return ("fail", f"None of the {pc} pages read carry a meta description.")
        if miss:
            return ("warn", f"{miss} of the {pc} pages read have no meta description, so "
                            f"Google writes its own snippet for them.")
        if dup:
            return ("warn", f"{dup} of the {pc} pages read share a meta description.")
        if bad:
            return ("warn", f"{bad} of the {pc} descriptions read fall outside 70—165 "
                            f"characters, the range Google actually shows.")
        return ("pass", f"All {pc} pages read have a unique description of a sensible "
                        f"length.")
    if "h1" in n or "heading structure" in n:
        pc = ctx.get("pages_crawled", 1)
        if ctx.get("h1_missing_pages") is None:
            return ("pass", "An H1 heading is present.") if ctx.get("h1_count", 0) >= 1 \
                else ("warn", "No H1 heading was found on the home page.")
        miss, multi = ctx["h1_missing_pages"], ctx.get("h1_multi_pages", 0)
        skip = ctx.get("heading_skip_pages", 0)
        if miss:
            return ("fail" if miss >= pc else "warn",
                    f"{miss} of the {pc} pages read have no H1 heading.")
        if multi:
            return ("warn", f"{multi} of the {pc} pages read have more than one H1 — "
                            f"keep one main heading per page.")
        if skip:
            return ("warn", f"{skip} of the {pc} pages read skip heading levels (e.g. H1 "
                            f"straight to H3), which muddles the page outline.")
        return ("pass", f"All {pc} pages read have a single H1 and headings in order.")
    # PageSpeed and mobile usability name "mobile" too; they measure other things.
    if "pagespeed score" in n:
        psi = ctx.get("psi")
        if not psi or psi.get("score") is None:
            return None
        sc = psi["score"]
        if sc >= 90:
            return ("pass", f"PageSpeed performance score {sc}/100 on mobile.")
        if sc >= 50:
            return ("warn", f"PageSpeed performance score {sc}/100 on mobile (needs improvement).")
        return ("fail", f"PageSpeed performance score {sc}/100 on mobile (poor).")
    if "mobile usability" in n:
        if not ctx.get("viewport"):
            return ("fail", "No viewport meta tag — phones render the desktop layout "
                            "zoomed out.")
        vc = (ctx.get("viewport_content") or "").lower().replace(" ", "")
        probs = []
        if "width=device-width" not in vc:
            probs.append("the viewport isn't width=device-width, so the layout won't fit "
                         "the screen")
        if re.search(r"user-scalable=(?:no|0)|maximum-scale=1(?:\.0+)?(?:[,;]|$)", vc):
            probs.append("pinch-zoom is disabled, which fails accessibility guidelines")
        if probs:
            return ("warn", "On the home page " + " and ".join(probs) + ".")
        return ("pass", "The viewport fits the device width and lets people zoom.")
    if ("mobile" in n or "responsive" in n or "viewport" in n) and "core web vitals" not in n:
        return ("pass", "A responsive viewport meta tag is present.") if ctx.get("viewport") \
            else ("fail", "No responsive viewport meta tag was found.")
    if "alt" in n and ("image" in n or "alt text" in n):
        tot = ctx.get("img_total_all") or ctx.get("img_total", 0)
        miss = ctx.get("img_missing_alt_all", 0) if ctx.get("img_total_all") else ctx.get("img_missing_alt", 0)
        if tot == 0:
            return None
        return ("pass", "All sampled images have alt text.") if miss == 0 \
            else ("warn", f"{miss} of {tot} images across your pages lack alt text.")
    if "x-default" in n and "hreflang" not in n:
        if not ctx.get("hreflang_pages"):
            return ("nd", "No hreflang annotations were found, so there is no locale "
                          "set for x-default to fall back from.")
        return ("pass", "An x-default entry is set for visitors no locale matches.") \
            if ctx.get("hreflang_xdefault") \
            else ("warn", "hreflang is set up but there is no x-default entry — visitors "
                          "outside your listed locales get no signposted version.")
    if "hreflang" in n:
        hp = ctx.get("hreflang_pages")
        if hp is None:
            return ("pass", "hreflang annotations are present.") if ctx.get("hreflang") else None
        if not hp:
            return ("nd", "No hreflang annotations were found on the pages read — these "
                          "are only needed for multi-language or multi-region sites.")
        langs = ctx.get("hreflang_langs") or []
        ls = ", ".join(langs[:4]) + ("…" if len(langs) > 4 else "")
        ok = ctx.get("hreflang_return_ok", 0)
        bad = ctx.get("hreflang_return_bad", 0)
        unk = ctx.get("hreflang_return_unknown", 0)
        if bad:
            return ("fail", f"{bad} hreflang link(s) across {ls} have no return tag — the "
                            f"page they point at doesn't point back, so Google ignores "
                            f"the pair.")
        if ok:
            extra = f" ({unk} more couldn't be read to check)" if unk else ""
            if not ctx.get("hreflang_xdefault"):
                return ("warn", f"{ok} hreflang pair(s) across {ls} return-link correctly"
                                f"{extra}, but no x-default entry is set.")
            return ("pass", f"{ok} hreflang pair(s) across {ls} return-link correctly, "
                            f"with an x-default set{extra}.")
        return ("nd", f"hreflang found on {hp} page(s) for {ls}, but none of the pages "
                      f"it points at could be read to verify return tags.")
    if "snippet" in n and "optim" in n:
        return ("pass", "Question headings and answer blocks are present to win snippets.") if (ctx.get("faq_found") or ctx.get("q_headings")) \
            else ("warn", "Add concise answers under question headings to win featured snippets.")

    # --- products / e-commerce (exact names: these must beat the generic
    #     schema matchers below, and go N/A when the site isn't a shop) ---
    if n in _PRODUCT_CHECKS:
        if not ctx.get("is_shop"):
            return ("na", "This site isn\u2019t an online store, so product checks don\u2019t apply.")
        need, label = _PRODUCT_CHECKS[n]
        if need is None:
            return ("pass", "Product structured data was found.") if ctx.get("product_schema") \
                else ("fail", "This looks like a store, but no Product schema was found \u2014 "
                              "shopping surfaces and AI product answers can\u2019t read it.")
        if not ctx.get("product_schema"):
            return ("fail", "There is no Product schema to carry " + label.lower() + ".")
        have = set(ctx.get("product_fields") or [])
        hit = [f for f in need if f in have]
        if len(hit) == len(need):
            return ("pass", label + " is present in your Product schema.")
        if hit:
            return ("warn", label + " is only partly filled in (missing: "
                    + ", ".join(f for f in need if f not in have) + ").")
        return ("fail", label + " is missing from your Product schema.")

    # --- schema types (specific first) ---
    # FAQPage, QAPage, HowTo and Article markup must describe content the page
    # really has, so each one only applies where that kind of content exists.
    if "faqpage" in n or ("faq" in n and "schema" in n):
        if "FAQPage" in types:
            return ("pass", "FAQPage schema was detected.")
        if ctx.get("faq_found"):
            return ("fail", "Your pages carry FAQ content but no FAQPage schema — Google "
                            "now shows FAQ rich results mainly for government and health "
                            "sites, but Bing and AI engines still read the markup.")
        return ("warn", "No FAQ content or FAQPage schema — add an FAQ section that "
                        "answers real customer questions, then mark it up.")
    if "qapage" in n or ("q&a" in n and "schema" in n):
        if "QAPage" in types:
            return ("pass", "QAPage schema was detected.")
        if ctx.get("qa_pages") == 0:
            return ("na", "No user question-and-answer pages were found — QAPage is only "
                          "for pages where people post a question and others answer; use "
                          "FAQPage for your own Q&A.")
        return ("fail", "You have question-and-answer pages but no QAPage schema.")
    if "howto" in n:
        if "HowTo" in types:
            return ("pass", "HowTo schema was detected.")
        if ctx.get("howto_pages") == 0:
            return ("na", "No step-by-step how-to pages were found, so HowTo markup "
                          "doesn't apply.")
        return ("warn", f"{ctx.get('howto_pages') or 'Some'} page(s) read as how-to guides but "
                        f"carry no HowTo schema. Google stopped showing HowTo rich results "
                        f"in 2023; Bing and AI engines still read the steps.")
    local_types = [t for t in types if engine.is_local_type(t)]
    if "localbusiness" in n and "organization" in n:
        if local_types or any(engine._is_org([t]) for t in types):
            return ("pass", f"{(local_types or [t for t in types if engine._is_org([t])])[0]} "
                            f"schema was detected.")
        return ("fail", "No Organization/LocalBusiness schema was found.")
    if "localbusiness" in n:
        if local_types:
            return ("pass", f"{local_types[0]} schema (a LocalBusiness type) was detected.")
        return ("fail", "No LocalBusiness schema (or a subtype like Dentist, Plumber or "
                        "Restaurant) was found.")
    if "breadcrumb" in n:
        return _has(types, "BreadcrumbList", "BreadcrumbList", soft=True)
    if "article" in n and "schema" in n:
        if any(t in types for t in engine._ARTICLE_TYPES):
            return ("pass", "Article/BlogPosting schema was detected.")
        ap = ctx.get("article_pages")
        if ap == 0:
            return ("na", "No blog posts or articles were found among the pages read, so "
                          "Article markup doesn't apply.")
        return ("warn", f"{ap or 'Some'} article page(s) carry no Article/BlogPosting schema "
                        f"— add it with headline, author and dates.")
    if "postaladdress" in n:
        addrs = ctx.get("postal_addresses")
        if addrs is None:
            return _has(types, "PostalAddress", "PostalAddress")
        if not addrs:
            return ("fail", "No PostalAddress schema was found.")
        need = ("streetAddress", "addressLocality", "postalCode", "addressCountry")
        best = max(addrs, key=lambda a: sum(k in a for k in need))
        miss = [k for k in need if k not in best]
        if miss:
            return ("warn", "Your PostalAddress is missing " + ", ".join(miss)
                    + " — Google matches the address field by field against your "
                      "Business Profile.")
        return ("pass", f"PostalAddress is complete ({best['addressLocality']}, "
                        f"{best['postalCode']}).")
    if ("organization" in n and "schema" in n) or "organization / person" in n or "entity markup" in n:
        if local_types or any(engine._is_org([t]) for t in types) or "Person" in types:
            return ("pass", "Organization/Person schema was detected.")
        return ("fail", "No Organization/Person schema was found.")
    if "local schema" in n:
        if local_types or "PostalAddress" in types or "GeoCoordinates" in types:
            return ("pass", "LocalBusiness / geo schema was detected.")
        return ("warn", "No LocalBusiness / geo schema was found.")
    if "sameas" in n and "authoritative" in n:
        urls = ctx.get("sameas_urls")
        if urls is None:
            return ("pass", "sameAs links were found in the structured data.") if ctx.get("sameas") \
                else ("fail", "No sameAs links were found.")
        strong = [u for u in urls if any(h in u.lower() for h in _AUTHORITY_HOSTS)]
        if strong:
            names = sorted({h.split(".")[0] for u in strong for h in _AUTHORITY_HOSTS
                            if h in u.lower()})
            return ("pass", f"sameAs points at {', '.join(names)} — the reference sources "
                            f"engines use to confirm who you are.")
        if urls:
            return ("warn", f"sameAs lists {len(urls)} profile(s), but none on Wikipedia, "
                            f"Wikidata, Crunchbase or Google's Knowledge Graph.")
        return ("fail", "No sameAs links were found in your structured data.")
    if "sameas" in n:
        urls = ctx.get("sameas_urls")
        if urls:
            return ("pass", f"{len(urls)} sameAs link(s) tie your entity to its other profiles.")
        return ("pass", "sameAs links were found in the structured data.") if ctx.get("sameas") \
            else ("fail", "No sameAs links were found.")
    if "json-ld" in n or "schema markup present" in n or "schema present" in n \
            or ("structured data" in n and "present" in n) or "jsonld" in n:
        return ("pass", "JSON-LD structured data was detected.") if ctx.get("schema_present") \
            else ("fail", "No JSON-LD structured data was found.")
    if "schema valid" in n or ("valid" in n and "rich results" in n):
        blocks = ctx.get("ld_blocks_all")
        if blocks is None:
            if not ctx.get("schema_present"):
                return ("fail", "There is no structured data to validate.")
            return ("pass", "The structured data parses without errors.") if ctx.get("schema_valid") \
                else ("warn", "Some structured data failed to parse.")
        if not blocks:
            return ("fail", "There is no structured data to validate.")
        pc, errs = ctx.get("pages_crawled", 1), ctx.get("ld_errors_all", 0)
        probs = ctx.get("ld_problems") or []
        if errs:
            return ("fail", f"{errs} of {blocks} JSON-LD blocks across the {pc} pages read "
                            f"aren't valid JSON, so engines ignore them entirely.")
        if probs:
            ex = "; ".join(f"{p} ({_short(u, 28)})" for u, p in probs[:2])
            return ("warn", f"{len(probs)} required-property problem(s) in your markup — "
                            f"{ex}. Google drops rich results for these.")
        return ("pass", f"All {blocks} JSON-LD blocks across the {pc} pages read parse and "
                        f"carry the properties Google requires for their types.")

    # --- per-engine AI citation ---
    if "cited in chatgpt" in n:
        return _ai(ctx, "chatgpt", "ChatGPT")
    if "cited in claude" in n:
        return _ai(ctx, "claude", "Claude")
    if "cited in perplexity" in n:
        return _ai(ctx, "perplexity", "Perplexity")
    if "cited in google ai" in n:
        return _ai_overview(ctx)
    if "cited in gemini" in n:
        return _ai(ctx, "gemini", "Gemini")

    # --- real signals from crawling the whole site ---
    if "geocoordinate" in n:
        if "GeoCoordinates" in types or "geo" in (ctx.get("local_fields") or []):
            return ("pass", "Latitude and longitude are marked up (GeoCoordinates).")
        return ("warn", "No GeoCoordinates — add geo with latitude and longitude to your "
                        "LocalBusiness so engines can place you on the map exactly.")
    if ("question" in n and "heading" in n) or "question-style" in n:
        return ("pass", "Question-style headings were found across your pages.") if ctx.get("q_headings") \
            else ("warn", "No question-style headings (H2/H3 ending with '?') were found.")
    if "sge" in n or "structured for ai" in n or "answer block" in n or "concise answer" in n \
            or ("ai overview" in n and "answer" in n) or ("generative" in n and "answer" in n):
        if ctx.get("faq_schema"):
            return ("pass", "FAQ/answer schema was found — AI can lift concise answers.")
        if ctx.get("faq_found"):
            return ("warn", "You have FAQ/answer content, but no FAQPage schema to reinforce it.")
        return ("fail", "No FAQ or concise answer blocks found for AI Overviews / generative search.")
    if ("faq" in n or "q&a" in n) and ("section" in n or "block" in n or "present" in n):
        return ("pass", "FAQ/Q&A content was found on your pages.") if ctx.get("faq_found") \
            else ("warn", "No FAQ/Q&A sections found — add them for answer engines.")
    if "table" in n and ("comparison" in n or "data" in n):
        return ("pass", "Data/comparison tables were found — LLMs paraphrase these well.") if ctx.get("has_table") \
            else ("warn", "No comparison/data tables were found.")
    if "click-to-call" in n or "click to call" in n:
        return ("pass", "A tap-to-call (tel:) link was found.") if ctx.get("tel_link") \
            else ("warn", "No click-to-call (tel:) link was found.")
    if "descriptive" in n and "link" in n:
        tot, gen = ctx.get("anchor_total", 0), ctx.get("anchor_generic", 0)
        if not tot:
            return None
        if gen > tot * 0.15:
            return ("warn", f"{gen} of {tot} internal links say things like “click here” "
                            f"or “read more” — anchor text is how a model learns what "
                            f"the target page is about.")
        return ("pass", f"Internal link text is descriptive ({gen} of {tot} generic).")
    if "internal link" in n:
        il, pc = ctx.get("internal_links", 0), ctx.get("pages_crawled", 1)
        if pc < 3 or ctx.get("thin_inbound") is None:
            return ("pass", f"{il} internal links were found on the home page.") if il >= 5 \
                else ("warn", f"Only {il} internal links found — add more contextual links.")
        thin, avg = ctx.get("thin_inbound", 0), ctx.get("avg_outlinks", 0)
        pool = max(pc - 1, 1)
        if thin > pool * 0.25:
            verb = "is" if thin == 1 else "are"
            return ("warn", f"{thin} of the {pool} pages read {verb} linked from at most "
                            f"one other page — spread internal links wider so ranking "
                            f"signals reach them.")
        return ("pass", f"Pages are well cross-linked — {avg} internal links per page "
                        f"on average, {thin} of {pool} with a single link in.")
    if "chunkable" in n:
        return ("pass", "Clear H2/H3 headings help LLMs chunk your content.") if ctx.get("h2_count", 0) >= 2 \
            else ("warn", "Add clear H2/H3 headings so content is easy to chunk.")
    if "wikipedia" in n or "wikidata" in n:
        return ("pass", "Links to Wikipedia/Wikidata were found.") if ctx.get("wiki_link") \
            else ("warn", "No Wikipedia/Wikidata references — these are strong AI citation signals.")
    if "expert author" in n or "e-e-a-t" in n or ("author" in n and "bio" in n):
        if ctx.get("author_markup") is None:
            return ("pass", "Author/byline signals were found.") if ctx.get("author_signal") \
                else ("warn", "No clear author bylines found — add author names and bios.")
        if ctx["author_markup"]:
            return ("pass", "Authors are marked up (author/Person schema, rel=author or "
                            "author pages), so engines can tie content to real people.")
        if not ctx.get("article_pages"):
            return ("pass" if ctx.get("byline") else "warn",
                    "Named people appear on the site." if ctx.get("byline") else
                    "No people are named anywhere — an About or team page with real "
                    "names and credentials builds trust.")
        if ctx.get("byline"):
            return ("warn", "Articles show bylines, but no author/Person schema or author "
                            "pages back them up — add author pages with credentials.")
        return ("fail", f"{ctx['article_pages']} article page(s) name no author — answer "
                        f"engines favour content they can attribute to an expert.")

    # --- content depth / retrievability ---
    if "thin content" in n or "in-depth" in n or "content depth" in n or ("thin" in n and "content" in n):
        pc = ctx.get("pages_crawled", 1)
        if pc < 2 or ctx.get("thin_pages") is None:
            wc = ctx.get("word_count", 0)
            return ("pass", f"The home page has ~{wc} words.") if wc >= 600 \
                else ("warn", f"The home page is thin (~{wc} words).")
        thin = ctx["thin_pages"]
        if not thin:
            return ("pass", f"All {pc} pages read carry 300+ words (average "
                            f"~{ctx.get('avg_word_count', 0)}).")
        return ("fail" if thin > pc / 2 else "warn",
                f"{thin} of the {pc} pages read have under 300 words, navigation included "
                f"— expand them, merge them, or noindex them.")
    if "content in html" in n or "js-only" in n or "javascript" in n or "script-only" in n:
        wc = ctx.get("word_count", 0)
        return ("pass", "Key content is present in the HTML without running JavaScript.") if wc >= 120 \
            else ("warn", "Very little text in the raw HTML — content may be JavaScript-only.")
    if "nap" in n and ("crawlable" in n or "text" in n):
        if not (ctx.get("site_phones") or ctx.get("has_phone")):
            return ("warn", "No phone number was found in crawlable page text — if it is "
                            "only in an image, engines can't read it.")
        addr = [a.get("postalCode") for a in ctx.get("postal_addresses") or [] if a.get("postalCode")]
        g = ctx.get("gbp") or {}
        pc_ = addr[0] if addr else _postcode(g.get("address"))
        if pc_ and not _on_pages(ctx, pc_):
            return ("warn", f"Your phone number is in the page text, but your postcode {pc_} "
                            f"isn't — write the full address out, not only in schema or a map.")
        return ("pass", "Your phone number" + (" and address are" if pc_ else " is")
                + " written in crawlable page text.")

    # --- analytics, conversion, security & migration plumbing ---
    if "ga4" in n or ("analytics" in n and "4" in n):
        if ctx.get("ga4"):
            return ("pass", "Google Analytics 4 (gtag) is installed.")
        if ctx.get("gtm"):
            return ("warn", "Google Tag Manager is present, but no GA4 tag was detected.")
        return ("fail", "No Google Analytics 4 tag was found on your pages.")
    if "conversion tracking" in n:
        if ctx.get("conversion"):
            return ("pass", "Conversion/event tracking calls were found.")
        if ctx.get("ga4") or ctx.get("gtm") or ctx.get("pixel"):
            return ("warn", "Analytics is installed, but no conversion events are fired.")
        return ("fail", "No conversion tracking was detected.")
    if "security" in n:
        wr = ctx.get("web_risk")
        if wr and wr.get("threats"):
            kinds = ", ".join(t.lower().replace("_", " ") for t in wr["threats"])
            return ("fail", f"Google Web Risk lists this site for {kinds} — browsers "
                            f"warn visitors away until it is cleaned up and reviewed.")
        tail = " Not on Google’s malware or phishing lists." if wr is not None else \
            " Malware and phishing listings not checked (add WEB_RISK_API_KEY)."
        if not ctx.get("https"):
            return ("fail", "The site is not served over HTTPS." + tail)
        miss = [lbl for lbl, ok in (("HSTS", ctx.get("hsts")), ("CSP", ctx.get("csp")),
                                    ("X-Content-Type-Options", ctx.get("nosniff")),
                                    ("clickjacking protection", ctx.get("frame_guard")))
                if not ok]
        if not miss:
            return ("pass", "HTTPS plus HSTS, CSP and anti-clickjacking headers are all set." + tail)
        if len(miss) >= 3:
            return ("warn", "HTTPS is on, but these security headers are missing: "
                            + ", ".join(miss) + "." + tail)
        return ("pass", "HTTPS and most security headers are set (missing: "
                + ", ".join(miss) + ")." + tail)
    if "migration" in n:
        hops = ctx.get("redirect_hops", 0)
        if hops == 0:
            return ("pass", "Your URL resolves directly, with no redirect hops.")
        if hops == 1:
            return ("pass", "One clean redirect hop to the final URL.")
        return ("warn", f"{hops} redirect hops before the final URL \u2014 collapse them to one.")
    if "render-blocking" in n or "render blocking" in n:
        b = ctx.get("blocking_max")
        if b is None:
            return None
        if b <= 3:
            return ("pass", f"Only {b} render-blocking resource(s) in the page head.")
        if b <= 8:
            return ("warn", f"{b} render-blocking scripts/stylesheets in the head \u2014 defer the non-critical ones.")
        return ("fail", f"{b} render-blocking resources in the head are delaying first paint.")

    # --- outbound link profile ---
    if "nofollow" in n or ("paid" in n and "ugc" in n):
        u = ctx.get("unmarked_paid_all", 0)
        return ("pass", "No undisclosed paid or affiliate links were found.") if u == 0 \
            else ("warn", f"{u} affiliate-looking link(s) lack rel=\"sponsored\" or rel=\"nofollow\".")
    if "credible source" in n:
        c = ctx.get("credible_out_all", 0)
        if c >= 3:
            return ("pass", f"{c} outbound links to credible sources (.gov / .edu / reference sites).")
        if c:
            return ("warn", f"Only {c} outbound citation(s) to credible sources.")
        return ("fail", "No outbound citations to credible sources \u2014 these strengthen AI trust.")
    if "social presence" in n or "brand mention" in n:
        s = ctx.get("socials") or []
        names = ", ".join(x.split(".")[0] for x in s[:5])
        if len(s) >= 3:
            return ("pass", f"Linked social profiles: {names}.")
        if s:
            return ("warn", f"Only {names} linked \u2014 add your other official profiles.")
        return ("fail", "No social profile links were found on your site.")

    # --- reviews: the Google Business Profile's, because Google ignores review
    #     stars a business marks up about itself ---
    if "average rating" in n or "review" in n:
        g, nd = _gbp(ctx)
        if nd:
            return nd
        if not g:
            return ("nd", "No Business Profile was found, so there are no Google reviews to "
                          "read \u2014 see the Business Profile check.")
        rating, count = g.get("rating"), g.get("reviews") or 0
        if "average rating" in n:
            if rating is None:
                return ("nd", "Your Business Profile shows no rating yet.")
            if rating >= 4.5:
                return ("pass", f"{rating}\u2605 average on Google from {count} reviews.")
            if rating >= 4.0:
                return ("warn", f"{rating}\u2605 average on Google \u2014 listings above 4.5 win "
                                f"noticeably more calls and clicks.")
            return ("fail", f"{rating}\u2605 average on Google is low enough to cost you customers.")
        if count >= 50:
            return ("pass", f"{count} Google reviews on your Business Profile.")
        return ("warn" if count >= 10 else "fail",
                f"Only {count} Google review(s) on your Business Profile \u2014 review volume is "
                f"one of the strongest local-pack signals. Ask every happy customer.")

    # --- NAP: consistent across the site, and matching the Business Profile ---
    if "nap" in n and "consistency" in n:
        pages = ctx.get("phone_pages", 0)
        if not pages:
            return ("fail", "No phone number was found on any page \u2014 add consistent contact details.")
        variants, dom = ctx.get("phone_variants", 0), ctx.get("phone_dominant", 0)
        listings = ctx.get("gbp_listings") or []
        if len(listings) >= 2:
            # One number per location is right; what matters is that each
            # location's profile number is one the site shows.
            site = set(ctx.get("site_phones") or [])
            known = [l for l in listings if l.get("phone")]
            off = [l for l in known if re.sub(r"\D", "", l["phone"])[-10:] not in site]
            if off:
                return ("fail" if len(off) > len(known) / 2 else "warn",
                        f"{len(off)} of your {len(listings)} location profiles list a phone number "
                        f"the site doesn't show ({off[0].get('title')}: {off[0]['phone']}).")
            how = (f"and all {len(known)} profile phone numbers appear on the site" if known
                   else "with one number per location on the site")
            return ("pass", f"{len(listings)} locations each have a Business Profile, {how}.")
        if variants > 1 and dom < 0.6:
            return ("fail", f"{variants} different phone numbers across {pages} pages \u2014 your NAP is inconsistent.")
        g, nd = _gbp(ctx)
        if g:
            gp = re.sub(r"\D", "", g.get("phone") or "")[-10:]
            if gp and gp not in (ctx.get("site_phones") or []):
                return ("fail", f"Your Business Profile lists {g['phone']}, which doesn't appear "
                                f"on your site \u2014 make the numbers match.")
            pc_ = _postcode(g.get("address"))
            if pc_ and not _on_pages(ctx, pc_):
                return ("warn", f"Your Business Profile's postcode {pc_} doesn't appear on the "
                                f"pages read \u2014 show the same address on the site.")
        if variants > 1:
            return ("warn", f"{variants} different phone numbers across your pages \u2014 one dominates, "
                            "but inconsistent NAP still confuses search engines.")
        if g:
            return ("pass", f"Your site and Business Profile show the same phone number"
                            f"{' and postcode' if _postcode(g.get('address')) else ''}.")
        tail = "" if nd is None else " (Business Profile not compared \u2014 that needs SERPER_API_KEY on a deep scan.)"
        return ("pass", f"The same phone number appears on all {pages} page(s) that show "
                        f"contact details.{tail}")

    # --- local relevance, inferred from the pages we crawled ---
    if "local keyword" in n or "local content" in n or "location page" in n \
            or ("service" in n and "page" in n) or "landing page" in n:
        hits, generic, tokens = _location_pages(ctx)
        if not tokens:
            return ("warn", "No location set for this site \u2014 add one so local pages can be checked.")
        if hits:
            return ("pass", f"{len(hits)} page(s) target your location ({', '.join(tokens[:2])}).")
        if generic:
            return ("warn", "You have contact/location pages, but none of them name your target location.")
        return ("fail", f"No page mentions {tokens[0]} \u2014 add location-specific landing pages.")

    # --- geo / service-area markup ---
    if "areaserved" in n or "service-area" in n or "service area" in n:
        if ctx.get("area_served"):
            return ("pass", "areaServed is declared in your structured data.")
        if ctx.get("postal_addresses") or (ctx.get("gbp") or {}).get("address"):
            return ("na", "You have a street address customers visit; areaServed is "
                          "optional for a storefront business.")
        return ("warn", "No areaServed markup and no street address \u2014 declare the areas "
                        "you actually serve.")
    if "geotag" in n:
        return ("warn", "Geo meta tags are present; search engines ignore them \u2014 rely on NAP, "
                        "schema and content instead.") if ctx.get("geo_meta") \
            else ("pass", "You aren\u2019t relying on deprecated geo meta tags.")

    # --- compliance & accessibility ---
    if "privacy" in n:
        if ctx.get("privacy_link") and ctx.get("cookie_banner"):
            return ("pass", "A privacy policy is linked and a cookie/consent notice is present.")
        if ctx.get("privacy_link"):
            return ("warn", "A privacy policy is linked, but no cookie/consent notice was detected.")
        return ("fail", "No privacy policy link was found.")
    if "accessibility" in n or "wcag" in n:
        probs = []
        if not ctx.get("lang_attr"):
            probs.append("missing <html lang>")
        if not ctx.get("a11y_forms"):
            probs.append("unlabelled form fields")
        tot = ctx.get("img_total_all", 0)
        if tot and ctx.get("img_missing_alt_all", 0) > tot * 0.1:
            probs.append(f"{ctx['img_missing_alt_all']} images without alt text")
        if not ctx.get("skip_link"):
            probs.append("no skip-to-content link")
        if not probs:
            return ("pass", "Basic accessibility checks pass: lang, labels, alt text and a skip link.")
        if len(probs) >= 3:
            return ("fail", "Accessibility problems: " + "; ".join(probs) + ".")
        return ("warn", "Accessibility gaps: " + "; ".join(probs) + ".")

    # --- answer-first structure, entity clarity, freshness honesty ---
    if "answer-first" in n or "direct answer" in n or "summary on top" in n:
        return ("pass", "A concise summary paragraph follows your main heading.") if ctx.get("answer_first") \
            else ("warn", "No short answer paragraph directly after the H1 \u2014 lead with a 2\u20133 sentence summary.")
    if "speakable" in n:
        if ctx.get("speakable"):
            return ("pass", "speakable markup was found.")
        if "NewsArticle" not in (ctx.get("schema_types_all") or []):
            return ("na", "Google only reads speakable on news articles, and this site "
                          "publishes none.")
        return ("warn", "Your news articles carry no speakable markup \u2014 mark up the "
                        "sentences Google Assistant should read aloud.")
    if "self-contained" in n:
        mn = ctx.get("min_word_count")
        if mn is None:
            return None
        return ("pass", f"Every page we read stands on its own (the thinnest has ~{mn} words).") if mn >= 300 \
            else ("warn", f"Your thinnest page has only ~{mn} words \u2014 LLMs retrieve single pages, "
                          "so each one needs its own context.")
    if "entity reference" in n:
        types = ctx.get("schema_types_all") or []
        if ctx.get("sameas") and types:
            return ("pass", "Entities are declared in schema and linked with sameAs.")
        if types:
            return ("warn", "Schema entities exist, but no sameAs links tie them to known profiles.")
        return ("fail", "No entity markup \u2014 AI engines can\u2019t tell what your brand refers to.")
    if "comprehensiveness" in n:
        pc, avg = ctx.get("pages_crawled", 1), ctx.get("avg_word_count", 0)
        if pc >= 5 and avg >= 600:
            return ("pass", f"{pc} pages averaging ~{avg} words cover the topic in depth.")
        if avg < 300:
            return ("fail", f"Pages average only ~{avg} words \u2014 too thin to be comprehensive.")
        return ("warn", f"{pc} pages averaging ~{avg} words \u2014 add depth and supporting pages.")
    if "honest" in n:
        sm, seen = ctx.get("sitemap_lastmod_year", 0), ctx.get("fresh_year", 0)
        if not sm and not seen:
            return ("warn", "No lastmod dates in your sitemap and no visible dates on your pages.")
        if sm and seen and sm - seen >= 1:
            return ("warn", f"Your sitemap claims {sm} but the newest dated content is {seen} \u2014 "
                            "don\u2019t bump lastmod without a real edit.")
        if seen:
            return ("pass", f"Visible content dates ({seen}) line up with your sitemap.")
        return ("warn", "Your sitemap has lastmod dates, but no page shows a visible published/updated date.")

    # --- Core Web Vitals (PageSpeed) ---
    psi = ctx.get("psi")
    if "cumulative layout shift" in n:
        if not psi or psi.get("cls") is None:
            return None
        cls = psi["cls"]
        if cls <= 0.1:
            return ("pass", f"CLS {cls:.2f} on mobile (good).")
        if cls <= 0.25:
            return ("warn", f"CLS {cls:.2f} on mobile (needs improvement).")
        return ("fail", f"CLS {cls:.2f} on mobile (poor) \u2014 reserve space for images and embeds.")
    if "interaction to next paint" in n:
        if not psi or psi.get("inp") is None:
            return None
        inp = psi["inp"]
        if inp <= 0.2:
            return ("pass", f"INP {int(inp * 1000)}ms from real users (good).")
        if inp <= 0.5:
            return ("warn", f"INP {int(inp * 1000)}ms from real users (needs improvement).")
        return ("fail", f"INP {int(inp * 1000)}ms from real users (poor).")
    if "core web vitals" in n or "lcp" in n:
        if psi and psi.get("lcp") is not None:
            lcp = psi["lcp"]
            if lcp <= 2.5:
                return ("pass", f"LCP {lcp:.1f}s on mobile (good).")
            if lcp <= 4:
                return ("warn", f"LCP {lcp:.1f}s on mobile (needs improvement).")
            return ("fail", f"LCP {lcp:.1f}s on mobile (poor).")
        return None

    # --- SERP features & rankings (serper.dev) ---
    serp = ctx.get("serp")
    if serp is not None:
        q = serp.get("query") or "your main query"
        if "featured snippet" in n:
            if serp.get("featured_snippet_is_you"):
                return ("pass", f"You hold the featured snippet for \u201c{q}\u201d.")
            if not serp.get("featured_snippet"):
                return ("nd", f"No featured snippet shows for \u201c{q}\u201d, so there is none "
                              f"to own.")
            return ("fail", f"A featured snippet shows for \u201c{q}\u201d, but it quotes "
                            f"another site.")
        if "ai overview" in n or "overviews" in n:
            return ("warn", "An AI Overview shows for your main query \u2014 optimise to be cited in it.") if serp.get("ai_overview") \
                else ("pass", "No AI Overview is competing for your main query.")
        if "people also ask" in n or "(paa)" in n:
            qs, mine = serp.get("paa_questions") or [], serp.get("paa_you") or []
            if not serp.get("paa"):
                return ("nd", f"No People Also Ask box shows for \u201c{q}\u201d.")
            if mine:
                return ("pass", f"Your site answers {len(mine)} of the {len(qs)} People Also "
                                f"Ask questions for \u201c{q}\u201d (\u201c{mine[0]}\u201d).")
            ex = f" \u2014 e.g. \u201c{qs[0]}\u201d" if qs else ""
            return ("warn", f"A People Also Ask box shows for \u201c{q}\u201d, but none of its "
                            f"answers come from your site{ex}.")
        if "sitelink" in n:
            return ("pass", "Your result shows sitelinks.") if serp.get("sitelinks") \
                else ("warn", "Your result doesn\u2019t show sitelinks yet.")
        if "knowledge panel" in n or "knowledge graph" in n:
            kg = ctx.get("serp_brand") or serp
            brand = ctx.get("brand") if ctx.get("serp_brand") else q
            if kg.get("kg_is_you"):
                return ("pass", f"Searching \u201c{brand}\u201d shows a knowledge panel that "
                                f"links to your site.")
            if kg.get("knowledge_panel"):
                return ("warn", f"Searching \u201c{brand}\u201d shows a knowledge panel for "
                                f"\u201c{kg.get('kg_title') or 'another entity'}\u201d, not one "
                                f"that links to you.")
            return ("warn", f"No knowledge panel shows when people search \u201c{brand}\u201d.")
        if "bot" not in n and "local pack" not in n \
                and any(w in n for w in ("ranking", "rank ", "position", "page 1",
                                         "first page", "top 10", "serp position",
                                         "keyword rank")):
            pos = serp.get("position")
            if pos:
                return ("pass", f"You rank #{pos} on Google for your main query.") if serp.get("page1") \
                    else ("warn", f"You rank #{pos} for your main query (past page 1).")
            return ("fail", "You\u2019re not in the top results for your main query.")

    return None


# Exact check name -> (required JSON-LD properties, human label)
_PRODUCT_CHECKS = {
    "product schema present": (None, "Product schema"),
    "price & currency in schema": (("price", "priceCurrency"), "Price and currency"),
    "availability / stock status": (("availability",), "Stock availability"),
    "product identifiers (sku / gtin / mpn)": (("sku",), "A product identifier"),
    "brand in product schema": (("brand",), "Brand"),
    "product ratings & reviews": (("aggregateRating",), "Ratings and reviews"),
    "shipping details in schema": (("shippingDetails",), "Shipping details"),
    "return policy in schema": (("hasMerchantReturnPolicy",), "A merchant return policy"),
    "product images in schema": (("image",), "Product images"),
}


# --- crawling & indexing ----------------------------------------------------- #
def _ev_sitemap_health(ctx):
    if not ctx.get("sitemap_exists"):
        return ("nd", "There is no sitemap whose URLs could be tested.")
    tested = ctx.get("sitemap_probed")
    if not tested:
        return ("nd", "Run a deep scan to load the URLs your sitemap lists.")
    broken, redir = ctx.get("sitemap_broken") or [], ctx.get("sitemap_redirects") or []
    noidx = ctx.get("noindex_in_sitemap") or []
    if broken or noidx:
        parts = []
        if broken:
            parts.append(f"{len(broken)} of {tested} tested return an error "
                         f"({_short(broken[0])})")
        if noidx:
            parts.append(f"{len(noidx)} carry noindex ({_short(noidx[0])})")
        return ("fail", "Your sitemap lists pages Google can't index: " + "; ".join(parts)
                + ". A sitemap should hold only live, indexable URLs.")
    if redir:
        return ("warn", f"{len(redir)} of {tested} sitemap URLs tested redirect "
                        f"({_short(redir[0])}) — list the final URL instead.")
    return ("pass", f"All {tested} sitemap URLs tested load directly, and none of the "
                    f"sitemap pages read carry noindex.")


def _ev_soft404(ctx):
    s = ctx.get("soft404")
    if not s:
        return None
    st = s["status"]
    if st in (404, 410):
        return ("pass", f"A made-up URL returns {st}, so missing pages drop out of the index "
                        f"cleanly.")
    if 200 <= st < 300 and s.get("to_home"):
        return ("fail", "A made-up URL redirects to the home page — Google treats that "
                        "as a soft 404 and wastes crawl budget on it. Return 404 instead.")
    if 200 <= st < 300:
        return ("fail", "A made-up URL returns 200 OK — every mistyped link becomes an "
                        "indexable duplicate page (a soft 404). Return 404 instead.")
    if st >= 500:
        return ("warn", f"A made-up URL returns a {st} server error instead of 404.")
    return ("warn", f"A made-up URL returns {st} instead of 404.")


def _ev_gsc_index(ctx):
    g = ctx.get("gsc")
    if not g:
        return ("nd", "Connect Google Search Console to see which pages Google has indexed.")
    if g.get("verified") is False:
        return ("nd", "This site isn't a verified property in your Search Console.")
    rows = ctx.get("gsc_index")
    if rows is None:
        return ("nd", "Index status is read from Search Console on the deep scan.")
    if not rows:
        return ("nd", "Search Console's URL Inspection didn't answer for any page tested.")
    out = [r for r in rows if not r["indexed"]]
    if not out:
        return ("pass", f"All {len(rows)} pages inspected are indexed in Google "
                        f"(Search Console URL Inspection).")
    states = Counter(r["state"] for r in out).most_common(2)
    why = "; ".join(f"{st} ×{c}" for st, c in states)
    return ("fail" if len(out) > len(rows) * 0.2 else "warn",
            f"{len(out)} of {len(rows)} pages inspected aren't indexed — {why} "
            f"(e.g. {_short(out[0]['url'])}).")


# --- technical --------------------------------------------------------------- #
def _host(u):
    p = urllib.parse.urlsplit(u or "")
    return f"{p.scheme}://{p.netloc}"


def _ev_host_variants(ctx):
    v = ctx.get("host_variants")
    if v is None:
        return None
    main = _host(ctx.get("final_url"))
    dup = [_host(u) for u, o in v if o == "duplicate"]
    if dup:
        return ("fail", f"{' and '.join(dup)} load{'s' if len(dup) == 1 else ''} without "
                        f"redirecting to {main} — Google sees two copies of the site. "
                        f"301 them to one version.")
    moved = [_host(u) for u, o in v if o == "redirects"]
    if moved:
        return ("pass", f"{' and '.join(moved)} redirect to {main}, so there is one "
                        f"version of the site.")
    return ("pass", f"Only {main} answers — the other versions don't load, so there "
                    f"is no duplicate copy.")


def _ev_mixed(ctx):
    if not ctx.get("https"):
        return ("nd", "The site isn't on HTTPS yet, so mixed content doesn't apply.")
    act, pas = ctx.get("mixed_active_all"), ctx.get("mixed_passive_all")
    if act is None:
        return None
    pc, mp = ctx.get("pages_crawled", 1), ctx.get("mixed_pages", 0)
    if act:
        return ("fail", f"{act} script, stylesheet or iframe URL(s) on {mp} of {pc} pages "
                        f"load over http:// — browsers block them, breaking the page.")
    if pas:
        return ("warn", f"{pas} image or media URL(s) on {mp} of {pc} pages load over "
                        f"http:// — browsers flag the page as not fully secure.")
    return ("pass", f"No http:// resources on the {pc} HTTPS pages read.")


def _ev_ttfb(ctx):
    t = ctx.get("ttfb")
    if t is None:
        return None
    ms = int(t * 1000)
    note = "one request from SAGEO's server; Google's target is under 800ms"
    if t <= 0.8:
        return ("pass", f"The home page started answering in {ms}ms ({note}).")
    if t <= 1.8:
        return ("warn", f"The home page took {ms}ms to start answering ({note}) — "
                        f"look at hosting, caching and server-side work.")
    return ("fail", f"The home page took {ms}ms to start answering ({note}) — every "
                    f"other speed metric waits on this.")


def _ev_compression(ctx):
    if "headers" not in ctx:
        return None
    enc = ctx.get("content_encoding")
    if enc:
        return ("pass", f"HTML is sent {enc}-compressed.")
    size = len((ctx.get("html") or "").encode("utf-8"))
    if size < 2048:
        return ("pass", "The page is small enough that compression makes no difference.")
    return ("warn", f"The {round(size / 1024)}KB home page is sent uncompressed — "
                    f"turn on gzip or brotli on the server or CDN.")


def _ev_favicon(ctx):
    f = ctx.get("favicon")
    if f is None:
        return None
    if f == "declared":
        return ("pass", "A favicon is declared — Google shows it beside your results.")
    if f == "default":
        return ("pass", "/favicon.ico loads, though no <link rel=\"icon\"> declares it.")
    return ("warn", "No favicon — Google shows a blank globe beside your results.")


# --- on-page & content ------------------------------------------------------- #
def _ev_open_graph(ctx):
    miss = ctx.get("og_missing_pages")
    if miss is None:
        return None
    pc = ctx.get("pages_crawled", 1)
    if not miss:
        return ("pass", f"All {pc} pages read carry og:title and og:image, so shared links "
                        f"show a preview card.")
    if miss >= pc:
        return ("warn", f"None of the {pc} pages read have og:title and og:image — "
                        f"links shared in social and chat apps show no preview.")
    return ("warn", f"{miss} of the {pc} pages read lack og:title or og:image.")


def _ev_cannibal(ctx):
    g = ctx.get("gsc") or {}
    if not g.get("verified") or g.get("cannibal") is None:
        return ("nd", "Connect Google Search Console and run a deep scan — this is read "
                      "from which of your pages Google shows for each search.")
    chk = g.get("cannibal_checked", 0)
    if not chk:
        return ("nd", "Too few search impressions in the last 28 days to judge.")
    c = g["cannibal"]
    if not c:
        return ("pass", f"Each of your {chk} main searches is served by one page.")
    ex = c[0]
    return ("fail" if len(c) >= 5 else "warn",
            f"{len(c)} of {chk} searches split their impressions across two or more of "
            f"your pages — e.g. “{ex['query']}” → "
            f"{', '.join(_short(p, 30) for p in ex['pages'][:2])}. Merge or differentiate them.")


# --- backlinks (DataForSEO) -------------------------------------------------- #
def _links(ctx):
    """(backlink data, None) or (None, the "not measured" verdict to return)."""
    b = ctx.get("backlinks")
    if b is None:
        return None, ("nd", "Backlink checks read DataForSEO on a deep scan — they need "
                            "an active plan and a connected DataForSEO account.")
    if b.get("error"):
        return None, ("nd", b["error"])
    return b, None


def _ev_ref_domains(ctx):
    b, nd = _links(ctx)
    if nd:
        return nd
    s = b.get("summary") or {}
    rd = s.get("referring_domains")
    if rd is None:
        return ("nd", "DataForSEO returned no referring-domain count for this site.")
    bl = s.get("backlinks") or 0
    if rd == 0:
        return ("fail", "DataForSEO finds no other site linking to you — links remain "
                        "one of Google's strongest ranking signals.")
    if rd < 10:
        return ("warn", f"Only {rd} sites link to you ({bl} backlinks) — earn links "
                        f"from a wider set of sites.")
    return ("pass", f"{rd} referring domains send {bl} backlinks to your site.")


def _ev_spam(ctx):
    b, nd = _links(ctx)
    if nd:
        return nd
    sp = (b.get("summary") or {}).get("backlinks_spam_score")
    if sp is None:
        return ("nd", "DataForSEO returned no spam score for this site's backlinks.")
    risky = sum(1 for d in b.get("referring_domains") or [] if (d.get("spam") or 0) >= 60)
    extra = f" {risky} of your top referring domains score 60+." if risky else ""
    if sp >= 60:
        return ("fail", f"DataForSEO spam score {sp}/100 for your backlinks.{extra} Review "
                        f"them — disavow only links you bought or that drew a manual action.")
    if sp >= 30:
        return ("warn", f"DataForSEO spam score {sp}/100 for your backlinks.{extra}")
    return ("pass", f"DataForSEO spam score {sp}/100 — the link profile looks clean.{extra}")


def _ev_anchors(ctx):
    b, nd = _links(ctx)
    if nd:
        return nd
    an = [a for a in b.get("anchors") or [] if a.get("backlinks")]
    total = sum(a["backlinks"] for a in an)
    if not total:
        return ("nd", "DataForSEO returned no anchor text for this site's backlinks.")
    dom = engine.domain_name(ctx.get("final_url") or "")
    brand = dom.split(".")[0]

    def branded(t):
        flat = t.replace(" ", "").replace("-", "")
        return dom in t or t.startswith(("http", "www.")) or (len(brand) >= 4 and brand in flat)

    kw = [(a["anchor"], a["backlinks"]) for a in an
          if (a.get("anchor") or "").strip()
          and not branded(a["anchor"].strip().lower())
          and a["anchor"].strip().lower() not in engine._GENERIC_ANCHORS]
    brand_share = round(100 * sum(a["backlinks"] for a in an
                                  if branded((a.get("anchor") or "").strip().lower())) / total)
    if kw:
        top, cnt = max(kw, key=lambda x: x[1])
        share = round(100 * cnt / total)
        if share > 30:
            return ("warn", f"“{top}” is the anchor on {share}% of your top "
                            f"backlinks — a keyword pattern this strong looks built, not "
                            f"earned.")
        return ("pass", f"Anchor text is varied — {brand_share}% branded or bare URL, "
                        f"top keyword anchor at {share}%.")
    return ("pass", f"Anchor text is natural — {brand_share}% branded or bare URL, no "
                    f"keyword-stuffed anchors.")


def _ev_broken_backlinks(ctx):
    b, nd = _links(ctx)
    if nd:
        return nd
    br = (b.get("summary") or {}).get("broken_backlinks")
    if br is None:
        return ("nd", "DataForSEO returned no broken-backlink count for this site.")
    if not br:
        return ("pass", "No backlinks point at broken pages on your site.")
    return ("warn", f"{br} backlinks point at pages on your site that return errors — "
                    f"301 those URLs to the closest live page to keep the link value.")


def _ev_link_growth(ctx):
    b, nd = _links(ctx)
    if nd:
        return nd
    months = sorted(b.get("new_lost") or [], key=lambda r: r.get("date") or "")[-3:]
    if not months:
        return ("nd", "DataForSEO returned no new/lost link history for this site.")
    new = sum(r.get("new_domains") or 0 for r in months)
    lost = sum(r.get("lost_domains") or 0 for r in months)
    if lost > new and lost >= 5:
        return ("warn", f"You lost {lost} referring domains and gained {new} over the last "
                        f"3 months — find out which links went, and why.")
    return ("pass", f"+{new} / −{lost} referring domains over the last 3 months.")


# --- answer engines ---------------------------------------------------------- #
# Reference sources a sameAs can point at that engines use to confirm an entity.
_AUTHORITY_HOSTS = ("wikipedia.org", "wikidata.org", "crunchbase.com", "g.co/kgs",
                    "google.com/search?kgmid", "britannica.com", "imdb.com", "musicbrainz.org")
_STOP = set("a an and are can do does for from how i in is it my of on or should the to "
            "what when where which who why will with you your".split())


def _ev_snippets_allowed(ctx):
    pc = ctx.get("pages_crawled", 1)
    if ctx.get("x_robots_nosnippet"):
        return ("fail", "The home page sends X-Robots-Tag: nosnippet — Google can't quote "
                        "it in a featured snippet or an AI Overview.")
    urls = ctx.get("nosnippet_urls")
    if urls is None:
        return None
    if urls:
        return ("fail", f"{len(urls)} of the {pc} pages read carry nosnippet "
                        f"({_short(urls[0])}) — Google won't quote them in snippets or "
                        f"AI Overviews.")
    lim = min([x for x in (ctx.get("max_snippet_min"), ctx.get("x_robots_max_snippet"))
               if x is not None], default=None)
    if lim is not None and lim < 160:
        return ("fail" if lim < 50 else "warn",
                f"max-snippet:{lim} caps how much Google may quote — too short for a "
                f"featured snippet or an AI Overview answer.")
    dn = ctx.get("data_nosnippet_all", 0)
    if dn:
        return ("warn", f"{dn} element(s) are hidden from snippets with data-nosnippet "
                        f"— make sure none of them hold your answers.")
    return ("pass", f"None of the {pc} pages read block or cap snippets, so Google may quote "
                    f"them in snippets and AI Overviews.")


def _ev_concise_answers(ctx):
    qs = ctx.get("q_count_all")
    if qs is None:
        return None
    if not qs:
        return ("nd", "No question headings were found, so there are no answers to measure.")
    ok = ctx.get("q_concise_all", 0)
    if ok >= qs * 0.6:
        return ("pass", f"{ok} of {qs} question headings are answered straight away in 20–80 "
                        f"words or a list — the shape featured snippets lift.")
    return ("warn", f"Only {ok} of {qs} question headings are followed by a 20–80-word "
                    f"answer or a list — lead each section with a direct 40–60-word answer.")


def _ev_lists(ctx):
    lp = ctx.get("list_pages")
    if lp is None:
        return None
    pc = ctx.get("pages_crawled", 1)
    if lp:
        return ("pass", f"{lp} of the {pc} pages read use lists in the body — engines lift "
                        f"these for step and “best of” answers.")
    return ("warn", f"None of the {pc} pages read use a list (outside navigation) — write "
                    f"steps and rankings as <ol>/<ul> so they can become list snippets.")


def _ev_paa_answered(ctx):
    serp = ctx.get("serp")
    if serp is None:
        return None
    qs = serp.get("paa_questions") or []
    if not qs:
        return ("nd", f"No People Also Ask questions came back for “{serp.get('query')}”.")
    heads = [set(re.findall(r"[a-z0-9]+", h.lower())) for h in ctx.get("site_headings") or []]

    def answered(question):
        terms = [t for t in re.findall(r"[a-z0-9]+", question.lower()) if t not in _STOP]
        return bool(terms) and any(sum(t in h for t in terms) >= 0.6 * len(terms) for h in heads)

    miss = [q for q in qs if not answered(q)]
    hit = len(qs) - len(miss)
    if hit >= len(qs) / 2:
        return ("pass", f"Your headings already answer {hit} of the {len(qs)} questions Google "
                        f"asks alongside “{serp.get('query')}”.")
    ex = f" — e.g. “{miss[0]}”" if miss else ""
    return ("warn", f"Only {hit} of the {len(qs)} People Also Ask questions for "
                    f"“{serp.get('query')}” have a matching heading on your pages{ex}.")


def _ev_video_schema(ctx):
    vp = ctx.get("video_pages")
    if vp is None:
        return None
    types = ctx.get("schema_types_all") or []
    if not vp:
        return ("na", "No embedded video was found, so VideoObject markup doesn't apply.")
    if "VideoObject" in types:
        return ("pass", f"Video on {vp} page(s) is described with VideoObject schema.")
    return ("warn", f"{vp} page(s) embed video with no VideoObject schema — add name, "
                    f"thumbnailUrl, uploadDate and a description so it can show as a video result.")


def _ev_jump_links(ctx):
    lp = ctx.get("long_pages")
    if lp is None:
        return None
    if not lp:
        return ("nd", "No long, multi-section pages were found, so jump links aren't needed.")
    toc = ctx.get("long_pages_toc", 0)
    if toc >= lp:
        return ("pass", f"All {lp} long page(s) have a table of contents linking to their "
                        f"sections — Google can show “Jump to” links to them.")
    return ("warn", f"{lp - toc} of {lp} long page(s) have no table of contents — add "
                    f"jump links to each section so Google can send searchers to the answer.")


def _ev_org_details(ctx):
    f = ctx.get("org_fields")
    if f is None:
        return None
    if not f:
        return ("nd", "There is no Organization or LocalBusiness schema yet — the "
                      "Organization schema check covers that.")
    have = set(f)
    want = [("name", ("name",)), ("url", ("url",)), ("logo", ("logo", "image")),
            ("sameAs", ("sameAs",)),
            ("contact", ("contactPoint", "telephone", "email", "address"))]
    miss = [lbl for lbl, keys in want if not have & set(keys)]
    if not miss:
        return ("pass", "Your Organization schema carries name, url, logo, sameAs and contact "
                        "details — the facts a knowledge panel is built from.")
    return ("warn", "Your Organization schema is missing " + ", ".join(miss)
            + " — these are what engines show about your brand.")


def _ev_article_dates(ctx):
    nodes = ctx.get("article_nodes")
    if nodes is None:
        return None
    if not nodes:
        if ctx.get("article_pages") == 0:
            return ("na", "No articles were found, so article dates and authors don't apply.")
        return ("nd", "There is no Article schema yet — the Article schema check covers that.")
    gaps = Counter()
    for f in nodes:
        for k in ("datePublished", "dateModified", "author"):
            if k not in f:
                gaps[k] += 1
    if not gaps:
        return ("pass", f"All {len(nodes)} Article node(s) carry datePublished, dateModified "
                        f"and an author.")
    parts = ", ".join(f"{k} on {c}" for k, c in gaps.most_common())
    return ("warn", f"Of {len(nodes)} Article node(s), these are missing: {parts} — "
                    f"engines use them to judge how fresh and attributable an answer is.")


def _ev_readability(ctx):
    sent, words, syl = ctx.get("read_totals") or (0, 0, 0)
    if words < 100:
        return ("nd", "Too little paragraph text on the pages read to measure readability.")
    lang = (ctx.get("html_lang") or "").lower()
    if lang and not lang.startswith("en"):
        return ("nd", f"Readability is scored for English, and this site is in “{lang}”.")
    score = round(206.835 - 1.015 * (words / sent) - 84.6 * (syl / words))
    wps = round(words / sent)
    if score >= 50:
        return ("pass", f"Flesch reading ease {score} ({wps} words per sentence) — plain "
                        f"enough to be quoted as an answer.")
    return ("warn" if score >= 30 else "fail",
            f"Flesch reading ease {score} ({wps} words per sentence) — shorter sentences "
            f"and plainer words make answers easier to lift and to read aloud.")


def _ev_answer_pages_in_sitemap(ctx):
    if not ctx.get("sitemap_exists"):
        return ("fail", "There is no sitemap, so answer pages can only be found through links.")
    listed = ctx.get("sitemap_listed")
    if listed is None:
        return ("nd", "Run a deep scan to compare your answer pages against the sitemap.")
    pages = ctx.get("answer_page_urls") or []
    if not pages:
        return ("nd", "No FAQ or question-led pages were found among the pages read.")
    miss = [u for u in pages if engine._canon(u) not in listed]
    if not miss:
        return ("pass", f"All {len(pages)} answer page(s) found are listed in the sitemap.")
    if not ctx.get("sitemap_complete"):
        # Some of the sitemap went unread, so "not listed" is not proven.
        return ("nd", f"{len(miss)} answer page(s) weren't in the part of the sitemap we read, "
                      f"but it is too large to have read all of it.")
    return ("warn", f"{len(miss)} of {len(pages)} answer pages aren't in your sitemap "
                    f"({_short(miss[0])}) — list them so engines find them directly.")


def _ev_question_ranks(ctx):
    g = ctx.get("gsc") or {}
    if not g.get("verified") or g.get("questions_count") is None:
        return ("nd", "Connect Google Search Console and run a deep scan — this reads how "
                      "you rank for the question searches people actually type.")
    n_ = g["questions_count"]
    if not n_:
        return ("nd", "Search Console shows no question-style searches for this site in the "
                      "last 28 days.")
    top3, avg = g.get("questions_top3", 0), g.get("questions_avg_position")
    ex = (g.get("questions") or [{}])[0]
    detail = (f"{n_} question searches in 28 days; {top3} rank in the top 3, where snippets "
              f"and People Also Ask answers come from (average position {avg})")
    if ex.get("query"):
        detail += f". Biggest: “{ex['query']}” at #{ex['position']}"
    return ("pass" if top3 >= n_ * 0.25 else "warn", detail + ".")


# --- local (GEO) -------------------------------------------------------------- #
def _gbp(ctx):
    """(the Business Profile, None) / (None, None) when searched and not found /
    (None, "not measured" verdict) when there is no Maps data to look in."""
    if "gbp_search" not in ctx:
        return None, ("nd", "Business Profile data comes from Google Maps results on a deep "
                            "scan — it needs SERPER_API_KEY.")
    if ctx["gbp_search"] is None:
        return None, ("nd", "The Google Maps search didn't answer, so the Business Profile "
                            "couldn't be read.")
    return ctx.get("gbp"), None


_POSTCODE = re.compile(r"\b(?:[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}|\d{4,6}(?:-\d{4})?)\b")


def _postcode(address):
    """The postcode in a one-line address (US ZIP, UK postcode, PIN ...), or None."""
    m = _POSTCODE.findall((address or "").upper())
    return m[-1] if m else None


def _on_pages(ctx, needle):
    """True when `needle` appears in the text of any page read (spaces ignored)."""
    n_ = needle.lower().replace(" ", "")
    return any(n_ in t.replace(" ", "") for _, t in ctx.get("page_texts") or [])


def _ev_gbp_found(ctx):
    g, nd = _gbp(ctx)
    if nd:
        return nd
    q = ctx.get("gbp_query") or "your business"
    if not g:
        return ("fail", f"No Google Business Profile for your site came up when searching "
                        f"Maps for “{q}” — claim or create one; it is the "
                        f"listing the local pack and Maps show.")
    bits = [b for b in (g.get("category"),
                        f"{g['rating']}★ from {g.get('reviews') or 0} reviews"
                        if g.get("rating") is not None else None) if b]
    extra = f" ({', '.join(bits)})" if bits else ""
    if not engine._on_site(g.get("website"), engine.domain_name(ctx.get("final_url") or "")):
        return ("warn", f"Business Profile “{g.get('title')}”{extra} was found by "
                        f"its phone number, but it doesn't link to your website.")
    return ("pass", f"Business Profile “{g.get('title')}”{extra} links to your site.")


def _ev_local_pack(ctx):
    lp = ctx.get("local_pack")
    if lp is None:
        if "gbp_search" in ctx and not (ctx.get("location") or "").strip():
            return ("nd", "Set this site's location to check where it ranks in local results.")
        return ("nd", "Local rankings come from Google Maps results on a deep scan — "
                      "they need SERPER_API_KEY and a location for the site.")
    if lp.get("count") is None:
        return ("nd", "The Google Maps search didn't answer.")
    pos, q = lp.get("position"), lp["query"]
    if pos and pos <= 3:
        return ("pass", f"You are #{pos} in Google's local results for “{q}” — "
                        f"inside the 3-pack shown on the results page.")
    if pos:
        return ("warn", f"You are #{pos} in Google Maps for “{q}” — outside "
                        f"the 3-pack that the results page shows.")
    return ("fail", f"You aren't among the {lp['count']} Google Maps results for “{q}”.")


def _ev_local_details(ctx):
    f = ctx.get("local_fields")
    if f is None:
        return None
    if not f:
        return ("nd", "There is no LocalBusiness schema yet — the LocalBusiness schema "
                      "check covers that.")
    have = set(f)
    want = [("address", ("address",)), ("telephone", ("telephone",)),
            ("opening hours", ("openingHoursSpecification", "openingHours")),
            ("geo", ("geo",)), ("url", ("url",)), ("image", ("image", "logo"))]
    miss = [lbl for lbl, keys in want if not have & set(keys)]
    if not miss:
        return ("pass", "Your LocalBusiness schema carries address, phone, opening hours, geo, "
                        "url and image.")
    return ("warn" if len(miss) <= 2 else "fail",
            "Your LocalBusiness schema is missing " + ", ".join(miss)
            + " — engines show these straight from the markup.")


def _ev_local_keywords(ctx):
    city, texts = _city(ctx).lower(), ctx.get("page_texts")
    if texts is None:
        return None
    if not city:
        return ("nd", "Set this site's location to check how its content names the area.")
    hits = [u for u, t in texts if city in t]
    pc = len(texts)
    if not hits:
        return ("fail", f"None of the {pc} pages read mention {_city(ctx)} — engines "
                        f"judge local relevance from the words on the page.")
    home = texts[0][0] in hits
    if home and len(hits) >= max(2, pc * 0.3):
        return ("pass", f"{len(hits)} of the {pc} pages read mention {_city(ctx)}, the home "
                        f"page included.")
    return ("warn", f"Only {len(hits)} of the {pc} pages read mention {_city(ctx)}"
                    f"{'' if home else ', and the home page does not'}.")


def _ev_location_page(ctx):
    city, texts = _city(ctx).lower(), ctx.get("page_texts")
    if texts is None:
        return None
    maps = set(ctx.get("map_pages") or [])
    phones = ctx.get("site_phones") or []
    cand = [u for u, t in texts
            if (city and city in u.lower()) or re.search(r"/(?:locations?|contact|visit|"
                                                         r"find-us|directions)", u, re.I)]
    if not cand:
        return ("fail", "No location or contact page was found among the pages read — "
                        "give each location its own page with address, map and hours.")
    full = [u for u in cand if u in maps]
    if full:
        return ("pass", f"{_short(full[0])} is a location page with an embedded map"
                        f"{' and phone number' if phones else ''}.")
    return ("warn", f"{_short(cand[0])} looks like your location page, but has no embedded "
                    f"Google Map or directions link.")


def _ev_service_pages(ctx):
    sp = ctx.get("service_pages")
    if sp is None:
        return None
    if len(sp) >= 2:
        return ("pass", f"{len(sp)} dedicated service or area pages were found "
                        f"(e.g. {_short(sp[0])}).")
    if sp:
        return ("warn", f"Only one service or area page was found ({_short(sp[0])}) — give "
                        f"each main service and each area you serve its own page.")
    return ("warn", "No per-service or per-area pages (/services/…, /areas/…, "
                    "/locations/…) were found among the pages read.")


def _ev_local_content(ctx):
    city, texts = _city(ctx).lower(), ctx.get("page_texts")
    if texts is None:
        return None
    if not city:
        return ("nd", "Set this site's location to check for content about the area.")
    pool = set(ctx.get("answer_page_urls") or [])
    art = ctx.get("article_pages") or 0
    hits = [u for u, t in texts if city in t and (u in pool or engine._ARTICLE_URL.search(u))]
    if hits:
        return ("pass", f"{len(hits)} blog or FAQ page(s) talk about {_city(ctx)} "
                        f"(e.g. {_short(hits[0])}).")
    if not pool and not art:
        return ("warn", f"No blog posts or FAQ pages were found — local guides and "
                        f"FAQs about {_city(ctx)} build relevance beyond your service pages.")
    return ("warn", f"Your blog and FAQ pages don't mention {_city(ctx)} — write about "
                    f"local questions, projects and news.")


def _ev_service_area_handling(ctx):
    g = ctx.get("gbp") or {}
    addr = bool(ctx.get("postal_addresses") or g.get("address"))
    area = bool(ctx.get("area_served"))
    if addr and area:
        return ("pass", "You show a street address and declare the areas you serve — "
                        "right for a business that serves customers both ways.")
    if addr:
        where = f" ({g['address']})" if g.get("address") and not ctx.get("postal_addresses") else ""
        return ("pass", f"You have a street address customers can visit{where}.")
    if area:
        return ("pass", "You declare service areas without a street address — right for a "
                        "business that goes to its customers.")
    return ("warn", "Neither a street address nor service areas are marked up — engines "
                    "can't tell where you operate.")


def _ev_locale_structure(ctx):
    urls = ctx.get("hreflang_urls")
    if urls is None:
        return None
    if not urls:
        return ("na", "Single-language site — no ccTLD, subdomain or subfolder structure "
                      "is needed.")
    home = urllib.parse.urlsplit(ctx.get("final_url") or "")
    hd = engine.domain_name(ctx.get("final_url") or "")
    kinds = set()
    for u in urls:
        p = urllib.parse.urlsplit(u)
        host = p.netloc.lower().removeprefix("www.")
        if "lang=" in p.query.lower() or "locale=" in p.query.lower():
            kinds.add("URL parameters")
        elif host != hd and not host.endswith("." + hd):
            kinds.add("country domains")
        elif host != hd:
            kinds.add("subdomains")
        elif re.match(r"^/[a-z]{2}(?:[-_][a-z]{2})?(?:/|$)", p.path, re.I):
            kinds.add("subfolders")
        elif p.path in ("", "/") and host == home.netloc.lower().removeprefix("www."):
            continue
        else:
            kinds.add("other paths")
    if "URL parameters" in kinds:
        return ("warn", "Language versions are told apart by URL parameters (?lang=) — "
                        "Google recommends country domains, subdomains or subfolders instead.")
    if len(kinds) > 1:
        return ("warn", f"Language versions mix {' and '.join(sorted(kinds))} — pick one "
                        f"structure and use it everywhere.")
    k = next(iter(kinds), "subfolders")
    return ("pass", f"Language versions use {k} consistently.")


def _ev_localized(ctx):
    if ctx.get("hreflang_urls") is None:
        return None
    if not ctx["hreflang_urls"]:
        return ("na", "Single-language site — there are no other locales to localize for.")
    n_ = ctx.get("locale_checked", 0)
    if not n_:
        return ("nd", "None of the pages read declare their own hreflang entry alongside an "
                      "<html lang>, so their language couldn't be compared.")
    wrong = ctx.get("locale_mismatch") or []
    if wrong:
        u, claimed, actual = wrong[0]
        return ("fail", f"{len(wrong)} of {n_} localized pages aren't in the language their "
                        f"hreflang claims — {_short(u)} says {claimed} but is marked "
                        f"lang=\"{actual}\".")
    return ("pass", f"All {n_} localized pages read are in the language their hreflang claims.")


# Checks that only make sense for a business with a physical presence or a
# service area. Lower-cased, across every pillar that has them.
_LOCAL_ONLY = {
    "review volume", "average rating", "reviews", "local reviews",
    "nap consistency (site and business profile)", "nap consistency", "nap consistency / citations",
    "nap in crawlable text on site", "localbusiness schema", "localbusiness schema (geo)",
    "local schema (nap + geo)", "geocoordinates", "postaladdress markup",
    "service-area (areaserved) markup", "location in title & meta", "local keywords in content",
    "dedicated location page", "service / service-area pages", "local content (blog / faqs)",
    "local content (geo pages)", "local q&a / landing pages", "click-to-call button",
    "service-area handled correctly", "google business profile found", "local pack ranking",
    "localbusiness details complete (address, phone, hours, geo)",
}


# Exact (lower-cased) check name -> evaluator. Checked before the keyword chain.
_EXACT = {
    "google business profile found": _ev_gbp_found,
    "local pack ranking": _ev_local_pack,
    "localbusiness details complete (address, phone, hours, geo)": _ev_local_details,
    "local keywords in content": _ev_local_keywords,
    "dedicated location page": _ev_location_page,
    "service / service-area pages": _ev_service_pages,
    "local content (blog / faqs)": _ev_local_content,
    "service-area handled correctly": _ev_service_area_handling,
    "cctld / subfolder structure": _ev_locale_structure,
    "url structure for locales (cctld/subdomain/subfolder)": _ev_locale_structure,
    "localized content per locale": _ev_localized,
    "snippets allowed (no nosnippet / max-snippet limits)": _ev_snippets_allowed,
    "snippet-length answers under question headings": _ev_concise_answers,
    "lists for steps and rankings": _ev_lists,
    "people also ask questions answered on your site": _ev_paa_answered,
    "videoobject schema on video content": _ev_video_schema,
    "jump links on long answers": _ev_jump_links,
    "organization details complete (logo, url, contact)": _ev_org_details,
    "article dates and author in schema": _ev_article_dates,
    "readable answers (plain language)": _ev_readability,
    "sitemap includes answer pages": _ev_answer_pages_in_sitemap,
    "rank tracking for snippets / questions": _ev_question_ranks,
    "sitemap urls are live and indexable": _ev_sitemap_health,
    "missing pages return 404 (no soft 404s)": _ev_soft404,
    "pages indexed in google (search console)": _ev_gsc_index,
    "http and www versions redirect to one url": _ev_host_variants,
    "no mixed content on https pages": _ev_mixed,
    "server response time (ttfb)": _ev_ttfb,
    "text compression (gzip / brotli)": _ev_compression,
    "favicon set": _ev_favicon,
    "open graph / social share tags": _ev_open_graph,
    "keyword cannibalization (search console)": _ev_cannibal,
    "referring domains": _ev_ref_domains,
    "spammy / toxic backlinks": _ev_spam,
    "anchor text distribution": _ev_anchors,
    "backlinks to broken pages": _ev_broken_backlinks,
    "link growth (new vs lost referring domains)": _ev_link_growth,
}


def _location_pages(ctx):
    """Crawled pages whose URL or title names the site's location.

    Returns (location-matching pages, generic contact/location pages, tokens).
    """
    tokens = [t.strip().lower() for t in re.split(r"[,/]", ctx.get("location") or "")
              if len(t.strip()) > 2]
    blobs = [(u + " " + (t or "")).lower() for u, t in
             zip(ctx.get("page_urls") or [], ctx.get("page_titles") or [])]
    hits = [b for b in blobs if any(t in b for t in tokens)] if tokens else []
    generic = [b for b in blobs
               if re.search(r"/locations?/|/areas?-we-serve|/service-areas?/|contact", b)]
    return hits, generic, tokens


def _has(types, t, label, soft=False):
    if t in types:
        return ("pass", f"{label} schema was detected.")
    return ("warn" if soft else "fail", f"No {label} schema was found.")


def _hasany(types, opts, label, soft=False):
    if any(o in types for o in opts):
        return ("pass", f"{label} schema was detected.")
    return ("warn" if soft else "fail", f"No {label} schema was found.")


def _ai_overview(ctx):
    """Whether the AI Overview on Google's real results page links to the site."""
    serp = ctx.get("serp")
    if serp is None:
        return None
    q = serp.get("query") or "your main query"
    cited = serp.get("ai_overview_cited")
    if cited is None:
        return ("nd", f"No AI Overview came back for “{q}”, so there was nothing to be "
                      f"cited in.")
    if cited:
        return ("pass", f"Google's AI Overview for “{q}” cites your site.")
    return ("fail", f"Google shows an AI Overview for “{q}”, but it doesn't cite your "
                    f"site.")


def _ai(ctx, key, label):
    ai = ctx.get("ai", {})
    if key not in ai or ai[key] is None:
        return None
    return ("pass", f"{label} mentioned your site for the tested query.") if ai[key] \
        else ("fail", f"{label} did not mention your site for the tested query.")