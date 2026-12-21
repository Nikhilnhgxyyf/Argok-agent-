"""Technical audit: turns crawl output into issues and the Website Health index.

Website Health is **technical readiness only**. It never mixes in AI-visibility data, and it is
shown as ESTIMATED because its weights are conventions (``HEALTH_VERSION``), not validated
findings. Each individual check result (pass counts over crawled pages) is MEASURED.

Health definition (``health-v1``)
---------------------------------
For every check i with weight w_i that is applicable to at least one crawled page/site:

    rate_i  = passed_i / applicable_i                    (0..1)
    Health  = 100 * sum_i(w_i * rate_i) / sum_i(w_i)     over applicable checks only

If no HTML page was crawled, Health is N/A (never 0). Checks that do not apply (e.g. image-alt
on pages without images) are excluded rather than counted as passes. The crawl is a *sample*
(``max_pages``); the result describes the crawled pages, not the whole site.
"""
from __future__ import annotations

import re
import zlib
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

from ..models import Issue, Quality
from .issue_classifier import vendor_issue_to_issue

HEALTH_VERSION = "health-v1"
THIN_WORDS = 200
SLOW_MS = 2500
NEAR_DUP_JACCARD = 0.9
SHINGLE = 5
MAX_DUP_PAGES = 200

# ---------------------------------------------------------------------------------------------
# page-level issues
# ---------------------------------------------------------------------------------------------


def _is_html_ok(p: dict) -> bool:
    return bool(p.get("html")) and 200 <= (p.get("status_code") or 0) < 300


def page_issues(p: dict) -> list[Issue]:
    url = p.get("url", "")
    out: list[Issue] = []

    def add(code, sev, msg, cat="technical"):
        out.append(Issue(code=code, severity=sev, message=msg, url=url, category=cat))

    status = p.get("status_code") or 0
    if p.get("error_kind") == "too_large":
        add("page.too_large", "warning", "Page is larger than the crawler size limit and was not analysed")
        return out
    if p.get("error"):
        add("fetch.error", "error", f"Page could not be fetched: {p['error']}")
        return out
    if status >= 400:
        add("http.error", "error", f"HTTP {status}", "indexing")
        return out
    if not _is_html_ok(p):
        return out

    title = p.get("title", "")
    if not title:
        add("title.missing", "error", "Missing <title>", "content")
    elif len(title) < 15 or len(title) > 70:
        add("title.length", "warning", f"Title length is {len(title)} characters (guideline: 15-70)", "content")
    md = p.get("meta_description", "")
    if not md:
        add("meta.missing", "warning", "Missing meta description", "content")
    elif len(md) < 50 or len(md) > 170:
        add("meta.length", "info", f"Meta description length is {len(md)} characters (guideline: 50-170)", "content")
    h1c = p.get("h1_count", 0)
    if h1c == 0:
        add("h1.missing", "error", "Missing H1", "content")
    elif h1c > 1:
        add("h1.multiple", "warning", f"{h1c} H1 elements", "content")
    if not p.get("canonical"):
        add("canonical.missing", "warning", "No canonical URL declared", "indexing")
    if p.get("noindex"):
        add("indexing.noindex", "info", "Page is set to noindex (check this is intentional)", "indexing")
    if not p.get("viewport"):
        add("viewport.missing", "warning", "Missing viewport meta tag (mobile rendering)")
    if not (p.get("security") or {}).get("is_https", str(p.get("url", "")).startswith("https://")):
        add("https.missing", "error", "Page is served over HTTP, not HTTPS")
    if (p.get("security") or {}).get("mixed_content"):
        add("https.mixed_content", "error", f"{p['security']['mixed_content']} insecure (http://) resource(s) on an HTTPS page")
    if not p.get("schema_types"):
        add("schema.missing", "warning", "No structured data (JSON-LD / microdata) found", "structured_data")
    if (p.get("structured_data") or {}).get("jsonld_invalid"):
        add("schema.invalid", "warning", f"{p['structured_data']['jsonld_invalid']} JSON-LD block(s) are not valid JSON", "structured_data")
    if p.get("indexable") and p.get("word_count", 0) < THIN_WORDS:
        add("content.thin", "warning", f"Thin content: {p.get('word_count', 0)} words (guideline: >= {THIN_WORDS})", "content")
    if p.get("images_missing_alt"):
        add("images.alt_missing", "warning", f"{p['images_missing_alt']} image(s) without an alt attribute", "content")
    if (p.get("response_ms") or 0) > SLOW_MS:
        add("speed.slow", "info", f"Slow response: {p['response_ms']} ms (measured from the machine running ARGOS)")
    if not p.get("og_tags"):
        add("social.og_missing", "info", "No Open Graph tags", "content")
    if p.get("extra", {}).get("truncated_body"):
        add("page.truncated", "info", "Page was truncated at the size limit; some checks may be incomplete")
    return out


