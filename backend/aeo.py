"""Answer Engine Optimization (AEO) checks.

AEO is about whether AI answer engines (Google AI Overviews, ChatGPT search,
Perplexity, Claude, Copilot) can reach a page, understand it, and quote it.
Everything here is computed from the live page and its robots.txt; nothing is
estimated. Whether a site is *actually* cited in AI answers is measured
separately via DataForSEO (see integrations.py).
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple
from urllib.robotparser import RobotFileParser

# (user-agent token, operator, purpose)
# "answer" bots fetch pages to cite them in live AI answers; blocking them removes
# the site from those answers. "training" bots only collect model-training data —
# blocking those is a legitimate business choice, so it's reported, not scored.
AI_CRAWLERS: List[Tuple[str, str, str]] = [
    ("Googlebot", "Google (Search & AI Overviews)", "answer"),
    ("Bingbot", "Microsoft (Bing & Copilot)", "answer"),
    ("OAI-SearchBot", "OpenAI (ChatGPT search)", "answer"),
    ("ChatGPT-User", "OpenAI (ChatGPT browsing)", "answer"),
    ("PerplexityBot", "Perplexity", "answer"),
    ("Perplexity-User", "Perplexity (user requests)", "answer"),
    ("Claude-SearchBot", "Anthropic (Claude search)", "answer"),
    ("Claude-User", "Anthropic (Claude user requests)", "answer"),
    ("GPTBot", "OpenAI (training)", "training"),
    ("ClaudeBot", "Anthropic (training)", "training"),
    ("Google-Extended", "Google Gemini (training)", "training"),
    ("Applebot-Extended", "Apple Intelligence (training)", "training"),
    ("CCBot", "Common Crawl", "training"),
    ("meta-externalagent", "Meta AI (training)", "training"),
]

_QUESTION_RE = re.compile(
    # Without a "?", only count "What is…", "How to…", "How much…" style headings —
    # not marketing headings like "How it works" or "Who we are".
    r"^(what|how|why|when|where|who|which)\s+(is|are|was|were|do|does|did|can|could|should|will|would|to|much|many|long|often)\b",
    re.I,
)
_ANSWER_TYPES = {"FAQPage", "QAPage", "HowTo"}
_ENTITY_TYPES = {"Organization", "Corporation", "LocalBusiness", "ProfessionalService", "Person", "NewsMediaOrganization", "OnlineStore"}
_ARTICLE_TYPES = {"Article", "BlogPosting", "NewsArticle", "TechArticle", "Report", "ScholarlyArticle"}


def walk_jsonld(data) -> List[dict]:
    """Every JSON-LD node (dict with @type), however deeply nested in @graph / properties."""
    out: List[dict] = []
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            if node.get("@type"):
                out.append(node)
            stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
    return out


def _types(node: dict) -> List[str]:
    t = node.get("@type")
    return [str(x) for x in (t if isinstance(t, list) else [t])]


def is_question(text: str) -> bool:
    text = text.strip()
    return text.endswith("?") or bool(_QUESTION_RE.match(text))


def _crawler_access(robots_text: str, page_url: str) -> List[Dict[str, object]]:
    rp = RobotFileParser()
    rp.parse(robots_text.splitlines())
    lowered = robots_text.lower()
    out = []
    for agent, owner, purpose in AI_CRAWLERS:
        allowed = rp.can_fetch(agent, page_url) if robots_text else True
        named = bool(re.search(r"(?im)^\s*user-agent:\s*" + re.escape(agent.lower()) + r"\s*$", lowered))
        out.append({"agent": agent, "owner": owner, "purpose": purpose, "allowed": allowed, "named_in_robots": named})
    return out


def _avg_sentence_words(paragraphs: List[str]) -> Optional[float]:
    sentences = []
    for p in paragraphs:
        sentences += [s for s in re.split(r"(?<=[.!?])\s+", p) if len(s.split()) >= 3]
    if len(sentences) < 5:
        return None
    return round(sum(len(s.split()) for s in sentences) / len(sentences), 1)


def analyze(*, parser, page_url: str, robots_text: str, llms_txt: Optional[str],
            jsonld_nodes: List[dict], word_count: int, robots_meta: str, check) -> Tuple[List[dict], Dict[str, object]]:
    """Return (checks, details). `check` is auditor._check, passed in to avoid a circular import."""
    PASS, WARN, FAIL, INFO = "pass", "warning", "fail", "info"
    checks: List[dict] = []
    add = checks.append

    # Three lenses on AI search:
    #   AIO — Google AI Overviews (Googlebot access, quotable snippets, citations in Overviews)
    #   GEO — generative engines: ChatGPT, Perplexity, Claude, Copilot (access, rendering, trust)
    #   AEO — answer-shaped content any engine can lift (questions, direct answers, FAQ markup)

    # --- AIO: can Google use this page in AI Overviews? ---------------------
    crawlers = _crawler_access(robots_text, page_url)
    google = next(c for c in crawlers if c["agent"] == "Googlebot")
    add(check("aio_googlebot", "aio", "Googlebot allowed", PASS if google["allowed"] else FAIL,
              "robots.txt lets Googlebot crawl this page, which AI Overviews require."
              if google["allowed"] else "robots.txt blocks Googlebot, so the page can't appear in Google results or AI Overviews.", 2))

    snippet_block = re.search(r"nosnippet|max-snippet\s*:\s*0\b", robots_meta or "")
    add(check("ai_snippets", "aio", "Snippets allowed", FAIL if snippet_block else PASS,
              "A nosnippet / max-snippet:0 directive stops Google quoting this page, including in AI Overviews."
              if snippet_block else "No nosnippet directive, so Google may quote this page in AI Overviews.", 1.5))

    # --- GEO: can generative engines reach, read and trust it? --------------
    other_bots = [c for c in crawlers if c["purpose"] == "answer" and c["agent"] != "Googlebot"]
    blocked = [c["agent"] for c in other_bots if not c["allowed"]]
    if not blocked:
        add(check("ai_crawlers", "geo", "AI answer crawlers allowed", PASS,
                  "robots.txt lets ChatGPT search, Perplexity, Claude and Bing/Copilot fetch this page.", 2))
    elif len(blocked) < len(other_bots):
        add(check("ai_crawlers", "geo", "AI answer crawlers allowed", WARN,
                  f"robots.txt blocks {', '.join(blocked)}, so the page can't be cited in those AI answers.", 2))
    else:
        add(check("ai_crawlers", "geo", "AI answer crawlers allowed", FAIL,
                  "robots.txt blocks every AI answer crawler, so no AI assistant can cite this page.", 2))

    training_blocked = [c["agent"] for c in crawlers if c["purpose"] == "training" and not c["allowed"]]
    add(check("ai_training", "geo", "AI training crawlers", INFO,
              f"Blocked: {', '.join(training_blocked)}. This only affects model training, not AI search citations."
              if training_blocked else "No AI training crawlers are blocked. That's a business choice; it doesn't affect AI search citations.", 0))

    if word_count >= 300:
        add(check("ai_rendered", "geo", "Content readable without JavaScript", PASS,
                  f"{word_count:,} words are in the HTML itself, which AI crawlers read directly.", 2))
    elif word_count >= 100:
        add(check("ai_rendered", "geo", "Content readable without JavaScript", WARN,
                  f"Only {word_count:,} words are in the HTML. Most AI crawlers don't run JavaScript, so they see little content.", 2))
    else:
        add(check("ai_rendered", "geo", "Content readable without JavaScript", FAIL,
                  f"{word_count:,} words in the HTML. Most AI crawlers (GPTBot, ClaudeBot, PerplexityBot) don't run JavaScript, so this page looks empty to them.", 2))

    # --- 2. Is the content shaped like answers? -----------------------------
    blocks = parser.blocks
    questions = []
    for i, (kind, level, text) in enumerate(blocks):
        if kind != "h" or level < 2 or not is_question(text):
            continue
        answer = None
        for kind2, _lvl, text2 in blocks[i + 1:]:
            if kind2 == "h":
                break
            if kind2 == "p":
                answer = text2
                break
        words = len(answer.split()) if answer else 0
        questions.append({
            "question": text,
            "answer": (answer[:280] + "…") if answer and len(answer) > 280 else answer,
            "answer_words": words,
            "concise": 15 <= words <= 90,
        })

    nq = len(questions)
    add(check("question_headings", "aeo", "Question-style headings", PASS if nq >= 2 else WARN,
              f"{nq} headings are phrased as questions people ask — the format answer engines match against."
              if nq >= 2 else (f"Only {nq} heading is phrased as a question." if nq == 1
                               else "No headings are phrased as questions (What / How / Why …?). AI answers are built from question-and-answer passages."), 1.5))

    if nq:
        concise = sum(1 for q in questions if q["concise"])
        ratio = concise / nq
        add(check("direct_answers", "aeo", "Direct answers under questions", PASS if ratio >= 0.5 else WARN if concise else FAIL,
                  f"{concise} of {nq} questions are followed by a 15–90 word answer paragraph — the length AI engines tend to quote.", 1.5))
    else:
        add(check("direct_answers", "aeo", "Direct answers under questions", INFO,
                  "No question headings to evaluate.", 0))

    structured = parser.lists + parser.tables
    add(check("structured_content", "aeo", "Lists & tables", PASS if structured else WARN,
              f"{parser.lists} lists and {parser.tables} tables. Structured content is easy for AI to extract."
              if structured else "No lists or tables. Steps, comparisons and specs are cited more often when structured.", 1))

    avg = _avg_sentence_words([t for k, _l, t in blocks if k == "p"])
    if avg is None:
        add(check("readability", "aeo", "Sentence length", INFO, "Not enough paragraph text to measure.", 0))
    else:
        add(check("readability", "aeo", "Sentence length", PASS if avg <= 22 else WARN,
                  f"Average {avg} words per sentence. Short, plain sentences are easier for AI to lift as answers.", 0.75, avg))

    # --- 3. Can AI trust and attribute it? ---------------------------------
    types = set()
    for n in jsonld_nodes:
        types.update(_types(n))
    answer_types = sorted(types & _ANSWER_TYPES)
    faq_count = sum(
        len(n.get("mainEntity") or []) if isinstance(n.get("mainEntity"), list) else 1
        for n in jsonld_nodes if "FAQPage" in _types(n)
    )
    add(check("answer_schema", "aeo", "FAQ / HowTo structured data", PASS if answer_types else WARN,
              f"{', '.join(answer_types)} markup found" + (f" with {faq_count} Q&A pairs." if faq_count else ".")
              if answer_types else "No FAQPage, QAPage or HowTo markup. It labels question-and-answer content explicitly for machines.", 1.25))

    entity_nodes = [n for n in jsonld_nodes if set(_types(n)) & _ENTITY_TYPES]
    same_as = []
    for n in entity_nodes:
        sa = n.get("sameAs")
        same_as += sa if isinstance(sa, list) else [sa] if isinstance(sa, str) else []
    if entity_nodes and same_as:
        add(check("entity_schema", "geo", "Brand entity markup", PASS,
                  f"Organization/Person markup links to {len(same_as)} official profiles (sameAs), helping AI identify the brand.", 1))
    elif entity_nodes:
        add(check("entity_schema", "geo", "Brand entity markup", WARN,
                  "Organization/Person markup is present but has no sameAs links to official profiles (LinkedIn, Wikipedia, etc.).", 1))
    else:
        add(check("entity_schema", "geo", "Brand entity markup", WARN,
                  "No Organization or Person markup. AI engines rely on it to know who is behind the content.", 1))

    meta = parser.meta
    author = meta.get("author") or meta.get("article:author")
    published = meta.get("article:published_time")
    modified = meta.get("article:modified_time") or meta.get("og:updated_time")
    for n in jsonld_nodes:
        if not author and n.get("author"):
            a = n["author"]
            a = a[0] if isinstance(a, list) and a else a
            author = a.get("name") if isinstance(a, dict) else str(a)
        published = published or n.get("datePublished")
        modified = modified or n.get("dateModified")
    has_date = bool(published or modified or parser.time_tags)
    signals = int(bool(author)) + int(has_date)
    add(check("authorship", "geo", "Author & freshness signals", PASS if signals == 2 else WARN,
              "Author and publish/update dates are marked up." if signals == 2 else
              ("Author found, but no publish or update date." if author else
               "Dates found, but no author." if has_date else
               "No author or date signals. AI engines favour content with clear authorship and recent updates."), 1))

    if llms_txt is not None:
        add(check("llms_txt", "geo", "llms.txt", PASS, "/llms.txt is published, giving AI tools a curated map of the site.", 0.5))
    else:
        add(check("llms_txt", "geo", "llms.txt", WARN,
                  "No /llms.txt. It's an emerging, optional convention for pointing AI tools at your key pages.", 0.5))

    details = {
        "crawlers": crawlers,
        "questions": questions[:20],
        "question_count": nq,
        "schema_types": sorted(types),
        "answer_schema": answer_types,
        "faq_count": faq_count,
        "entity_same_as": same_as[:10],
        "author": author,
        "published": published,
        "modified": modified,
        "lists": parser.lists,
        "tables": parser.tables,
        "avg_sentence_words": avg,
        "llms_txt": llms_txt[:1500] if llms_txt else None,
    }
    return checks, details


# --------------------------------------------------------------------------- #
# Data-driven checks: is the site actually cited? (needs DataForSEO data)
# --------------------------------------------------------------------------- #

_TOPIC_STOP = {
    "the", "and", "for", "with", "your", "our", "you", "best", "top", "home", "page", "official", "site",
    "website", "welcome", "inc", "ltd", "llc", "com", "online", "free", "new", "india", "usa",
}
# Platforms AI cites for almost everything; shown, but not treated as business competitors.
PLATFORM_DOMAINS = {
    "youtube.com", "reddit.com", "wikipedia.org", "en.wikipedia.org", "linkedin.com", "facebook.com", "quora.com",
    "medium.com", "x.com", "twitter.com", "instagram.com", "tiktok.com", "github.com", "amazon.com",
    "indeed.com", "glassdoor.com", "forbes.com", "google.com", "support.google.com", "pinterest.com",
}


def _phrases(text: str) -> List[str]:
    words = [w for w in re.findall(r"[a-z][a-z0-9+.-]*", (text or "").lower())]
    out = []
    for a, b in zip(words, words[1:]):
        if a not in _TOPIC_STOP and b not in _TOPIC_STOP and len(a) > 1 and len(b) > 1:
            out.append(f"{a} {b}")
    return out


def auto_topic(report: Dict[str, object], search: Optional[Dict[str, object]]) -> Optional[str]:
    """Best guess at what the site sells, from what it ranks for, then how it describes itself."""
    brand = report["domain"].split(".")[0].lower()

    def ok(phrase: str) -> bool:
        return bool(phrase) and brand not in phrase.replace(" ", "") and 3 <= len(phrase) <= 60

    ranked = (((search or {}).get("sections") or {}).get("keywords") or {}).get("data") or {}
    for k in ranked.get("items") or []:
        kw = (k.get("keyword") or "").lower()
        if " " in kw and ok(kw) and (k.get("volume") or 0) >= 50:
            return kw
    seo = report.get("seo") or {}
    for source in (seo.get("title"), seo.get("description"), " ".join(seo.get("h1") or [])):
        for p in _phrases(source or ""):
            if ok(p):
                return p
    for k in report.get("keywords") or []:
        if " " in k["keyword"] and ok(k["keyword"]):
            return k["keyword"]
    return None


def visibility_checks(search: Optional[Dict[str, object]], prompts: Optional[Dict[str, object]], check) -> List[dict]:
    """Turn real citation data into scored GEO / AIO checks. Missing data adds no checks."""
    PASS, WARN, FAIL = "pass", "warning", "fail"
    out: List[dict] = []
    sections = (search or {}).get("sections") or {}

    ai = (sections.get("ai_visibility") or {})
    if ai.get("status") == "ok":
        data = ai["data"]
        by = {p["platform"]: p["mentions"] for p in data.get("platforms") or []}
        g, c = by.get("google", 0), by.get("chat_gpt", 0)
        out.append(check("aio_citations", "aio", "Cited in Google AI Overviews", PASS if g else FAIL,
                         f"Cited in {g:,} tracked AI Overview answers." if g else "Not cited in any tracked Google AI Overview yet.", 2.5))
        if (search or {}).get("location") == 2840:
            out.append(check("geo_chatgpt", "geo", "Cited by ChatGPT", PASS if c else FAIL,
                             f"Cited in {c:,} tracked ChatGPT answers." if c else "Not cited in any tracked ChatGPT answer yet.", 2.5))

    ov = (sections.get("overview") or {})
    if ov.get("status") == "ok":
        top10 = (ov["data"].get("pos_1") or 0) + (ov["data"].get("pos_2_3") or 0) + (ov["data"].get("pos_4_10") or 0)
        out.append(check("aio_rankings", "aio", "Page-one Google rankings", PASS if top10 >= 10 else WARN if top10 else FAIL,
                         f"{top10:,} keywords rank on Google's first page. AI Overviews mostly cite pages that already rank there."
                         if top10 else "No first-page Google rankings. AI Overviews rarely cite pages outside the top 10.", 1.5))

    if prompts and prompts.get("status") == "ok" and prompts.get("items"):
        for platform, cat, cid, name in (("google", "aio", "aio_topic", "AI Overviews for your topic"),
                                         ("chat_gpt", "geo", "geo_topic", "ChatGPT answers for your topic")):
            rows = [r for r in prompts["items"] if r["platform"] == platform]
            if not rows:
                continue
            cited = sum(1 for r in rows if r["cited"])
            share = cited / len(rows)
            out.append(check(cid, cat, name, PASS if share >= 0.2 else WARN if cited else FAIL,
                             f"Cited in {cited} of the top {len(rows)} AI answers about “{prompts['topic']}”.", 2))
    for c in out:
        c["data_driven"] = True
    return out


def competitor_summary(domain: str, search: Optional[Dict[str, object]], prompts: Optional[Dict[str, object]]) -> Dict[str, object]:
    """Who the site competes with — on Google, and inside AI answers."""
    sections = (search or {}).get("sections") or {}
    comp = sections.get("competitors") or {}
    organic = comp["data"]["items"] if comp.get("status") == "ok" else []

    ai_rivals: Dict[str, Dict[str, object]] = {}
    if prompts and prompts.get("status") == "ok":
        for r in prompts.get("items") or []:
            for s in r.get("sources") or []:
                d = s["domain"]
                if d == domain or d.endswith("." + domain):
                    continue
                e = ai_rivals.setdefault(d, {"domain": d, "answers": 0, "volume": 0, "questions": [],
                                             "is_platform": d in PLATFORM_DOMAINS or d.split(".", 1)[-1] in PLATFORM_DOMAINS})
                e["answers"] += 1
                e["volume"] += r.get("volume") or 0
                if len(e["questions"]) < 3:
                    e["questions"].append(r["question"])
    ai_list = sorted(ai_rivals.values(), key=lambda e: (-e["answers"], -e["volume"]))
    business = [e for e in ai_list if not e["is_platform"]]

    organic_set = {c["domain"].removeprefix("www.") for c in organic}
    both = [e["domain"] for e in business if e["domain"] in organic_set]
    return {
        "organic": organic,
        "ai": business[:12],
        "ai_platforms": [e for e in ai_list if e["is_platform"]][:6],
        "in_both": both,
        "topic": (prompts or {}).get("topic"),
        "ai_status": (prompts or {}).get("status"),
        "organic_status": comp.get("status"),
    }
