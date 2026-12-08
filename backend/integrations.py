"""Optional third-party data: Google PageSpeed Insights and DataForSEO.

Each integration switches itself on only when its credentials are present in the
environment, and every failure is reported as a status the UI can show — the
core audit never fails because a paid API did.

Environment:
  PAGESPEED_API_KEY              Google PageSpeed Insights (free)
  DATAFORSEO_LOGIN / _PASSWORD   DataForSEO API credentials (pay as you go)
  DATAFORSEO_DAILY_BUDGET_USD    Hard daily spend cap for DataForSEO (default 3.00)
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import requests

UA = "BikerTechieAuditor/1.0 (+https://bikertechie.com/audit)"
logger = logging.getLogger("integrations")

# Account problems are for the site owner (logged), not for visitors (generic message).
_PUBLIC_UNAVAILABLE = "Search data is temporarily unavailable."

# Markets offered in the UI. Codes are Google Ads geo-target IDs used by DataForSEO.
LOCATIONS: Dict[int, str] = {
    2840: "United States",
    2356: "India",
    2826: "United Kingdom",
    2124: "Canada",
    2036: "Australia",
}
DEFAULT_LOCATION = 2840


def _dig(obj, *path, default=None):
    for key in path:
        if isinstance(obj, dict):
            obj = obj.get(key)
        elif isinstance(obj, list) and isinstance(key, int) and -len(obj) <= key < len(obj):
            obj = obj[key]
        else:
            return default
        if obj is None:
            return default
    return obj


class _TTLCache:
    def __init__(self, ttl: float, max_items: int = 300):
        self.ttl, self.max_items = ttl, max_items
        self._data: Dict[str, Tuple[float, object]] = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            hit = self._data.get(key)
            if hit and time.monotonic() - hit[0] < self.ttl:
                return hit[1]
            self._data.pop(key, None)
            return None

    def set(self, key, value):
        with self._lock:
            if len(self._data) >= self.max_items:
                self._data.pop(min(self._data, key=lambda k: self._data[k][0]), None)
            self._data[key] = (time.monotonic(), value)


# --------------------------------------------------------------------------- #
# Google PageSpeed Insights
# --------------------------------------------------------------------------- #

_psi_cache = _TTLCache(ttl=3600)

_LAB_METRICS = [
    ("first-contentful-paint", "First Contentful Paint"),
    ("largest-contentful-paint", "Largest Contentful Paint"),
    ("total-blocking-time", "Total Blocking Time"),
    ("cumulative-layout-shift", "Cumulative Layout Shift"),
    ("speed-index", "Speed Index"),
]
_FIELD_METRICS = [
    ("LARGEST_CONTENTFUL_PAINT_MS", "Largest Contentful Paint", "ms"),
    ("INTERACTION_TO_NEXT_PAINT", "Interaction to Next Paint", "ms"),
    ("CUMULATIVE_LAYOUT_SHIFT_SCORE", "Cumulative Layout Shift", "cls"),
    ("FIRST_CONTENTFUL_PAINT_MS", "First Contentful Paint", "ms"),
    ("EXPERIMENTAL_TIME_TO_FIRST_BYTE", "Time to First Byte", "ms"),
]


def pagespeed_configured() -> bool:
    return bool(os.environ.get("PAGESPEED_API_KEY"))


_LEARN_MORE = re.compile(r"\s*\[(?:Learn|See)[^\]]*\]\([^)]*\)\.?", re.I)


def _audit_targets(audit: Dict[str, object], limit: int = 3) -> List[Dict[str, str]]:
    """The page elements or files a Lighthouse audit points at, for "where is this?"."""
    details = audit.get("details") or {}
    items = details.get("items") or []
    if details.get("type") == "list":  # list of tables
        items = [i for sub in items for i in (sub.get("items") or [])]
    out: List[Dict[str, str]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        node = it.get("node") if isinstance(it.get("node"), dict) else None
        source = it.get("source") if isinstance(it.get("source"), dict) else None
        if node:
            entry = {"label": str(node.get("nodeLabel") or "")[:120], "code": str(node.get("snippet") or node.get("selector") or "")[:200]}
        elif isinstance(it.get("href"), str):  # link-text audit: {"href", "text"}
            entry = {"label": f"“{str(it.get('text') or '')[:80]}”", "code": it["href"][:200]}
        elif isinstance(it.get("url"), str):
            entry = {"label": "", "code": it["url"][:200]}
        elif source and source.get("url"):
            entry = {"label": "", "code": str(source["url"])[:200]}
        else:
            continue
        if (entry["label"] or entry["code"]) and entry not in out:
            out.append(entry)
        if len(out) >= limit:
            break
    return out


def pagespeed(url: str, strategy: str = "mobile") -> Dict[str, object]:
    """Lighthouse lab scores + Chrome UX Report field data for one URL."""
    key = os.environ.get("PAGESPEED_API_KEY")
    if not key:
        return {"status": "not_configured"}
    cache_key = f"{url}|{strategy}"
    hit = _psi_cache.get(cache_key)
    if hit is not None:
        return hit

    params = [("url", url), ("strategy", strategy), ("key", key)] + [
        ("category", c) for c in ("performance", "seo", "accessibility", "best-practices")
    ]
    try:
        resp = requests.get("https://www.googleapis.com/pagespeedonline/v5/runPagespeed",
                            params=params, timeout=(10, 70), headers={"User-Agent": UA})
    except requests.RequestException:
        return {"status": "error", "message": "Google PageSpeed didn't respond in time."}
    if resp.status_code != 200:
        msg = _dig(resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {},
                   "error", "message", default=f"HTTP {resp.status_code}")
        return {"status": "error", "message": f"Google PageSpeed couldn't test this page: {str(msg)[:200]}"}

    data = resp.json()
    lr = data.get("lighthouseResult") or {}
    audits = lr.get("audits") or {}
    cats = lr.get("categories") or {}

    def audit_list(cat_id: str, limit: int) -> List[Dict[str, object]]:
        out = []
        for ref in _dig(cats, cat_id, "auditRefs", default=[]):
            a = audits.get(ref.get("id")) or {}
            score = a.get("score")
            if ref.get("group") == "metrics" or score is None or a.get("scoreDisplayMode") in ("informative", "notApplicable", "manual"):
                continue
            if score < 0.9:
                # Speed items are suggestions with an estimated saving; SEO and
                # accessibility audits are pass/fail rules the page breaks.
                suggestion = cat_id == "performance" and a.get("scoreDisplayMode") in ("metricSavings", "numeric")
                out.append({
                    "id": ref.get("id"),
                    "category": cat_id,
                    "title": a.get("title"),
                    "display": a.get("displayValue"),
                    "description": _plain(_LEARN_MORE.sub("", a.get("description") or "")),
                    "targets": _audit_targets(a),
                    "status": "warning" if suggestion else "fail",
                    "score": score,
                    "weight": ref.get("weight", 0),
                })
        out.sort(key=lambda x: (x["score"], -x["weight"]))
        return out[:limit]

    field = data.get("loadingExperience") or {}
    field_metrics = []
    for key_, label, unit in _FIELD_METRICS:
        m = _dig(field, "metrics", key_)
        if m:
            value = m.get("percentile")
            if unit == "cls" and value is not None:
                value = round(value / 100, 2)  # CrUX reports CLS ×100
            field_metrics.append({"id": key_, "label": label, "value": value, "unit": unit, "category": m.get("category")})

    result = {
        "status": "ok",
        "strategy": strategy,
        "fetched_at": lr.get("fetchTime"),
        "lighthouse_version": lr.get("lighthouseVersion"),
        "scores": {k: round((v.get("score") or 0) * 100) for k, v in cats.items()},
        "lab": [
            {"id": k, "label": label, "display": _dig(audits, k, "displayValue"),
             "value": _dig(audits, k, "numericValue"), "score": _dig(audits, k, "score")}
            for k, label in _LAB_METRICS if k in audits
        ],
        "field": {
            "available": bool(field_metrics),
            "overall": field.get("overall_category"),
            "origin_fallback": bool(field.get("origin_fallback")),
            "metrics": field_metrics,
        },
        "opportunities": audit_list("performance", 6),
        "seo_issues": audit_list("seo", 6),
        "accessibility_issues": audit_list("accessibility", 6),
        "screenshot": _dig(audits, "final-screenshot", "details", "data"),
    }
    _psi_cache.set(cache_key, result)
    return result


# --------------------------------------------------------------------------- #
# DataForSEO
# --------------------------------------------------------------------------- #

class DataForSEOError(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class _Budget:
    """Daily spend cap using the exact `cost` DataForSEO returns with every response."""

    def __init__(self):
        self._lock = threading.Lock()
        self._day = None
        self._spent = 0.0

    @property
    def limit(self) -> float:
        try:
            return float(os.environ.get("DATAFORSEO_DAILY_BUDGET_USD", "3"))
        except ValueError:
            return 3.0

    def _roll(self):
        today = datetime.now(timezone.utc).date()
        if today != self._day:
            self._day, self._spent = today, 0.0

    def reserve(self, estimate: float) -> bool:
        with self._lock:
            self._roll()
            return self._spent + estimate <= self.limit

    def charge(self, cost: float):
        with self._lock:
            self._roll()
            self._spent += max(0.0, float(cost or 0))

    def spent_today(self) -> float:
        with self._lock:
            self._roll()
            return round(self._spent, 4)


budget = _Budget()
_dfs_cache = _TTLCache(ttl=24 * 3600)

# Rough upper estimates, used only to refuse a call that would cross the daily cap.
_ESTIMATE = {
    "dataforseo_labs/google/domain_rank_overview/live": 0.012,
    "dataforseo_labs/google/ranked_keywords/live": 0.02,
    "dataforseo_labs/google/competitors_domain/live": 0.015,
    "dataforseo_labs/google/domain_intersection/live": 0.02,
    "backlinks/summary/live": 0.025,
    "ai_optimization/llm_mentions/target_metrics/live": 0.11,
    "ai_optimization/llm_mentions/search_mentions/live": 0.11,
}

_NO_DATA_CODES = {40102}  # "No Search Results" — a valid, empty answer


def dataforseo_configured() -> bool:
    return bool(os.environ.get("DATAFORSEO_LOGIN") and os.environ.get("DATAFORSEO_PASSWORD"))


def _dfs_post(path: str, task: dict) -> Optional[dict]:
    """POST one task; return tasks[0].result[0] (or None when there's simply no data)."""
    if not budget.reserve(_ESTIMATE.get(path, 0.05)):
        raise DataForSEOError("budget_exceeded", "Today's search-data budget has been used up. It resets at midnight UTC.")
    try:
        resp = requests.post(
            f"https://api.dataforseo.com/v3/{path}",
            json=[task],
            auth=(os.environ["DATAFORSEO_LOGIN"], os.environ["DATAFORSEO_PASSWORD"]),
            headers={"User-Agent": UA},
            timeout=(10, 60),
        )
    except requests.RequestException:
        raise DataForSEOError("error", "The search-data provider didn't respond in time.")
    try:
        data = resp.json()
    except ValueError:
        raise DataForSEOError("error", f"The search-data provider returned HTTP {resp.status_code}.")

    budget.charge(data.get("cost") or 0)
    code = data.get("status_code")
    owner_problem = {
        40104: ("account_unverified", "DataForSEO account is not verified yet (app.dataforseo.com)."),
        40200: ("no_funds", "DataForSEO balance is empty; top up the account."),
        40201: ("no_funds", "DataForSEO balance is empty; top up the account."),
        40210: ("no_funds", "DataForSEO balance is empty; top up the account."),
        40100: ("auth", "DataForSEO login/password rejected; check DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD."),
        40101: ("auth", "DataForSEO login/password rejected; check DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD."),
        40103: ("auth", "DataForSEO login/password rejected; check DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD."),
    }.get(code)
    if owner_problem:
        logger.warning("DataForSEO unavailable (%s): %s", code, owner_problem[1])
        raise DataForSEOError(owner_problem[0], _PUBLIC_UNAVAILABLE)
    if code != 20000:
        raise DataForSEOError("error", f"Search data unavailable: {data.get('status_message', 'unknown error')}")

    task_out = _dig(data, "tasks", 0, default={})
    if task_out.get("status_code") in _NO_DATA_CODES:
        return None
    if task_out.get("status_code") != 20000:
        raise DataForSEOError("error", f"Search data unavailable: {task_out.get('status_message', 'unknown error')}")
    return _dig(task_out, "result", 0)


def _safe(fn, *args):
    """Run one DataForSEO section; turn its failure into a per-section status."""
    try:
        return {"status": "ok", "data": fn(*args)}
    except DataForSEOError as exc:
        return {"status": exc.status, "message": exc.message}
    except Exception:  # unexpected payload shape etc. — never break the report
        return {"status": "error", "message": "Search data couldn't be read."}


def _lang(location: int) -> dict:
    return {"location_code": location, "language_code": "en"}


def _overview(domain: str, location: int):
    r = _dfs_post("dataforseo_labs/google/domain_rank_overview/live", {"target": domain, **_lang(location)})
    org = _dig(r, "items", 0, "metrics", "organic", default={}) or {}
    paid = _dig(r, "items", 0, "metrics", "paid", default={}) or {}
    return {
        "organic_keywords": org.get("count") or 0,
        "organic_traffic": round(org.get("etv") or 0),
        "organic_traffic_value": round(org.get("estimated_paid_traffic_cost") or 0),
        "pos_1": org.get("pos_1") or 0,
        "pos_2_3": org.get("pos_2_3") or 0,
        "pos_4_10": org.get("pos_4_10") or 0,
        "pos_11_20": org.get("pos_11_20") or 0,
        "new": org.get("is_new") or 0,
        "up": org.get("is_up") or 0,
        "down": org.get("is_down") or 0,
        "lost": org.get("is_lost") or 0,
        "paid_keywords": paid.get("count") or 0,
        "paid_traffic": round(paid.get("etv") or 0),
        "paid_traffic_cost": round(paid.get("estimated_paid_traffic_cost") or 0),
    }


def _ranked_keywords(domain: str, location: int):
    r = _dfs_post("dataforseo_labs/google/ranked_keywords/live", {
        "target": domain, **_lang(location), "limit": 50,
        "item_types": ["organic"],
        "order_by": ["ranked_serp_element.serp_item.etv,desc"],
    })
    rows = []
    for it in _dig(r, "items", default=[]) or []:
        serp = _dig(it, "ranked_serp_element", "serp_item", default={}) or {}
        rows.append({
            "keyword": _dig(it, "keyword_data", "keyword"),
            "position": serp.get("rank_group"),
            "volume": _dig(it, "keyword_data", "keyword_info", "search_volume"),
            "cpc": _dig(it, "keyword_data", "keyword_info", "cpc"),
            "difficulty": _dig(it, "keyword_data", "keyword_properties", "keyword_difficulty"),
            "intent": _dig(it, "keyword_data", "search_intent_info", "main_intent"),
            "traffic": round(serp.get("etv") or 0, 1),
            "url": serp.get("url") or serp.get("relative_url"),
        })
    return {"total": _dig(r, "total_count", default=0) or 0, "items": [x for x in rows if x["keyword"]]}


def _competitors(domain: str, location: int):
    r = _dfs_post("dataforseo_labs/google/competitors_domain/live", {
        "target": domain, **_lang(location), "limit": 11, "exclude_top_domains": True,
    })
    rows = []
    for it in _dig(r, "items", default=[]) or []:
        d = it.get("domain")
        if not d or d == domain:
            continue
        rows.append({
            "domain": d,
            "shared_keywords": it.get("intersections") or 0,
            "avg_position": round(it.get("avg_position") or 0, 1),
            "organic_keywords": _dig(it, "full_domain_metrics", "organic", "count", default=0),
            "organic_traffic": round(_dig(it, "full_domain_metrics", "organic", "etv", default=0) or 0),
        })
    return {"items": rows[:10]}


def _backlinks(domain: str, location: int):
    r = _dfs_post("backlinks/summary/live", {"target": domain, "rank_scale": "one_hundred", "include_subdomains": True})
    r = r or {}
    return {
        "rank": r.get("rank"),
        "backlinks": r.get("backlinks") or 0,
        "referring_domains": r.get("referring_domains") or 0,
        "referring_domains_nofollow": r.get("referring_domains_nofollow") or 0,
        "referring_ips": r.get("referring_ips") or 0,
        "broken_backlinks": r.get("broken_backlinks") or 0,
        "spam_score": r.get("backlinks_spam_score"),
        "first_seen": (r.get("first_seen") or "")[:10] or None,
    }


_MD_PATTERNS = [
    (re.compile(r"!\[[^\]]*\]\([^)]*\)"), ""),               # images
    (re.compile(r"\[\[\d+\]\]\([^)]*\)"), ""),               # footnote refs [[1]](url)
    (re.compile(r"\[([^\]]+)\]\((?:https?://)[^)]*\)"), r"\1"),  # links -> text
    (re.compile(r"(^|\s)#{1,6}\s+"), r"\1"),                 # headings (answers often arrive on one line)
    (re.compile(r"\*\*|__|`"), ""),                          # bold / code marks
    (re.compile(r"&amp;"), "&"),
    (re.compile(r"\s+"), " "),
]


def _plain(md: str) -> str:
    """AI answers arrive as markdown; show them as clean prose."""
    for rx, sub in _MD_PATTERNS:
        md = rx.sub(sub, md)
    return md.strip(" -")


def _ai_visibility(domain: str, location: int):
    target = [{"domain": domain, "search_filter": "include", "include_subdomains": True}]
    base = {"target": target, **_lang(location)}
    if location != 2840:
        base["platform"] = "google"  # ChatGPT mention data is US-only
    metrics = _dfs_post("ai_optimization/llm_mentions/target_metrics/live", base) or {}
    agg = metrics.get("aggregated_metrics") or {}
    total = agg.get("total") or {}
    out = {
        "mentions": total.get("mentions") or 0,
        "ai_search_volume": total.get("ai_search_volume") or 0,
        "platforms": [
            {"platform": p.get("key"), "mentions": p.get("mentions") or 0, "ai_search_volume": p.get("ai_search_volume") or 0}
            for p in (agg.get("platform") or [])
        ],
        "co_cited_domains": [
            {"domain": s.get("key"), "mentions": s.get("mentions") or 0}
            for s in (agg.get("sources_domain") or [])[:10] if s.get("key") and s.get("key") != domain
        ],
        "questions": [],
    }
    # The per-question list costs another request, so only fetch it when there's something to show.
    if out["mentions"]:
        found = _dfs_post("ai_optimization/llm_mentions/search_mentions/live",
                          {**base, "limit": 8, "order_by": ["ai_search_volume,desc"]}) or {}
        for it in found.get("items") or []:
            sources = it.get("sources") or []
            ours = next((s for s in sources if domain in (s.get("domain") or "")), None)
            answer = _plain(it.get("answer") or "")
            out["questions"].append({
                "question": it.get("question"),
                "platform": it.get("platform"),
                "ai_search_volume": it.get("ai_search_volume"),
                "answer": answer[:400] + ("…" if len(answer) > 400 else ""),
                "cited_url": ours.get("url") if ours else None,
                "cited_rank": ours.get("rank") if ours else None,
                "source_count": len(sources),
            })
    return out


def search_data(domain: str, location: int = DEFAULT_LOCATION) -> Dict[str, object]:
    """Organic search, backlinks and AI-answer visibility for one domain."""
    if not dataforseo_configured():
        return {"status": "not_configured"}
    location = location if location in LOCATIONS else DEFAULT_LOCATION

    sections = {
        "overview": _overview,
        "keywords": _ranked_keywords,
        "competitors": _competitors,
        "backlinks": _backlinks,
        "ai_visibility": _ai_visibility,
    }
    # Cache each section on its own and only when it succeeded, so a failed section is
    # retried on the next search instead of being pinned for a day.
    result, missing = {}, []
    for name in sections:
        hit = _dfs_cache.get(f"sd|{name}|{domain}|{location}")
        if hit is not None:
            result[name] = hit
        else:
            missing.append(name)
    if missing:
        with ThreadPoolExecutor(max_workers=len(missing)) as pool:
            futures = {name: pool.submit(_safe, sections[name], domain, location) for name in missing}
            for name, f in futures.items():
                result[name] = f.result()
                if result[name]["status"] == "ok":
                    _dfs_cache.set(f"sd|{name}|{domain}|{location}", result[name])

    result = {name: result[name] for name in sections}
    statuses = {v["status"] for v in result.values()}
    overall = "ok" if "ok" in statuses else next(iter(statuses))
    return {
        "status": overall,
        "message": next((v.get("message") for v in result.values() if v.get("message")), None) if overall != "ok" else None,
        "location": location,
        "location_name": LOCATIONS[location],
        "sections": result,
        "cached": not missing,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def keyword_gap(domain_a: str, domain_b: str, location: int = DEFAULT_LOCATION) -> Dict[str, object]:
    """Keywords both domains rank for, with each one's position."""
    if not dataforseo_configured():
        return {"status": "not_configured"}
    location = location if location in LOCATIONS else DEFAULT_LOCATION
    key = f"gap|{domain_a}|{domain_b}|{location}"
    hit = _dfs_cache.get(key)
    if hit is not None:
        return hit

    def run():
        r = _dfs_post("dataforseo_labs/google/domain_intersection/live", {
            "target1": domain_a, "target2": domain_b, **_lang(location), "limit": 50,
            "order_by": ["keyword_data.keyword_info.search_volume,desc"],
        })
        rows = []
        for it in _dig(r, "items", default=[]) or []:
            rows.append({
                "keyword": _dig(it, "keyword_data", "keyword"),
                "volume": _dig(it, "keyword_data", "keyword_info", "search_volume"),
                "position_a": _dig(it, "first_domain_serp_element", "rank_group"),
                "position_b": _dig(it, "second_domain_serp_element", "rank_group"),
            })
        return {"total": _dig(r, "total_count", default=0) or 0, "items": [x for x in rows if x["keyword"]]}

    out = _safe(run)
    if out["status"] == "ok":
        _dfs_cache.set(key, out)
    return out


def status() -> Dict[str, object]:
    return {
        "pagespeed": pagespeed_configured(),
        "dataforseo": dataforseo_configured(),
        "dataforseo_spent_today": budget.spent_today(),
        "dataforseo_daily_budget": budget.limit,
        "locations": [{"code": c, "name": n} for c, n in LOCATIONS.items()],
    }


# --------------------------------------------------------------------------- #
# AI prompt research: what people ask AI tools about a topic
# --------------------------------------------------------------------------- #

_TOPIC_OK = re.compile(r"^[\w][\w &'+.-]{1,58}[\w+]$", re.UNICODE)
_ESTIMATE["ai_prompts"] = 0.14
AI_PLATFORMS = {"google": "Google AI Overviews", "chat_gpt": "ChatGPT"}


def _bare(host: str) -> str:
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def ai_prompts(topic: str, domain: Optional[str], location: int = DEFAULT_LOCATION,
               platform: Optional[str] = None) -> Dict[str, object]:
    """Real questions people ask AI answer engines that contain `topic`, with AI search
    volume, trend, and which sites the AI answers cite (and whether `domain` is one)."""
    if not dataforseo_configured():
        return {"status": "not_configured"}
    topic = " ".join((topic or "").lower().split())
    if not _TOPIC_OK.match(topic):
        return {"status": "invalid", "message": "Enter a topic of 3–60 letters or numbers, e.g. “ai automation”."}
    location = location if location in LOCATIONS else DEFAULT_LOCATION
    if platform not in AI_PLATFORMS:
        platform = None
    if location != 2840 and platform == "chat_gpt":
        return {"status": "invalid", "message": "ChatGPT prompt data is only available for the United States."}
    if location != 2840:
        platform = "google"
    domain = _bare(domain) if domain else None

    key = f"prompts|{topic}|{location}|{platform}"
    hit = _dfs_cache.get(key)
    if hit is None:
        def run():
            task = {"target": [{"keyword": topic, "search_scope": ["question"]}], **_lang(location),
                    "limit": 30, "order_by": ["ai_search_volume,desc"]}
            if platform:
                task["platform"] = platform
            if not budget.reserve(_ESTIMATE["ai_prompts"]):
                raise DataForSEOError("budget_exceeded", "Today's search-data budget has been used up. It resets at midnight UTC.")
            return _dfs_post("ai_optimization/llm_mentions/search_mentions/live", task) or {}
        res = _safe(run)
        if res["status"] != "ok":
            return res
        hit = res["data"]
        _dfs_cache.set(key, hit)

    rows, source_counts = [], {}
    for it in hit.get("items") or []:
        sources = []
        for s in it.get("sources") or []:
            d = _bare(s.get("domain"))
            if d and all(x["domain"] != d for x in sources):
                sources.append({"domain": d, "url": s.get("url"), "title": s.get("title"), "rank": s.get("rank")})
        for s in sources:
            source_counts[s["domain"]] = source_counts.get(s["domain"], 0) + 1
        ours = next((s for s in sources if domain and (s["domain"] == domain or s["domain"].endswith("." + domain))), None)
        trend = sorted(it.get("monthly_searches") or [], key=lambda m: (m.get("year", 0), m.get("month", 0)))[-12:]
        rows.append({
            "question": it.get("question"),
            "platform": it.get("platform"),
            "volume": it.get("ai_search_volume") or 0,
            "trend": [m.get("search_volume") or 0 for m in trend],
            "answer": _plain(it.get("answer") or "")[:360],
            "sources": sources[:8],
            "cited": bool(ours),
            "cited_rank": ours.get("rank") if ours else None,
            "cited_url": ours.get("url") if ours else None,
        })

    top_sources = sorted(source_counts.items(), key=lambda kv: -kv[1])[:12]
    return {
        "status": "ok",
        "topic": topic,
        "location": location,
        "location_name": LOCATIONS[location],
        "platform": platform,
        "total": hit.get("total_count") or 0,
        "items": rows,
        "cited_count": sum(1 for r in rows if r["cited"]),
        "top_sources": [{"domain": d, "answers": n, "is_you": bool(domain and (d == domain or d.endswith("." + domain)))}
                        for d, n in top_sources],
        "your_answers": source_counts.get(domain, 0) if domain else 0,
    }