# ---------------------------------------------------------------------------------------------
# duplicate content
# ---------------------------------------------------------------------------------------------


def _shingles(text: str) -> set[int]:
    words = re.findall(r"\w+", text.lower())
    if len(words) < SHINGLE:
        return set()
    # crc32, not hash(): Python's str hash is randomised per process and results must be reproducible
    return {zlib.crc32(" ".join(words[i:i + SHINGLE]).encode()) for i in range(len(words) - SHINGLE + 1)}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def duplicate_groups(pages: list[dict]) -> dict[str, list[list[str]]]:
    """Groups of URLs sharing a title / meta description / exact body / near-identical body.

    Only indexable, canonical-to-self HTML pages are compared (pages that point their canonical
    elsewhere are *supposed* to duplicate another URL).
    """
    cand = [p for p in pages if _is_html_ok(p) and p.get("indexable") and p.get("canonical_kind") != "canonicalised"]
    out: dict[str, list[list[str]]] = {"title": [], "meta_description": [], "content_exact": [], "content_near": []}

    def group(key: str, fn: Callable[[dict], str]):
        buckets: dict[str, list[str]] = {}
        for p in cand:
            v = fn(p).strip().lower()
            if v:
                buckets.setdefault(v, []).append(p["url"])
        out[key] = [urls for urls in buckets.values() if len(urls) > 1]

    group("title", lambda p: p.get("title", ""))
    group("meta_description", lambda p: p.get("meta_description", ""))
    group("content_exact", lambda p: p.get("body_hash", "") if p.get("word_count", 0) >= 50 else "")

    exact_urls = {u for g in out["content_exact"] for u in g}
    pool = [p for p in cand if p.get("word_count", 0) >= 80 and p["url"] not in exact_urls][:MAX_DUP_PAGES]
    sh = {p["url"]: _shingles(p.get("body_text", "")) for p in pool}
    urls = [p["url"] for p in pool]
    parent = {u: u for u in urls}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(urls)):
        for j in range(i + 1, len(urls)):
            if jaccard(sh[urls[i]], sh[urls[j]]) >= NEAR_DUP_JACCARD:
                parent[find(urls[i])] = find(urls[j])
    groups: dict[str, list[str]] = {}
    for u in urls:
        groups.setdefault(find(u), []).append(u)
    out["content_near"] = [g for g in groups.values() if len(g) > 1]
    return out


# ---------------------------------------------------------------------------------------------
# site-level issues
# ---------------------------------------------------------------------------------------------


