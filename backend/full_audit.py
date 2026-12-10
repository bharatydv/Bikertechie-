"""
The multi-page audit: SAGEO's crawl engine and check catalogue (sageo/), folded
into the analyzer's report.

auditor.py reads one page closely (TLS, headers, timing, tech stack). The
engine here crawls up to five pages and keeps the link graph, so it can judge
what one page can't: duplicate titles, thin pages, orphan pages, canonicals
across the site, broken internal links. Each of its checks comes with a fix.

How the two are merged
----------------------
* SEO, AEO and GEO (AI search) checks come from the crawl. They replace the
  single-page checks of the same categories, which they cover more deeply.
* A few single-page checks have no crawl equivalent and are kept: KEEP_PAGE_CHECKS.
* A few crawl checks repeat something the analyzer measures better (timing,
  compression) and are dropped: DROP_CRAWL_CHECKS.
* Security, performance, tech stack and the paid search / AI data stay as they are.
* Local search checks become their own category, only for sites that look like
  a local business; anywhere else they would only repeat generic checks.
* A check the crawl can't measure without a paid data source ("not measured")
  or that doesn't apply ("n/a") is left out and counted, never guessed.

Only free, crawl-based checks run here: no SERP, PageSpeed or AI-engine calls,
so the analyzer's spend is unchanged.
"""
import logging
import re
from typing import Dict, List, Optional

try:
    from . import auditor
    from .sageo import audits as sageo_audits, engine as sageo_engine
except ImportError:  # run as a top-level module (uvicorn server:app)
    import auditor
    from sageo import audits as sageo_audits, engine as sageo_engine

logger = logging.getLogger(__name__)

# Crawl pillar -> analyzer category. SAGEO's "GEO" means local search; the
# analyzer's GEO means generative engines, which is SAGEO's "AI Search".
PILLAR_CATEGORY = {"seo": "seo", "aeo": "aeo", "ai": "geo", "geo": "local"}
CRAWL_CATEGORIES = ("seo", "aeo", "geo", "aio")

# Single-page checks the crawl has no equivalent for.
KEEP_PAGE_CHECKS = {"lang", "llms_txt", "ai_training", "aio_googlebot", "ai_snippets"}

# Crawl checks that repeat a single-page check kept above, or one the
# analyzer's performance tab measures (with its own timing).
DROP_CRAWL_CHECKS = {
    "Server response time (TTFB)",
    "Text compression (gzip / brotli)",
    "Googlebot allowed",
    "Snippets allowed (no nosnippet / max-snippet limits)",
}

_STATUS = {"pass": auditor.PASS, "warn": auditor.WARN, "fail": auditor.FAIL}

_cache = auditor.TTLCache(ttl=600)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60]


def crawl(url: str) -> Dict[str, object]:
    """Crawl a site (home page + up to four more) and run every check on it."""
    ctx = sageo_engine.fetch_site(url, deep=False)
    if not ctx.get("ok"):
        return {"ok": False, "error": ctx.get("error") or "The site couldn't be crawled."}
    status = ctx.get("status") or 0
    if not 200 <= status < 300:
        # A 403/503 page is a block or an error page; its "title" isn't the site's.
        return {"ok": False, "error": f"The site answered HTTP {status} to the crawler."}
    sageo_audits._augment(ctx, url, "", deep=False)  # free checks only: no paid lookups
    return {
        "ok": True,
        "final_url": ctx.get("final_url"),
        "pages_crawled": ctx.get("pages_crawled", 1),
        "is_local": bool(sageo_audits._is_local(ctx)),
        "pillars": {p: sageo_audits._pillar(p, ctx) for p in sageo_audits.PILLARS},
    }


def cached_crawl(url: str) -> Dict[str, object]:
    """crawl(), cached for ten minutes, and never raising: a crawl failure only
    means the report keeps its single-page checks."""
    hit = _cache.get(url)
    if hit is not None:
        return hit
    try:
        result = crawl(url)
    except Exception:  # noqa: BLE001
        logger.exception("Multi-page crawl of %s failed", url)
        return {"ok": False, "error": "The multi-page crawl hit an unexpected error."}
    if result.get("ok"):
        _cache.set(url, result)
    return result


def crawl_checks(result: Dict[str, object]) -> (List[Dict[str, object]], Dict[str, int]):
    """The crawl's verdicts as analyzer checks, plus a per-category count of the
    checks that couldn't be measured."""
    checks, unmeasured = [], {}
    for pillar, body in result["pillars"].items():
        category = PILLAR_CATEGORY[pillar]
        if category == "local" and not result.get("is_local"):
            continue
        for group in body["cats"]:
            for ch in group["checks"]:
                if ch["n"] in DROP_CRAWL_CHECKS or ch["s"] == "na":
                    continue
                if ch["s"] not in _STATUS:  # "nd": needs a data source we don't call
                    unmeasured[category] = unmeasured.get(category, 0) + 1
                    continue
                item = auditor._check(f"{pillar}:{_slug(ch['n'])}", category, ch["n"],
                                      _STATUS[ch["s"]], ch["d"])
                item.update(group=group["name"], fix=ch.get("fix"), source="crawl")
                checks.append(item)
    return checks, unmeasured


def merge(report: Dict[str, object], result: Optional[Dict[str, object]]) -> Dict[str, object]:
    """The report with the crawl's checks in place of the single-page ones they cover.

    If the crawl failed, the report is returned unchanged with a note saying why,
    so a site the crawler can't read still gets its single-page audit."""
    if not result or not result.get("ok") or report.get("blocked"):
        reason = (result or {}).get("error") or "The multi-page crawl didn't run."
        return {**report, "crawl": {"ok": False, "error": reason}}

    new_checks, unmeasured = crawl_checks(result)
    kept = [c for c in report["checks"]
            if c["category"] not in CRAWL_CATEGORIES or c.get("data_driven") or c["id"] in KEEP_PAGE_CHECKS]
    checks = kept + new_checks
    categories, overall = auditor.score_checks(checks)
    return {
        **report,
        "checks": checks,
        "categories": categories,
        "overall_score": overall,
        "overall_grade": auditor._grade(overall),
        "crawl": {
            "ok": True,
            "pages_crawled": result["pages_crawled"],
            "is_local": result["is_local"],
            "checks_run": len(new_checks),
            "not_measured": unmeasured,
        },
    }