def site_issues(*, robots: dict, sitemap: dict, ai_access: list[dict], pages: list[dict], dups: dict,
                broken_links: list[dict], truncated: bool, start_url: str) -> list[Issue]:
    out: list[Issue] = []

    def add(code, sev, msg, cat="technical", url=""):
        out.append(Issue(code=code, severity=sev, message=msg, url=url or start_url, category=cat))

    rs = robots.get("status")
    if rs in ("unreachable", "blocked"):
        add("robots.unreachable", "error", robots.get("note") or "robots.txt could not be fetched or disallows the crawl", "indexing")
    elif rs == "not_found":
        add("robots.missing", "info", "No robots.txt found (not an error; crawlers assume everything is allowed)", "indexing")
    if rs in ("ok", "not_found"):
        if not sitemap.get("found") and not sitemap.get("skipped"):
            add("sitemap.missing", "warning", "No XML sitemap found (checked robots.txt Sitemap: lines and /sitemap.xml)", "indexing")
        elif sitemap.get("found") and not sitemap.get("declared_in_robots"):
            add("sitemap.not_in_robots", "info", "Sitemap exists but is not declared with a Sitemap: line in robots.txt", "indexing")
        for f in sitemap.get("files", []):
            if f.get("error") and sitemap.get("declared_in_robots"):
                add("sitemap.error", "warning", f"Sitemap {f['url']} could not be used: {f['error']}", "indexing")
    for r in ai_access:
        if r["allowed"] is False and r["purpose"] in ("search", "user_fetch") and r["token"] not in ("Googlebot", "Bingbot"):
            add("ai.search_bot_blocked", "warning",
                f"robots.txt disallows {r['token']} ({r['vendor']}, {r['purpose']}): AI search features from this vendor are asked not to use the site", "ai_access")
        elif r["allowed"] is False and r["token"] in ("Googlebot", "Bingbot"):
            add("ai.search_engine_blocked", "error", f"robots.txt disallows {r['token']}: the site is asked not to be crawled by this search engine", "ai_access")
    blocked_training = [r["token"] for r in ai_access if r["allowed"] is False and r["purpose"] == "training"]
    if blocked_training:
        add("ai.training_blocked", "info", "Training crawlers disallowed in robots.txt: " + ", ".join(blocked_training) +
            " (a legitimate choice; shown for awareness)", "ai_access")
    for key, label in (("title", "title"), ("meta_description", "meta description"), ("content_exact", "identical content"), ("content_near", "near-identical content")):
        for g in dups.get(key, []):
            add(f"duplicate.{key}", "warning", f"{len(g)} pages share the same {label}: " + ", ".join(g[:3]) + ("..." if len(g) > 3 else ""), "content", g[0])
    if broken_links:
        targets = sorted({b["target"] for b in broken_links})
        add("links.broken", "error", f"{len(broken_links)} internal link(s) point to {len(targets)} crawled URL(s) that return errors", "links", targets[0])
    home = next((p for p in pages if _is_html_ok(p) and p.get("depth") == 0), None)
    if home:
        sd = home.get("structured_data") or {}
        types = set(home.get("schema_types") or [])
        if not (types & {"Organization", "Corporation", "LocalBusiness", "OnlineStore", "WebSite", "Brand"}):
            add("entity.no_organization_schema", "warning",
                "Home page declares no Organization/WebSite structured data, which helps machines identify the brand entity", "structured_data", home["url"])
        elif sd.get("organization") and not sd["organization"].get("same_as"):
            add("entity.no_sameas", "info", "Organization schema has no sameAs links to official profiles", "structured_data", home["url"])
    if truncated:
        add("crawl.truncated", "info", "Crawl stopped at its limits; results describe the crawled sample, not the whole site")
    return out


# ---------------------------------------------------------------------------------------------
# health index
# ---------------------------------------------------------------------------------------------


@dataclass
class Check:
    id: str
    label: str
    weight: float
    scope: str                      # page | site
    applicable: Callable[[dict], bool]
    passed: Callable[[dict], bool]


def _page_checks() -> list[Check]:
    ok = _is_html_ok
    return [
        Check("title_present", "Pages have a title", 3.0, "page", ok, lambda p: bool(p.get("title"))),
        Check("title_length", "Title length 15-70 chars", 1.0, "page", lambda p: ok(p) and bool(p.get("title")), lambda p: 15 <= len(p["title"]) <= 70),
        Check("meta_present", "Pages have a meta description", 2.0, "page", ok, lambda p: bool(p.get("meta_description"))),
        Check("meta_length", "Meta description 50-170 chars", 1.0, "page", lambda p: ok(p) and bool(p.get("meta_description")), lambda p: 50 <= len(p["meta_description"]) <= 170),
        Check("h1_single", "Exactly one H1", 2.0, "page", ok, lambda p: p.get("h1_count", 0) == 1),
        Check("canonical", "Canonical URL declared", 1.5, "page", ok, lambda p: bool(p.get("canonical"))),
        Check("viewport", "Viewport meta tag", 1.0, "page", ok, lambda p: bool(p.get("viewport"))),
        Check("lang", "html lang attribute", 1.0, "page", ok, lambda p: bool(p.get("html_lang"))),
        Check("https", "Served over HTTPS", 2.0, "page", ok, lambda p: str(p.get("url", "")).startswith("https://")),
        Check("no_mixed_content", "No mixed content", 1.0, "page", lambda p: ok(p) and str(p.get("url", "")).startswith("https://"),
              lambda p: not (p.get("security") or {}).get("mixed_content")),
        Check("structured_data", "Structured data present", 1.5, "page", ok, lambda p: bool(p.get("schema_types"))),
        Check("content_depth", f"At least {THIN_WORDS} words", 1.5, "page", lambda p: ok(p) and p.get("indexable"), lambda p: p.get("word_count", 0) >= THIN_WORDS),
        Check("image_alt", "Images have alt attributes", 1.0, "page", lambda p: ok(p) and p.get("images_total", 0) > 0, lambda p: p.get("images_missing_alt", 0) == 0),
        Check("response_time", f"Response under {SLOW_MS} ms", 0.5, "page", lambda p: ok(p) and bool(p.get("response_ms")), lambda p: p["response_ms"] <= SLOW_MS),
        Check("crawl_success", "Crawled URLs return 2xx/3xx", 3.0, "page", lambda p: bool(p.get("status_code")) or bool(p.get("error")),
              lambda p: 0 < (p.get("status_code") or 0) < 400),
    ]


def compute_health(pages: list[dict], *, robots: dict, sitemap: dict, ai_access: list[dict], dups: dict,
                   weights_override: Optional[dict[str, float]] = None) -> dict[str, Any]:
    html_pages = [p for p in pages if _is_html_ok(p)]
    checks_out: list[dict] = []

    def record(cid, label, weight, applicable_n, passed_n, scope, note=""):
        if weights_override and cid in weights_override:
            weight = float(weights_override[cid])
        rate = (passed_n / applicable_n) if applicable_n else None
        checks_out.append({"id": cid, "label": label, "weight": weight, "scope": scope, "applicable": applicable_n,
                           "passed": passed_n, "failed": applicable_n - passed_n, "rate": rate, "note": note})

    for c in _page_checks():
        app = [p for p in pages if c.applicable(p)]
        record(c.id, c.label, c.weight, len(app), sum(1 for p in app if c.passed(p)), "page")

    # site-level checks
    rs = robots.get("status")
    if rs:
        record("robots_reachable", "robots.txt reachable (or absent)", 2.0, 1, int(rs in ("ok", "not_found")), "site")
    if rs in ("ok", "not_found") and not sitemap.get("skipped"):
        record("sitemap", "XML sitemap found", 2.0, 1, int(bool(sitemap.get("found"))), "site")
    known = [r for r in ai_access if r["allowed"] is not None and r["purpose"] in ("search", "user_fetch")]
    if known:
        record("ai_search_access", "robots.txt permits AI search / user-fetch bots (policy only)", 2.0, len(known),
               sum(1 for r in known if r["allowed"]), "site", "Policy only: does not prove crawler access")
    n_html = len(html_pages)
    if n_html:
        html_urls = {p["url"] for p in html_pages}
        dup_titles = {u for g in dups.get("title", []) for u in g} & html_urls
        record("unique_titles", "Unique titles", 1.0, n_html, n_html - len(dup_titles), "site")
        dup_content = {u for k in ("content_exact", "content_near") for g in dups.get(k, []) for u in g} & html_urls
        record("unique_content", "No duplicate content", 1.5, n_html, n_html - len(dup_content), "site")

    scored = [c for c in checks_out if c["applicable"] > 0 and c["weight"] > 0]
    if not html_pages or not scored:
        return {"version": HEALTH_VERSION, "score": None, "quality": Quality.UNAVAILABLE.value, "n_pages": len(html_pages),
                "checks": checks_out, "note": "No HTML pages were crawled, so no health index can be computed."}
    total_w = sum(c["weight"] for c in scored)
    score = 100.0 * sum(c["weight"] * c["rate"] for c in scored) / total_w
    return {"version": HEALTH_VERSION, "score": score, "quality": Quality.ESTIMATED.value, "n_pages": len(html_pages),
            "n_crawled": len(pages), "checks": checks_out,
            "note": "Composite index over measured checks with convention weights (not validated). Describes the crawled sample only."}


# ---------------------------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------------------------


def audit_crawl(output) -> dict[str, Any]:
    """Run the full deterministic audit over a CrawlOutput. Mutates pages (adds issues_struct)."""
    pages = output.pages
    dups = duplicate_groups(pages)
    all_issues: list[Issue] = []
    for p in pages:
        issues = page_issues(p)
        for msg in p.get("issues", []):
            issues.append(vendor_issue_to_issue(msg, p["url"]))
        for msg in output.site_vendor_issues.get(p["url"], []):
            issues.append(vendor_issue_to_issue(msg, p["url"]))
        # de-duplicate by (code, message)
        seen, uniq = set(), []
        for i in issues:
            if (i.code, i.message) not in seen:
                seen.add((i.code, i.message))
                uniq.append(i)
        p["issues_struct"] = [asdict(i) for i in uniq]
        all_issues.extend(uniq)
    s_issues = site_issues(robots=output.robots, sitemap=output.sitemap, ai_access=output.ai_access, pages=pages, dups=dups,
                           broken_links=output.broken_links, truncated=output.truncated, start_url=output.start_url)
    health = compute_health(pages, robots=output.robots, sitemap=output.sitemap, ai_access=output.ai_access, dups=dups)
    return {"site_issues": [asdict(i) for i in s_issues], "page_issue_count": len(all_issues), "health": health, "duplicates": dups}
