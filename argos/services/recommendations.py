"""Deterministic recommendation rules. Every recommendation cites the evidence that triggered it and is a *suggested action*,
never a prediction of ranking or traffic impact."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Mapping, Optional, Sequence

SEV_ORDER = {"error": 0, "warning": 1, "info": 2}

CODE_TITLES = {
    "title.missing": "Add a <title> to pages that lack one", "title.length": "Fix title lengths", "meta.missing": "Add meta descriptions",
    "meta.length": "Adjust meta description length", "h1.missing": "Add an H1 heading", "h1.multiple": "Use a single H1 per page",
    "canonical.missing": "Declare canonical URLs", "indexing.noindex": "Review pages set to noindex", "viewport.missing": "Add a viewport meta tag",
    "https.missing": "Serve pages over HTTPS", "https.mixed_content": "Remove insecure (http://) resources from HTTPS pages",
    "schema.missing": "Add structured data (schema.org)", "schema.invalid": "Fix invalid JSON-LD", "content.thin": "Expand thin pages",
    "images.alt_missing": "Add alt text to images", "speed.slow": "Investigate slow responses", "social.og_missing": "Add Open Graph tags",
    "http.error": "Fix pages returning HTTP errors", "fetch.error": "Fix pages that could not be fetched", "page.too_large": "Reduce very large pages",
    "robots.unreachable": "Make robots.txt reachable", "sitemap.missing": "Publish an XML sitemap", "sitemap.not_in_robots": "Declare the sitemap in robots.txt",
    "sitemap.error": "Fix sitemap errors", "ai.search_bot_blocked": "Review robots.txt rules for AI search bots",
    "ai.search_engine_blocked": "robots.txt blocks a major search engine", "duplicate.title": "Make page titles unique",
    "duplicate.meta_description": "Make meta descriptions unique", "duplicate.content_exact": "Resolve identical pages",
    "duplicate.content_near": "Resolve near-duplicate pages", "links.broken": "Fix broken internal links",
    "entity.no_organization_schema": "Add Organization/WebSite structured data to the home page", "entity.no_sameas": "Add sameAs links to Organization schema",
}
# info-level awareness items that are not worth a recommendation card
SKIP_CODES = {"crawl.truncated", "ai.training_blocked", "robots.missing", "page.truncated"}


def website_recommendations(site_issues: Sequence[Mapping], pages: Sequence[Mapping]) -> list[dict]:
    groups: dict[str, dict] = {}

    def add(code: str, sev: str, msg: str, url: str):
        g = groups.setdefault(code, {"sev": sev, "msg": msg, "urls": []})
        if SEV_ORDER.get(sev, 3) < SEV_ORDER.get(g["sev"], 3):
            g["sev"] = sev
        if url and url not in g["urls"]:
            g["urls"].append(url)

    for i in site_issues:
        add(i["code"], i["severity"], i["message"], i.get("url", ""))
    for p in pages:
        # crawler records hold vendored issue *strings* in "issues" and structured dicts in "issues_struct";
        # rows read back from the database hold the structured form in "issues"
        for i in p.get("issues_struct") or p.get("issues") or []:
            if isinstance(i, dict):
                add(i["code"], i["severity"], i["message"], i.get("url") or p.get("url", ""))
    rows = []
    for code, g in groups.items():
        if code in SKIP_CODES:
            continue
        n = len(g["urls"])
        title = CODE_TITLES.get(code) or (g["msg"][:90])
        detail = (f"{n} URL(s) affected. Example: {g['msg'][:200]}" if n > 1 else g["msg"][:300])
        rows.append({"rule_id": f"website.{code}"[:60], "dedupe_key": "", "severity": g["sev"], "title": title, "detail": detail,
                     "evidence": {"urls": g["urls"][:10], "count": n, "code": code}})
    rows.sort(key=lambda r: (SEV_ORDER.get(r["severity"], 3), -r["evidence"]["count"], r["rule_id"]))
    return rows[:60]


def _h(s: str) -> str:
    return hashlib.sha1(s.encode(), usedforsecurity=False).hexdigest()[:12]


def ai_recommendations(*, target_name: str, scores: Mapping[str, Mapping], prompt_rows: Sequence, has_competitors: bool,
                       keyword_metrics: Sequence = (), provider_label: str = "") -> list[dict]:
    """``scores`` maps metric_key -> stored score row of the latest run (target scope)."""
    out: list[dict] = []
    src = f" ({provider_label})" if provider_label else ""

    def rec(rule, sev, title, detail, evidence, key=""):
        out.append({"rule_id": rule, "dedupe_key": key, "severity": sev, "title": title, "detail": detail, "evidence": evidence})

    m = scores.get("mention_rate")
    if m and m.get("value") is not None:
        if m["n"] < 10:
            rec("ai.low_sample", "info", "Collect more responses before acting on these numbers",
                f"Only {m['n']} response(s) were analysed{src}. Rates from small samples have very wide intervals.", {"n": m["n"]})
        if m.get("ci_high") is not None and m["ci_high"] < 0.5 and m["n"] >= 5:
            rec("ai.low_mention", "warning", f"{target_name} rarely appears in answers to unbranded questions",
                f"Mentioned in {m['successes']} of {m['n']} responses{src} (95% interval {m['ci_low']:.0%}-{m['ci_high']:.0%}).",
                {"successes": m["successes"], "n": m["n"]})
    elif m is not None:
        rec("ai.no_data", "info", "No analysable responses yet", "Run an AI visibility measurement to populate these metrics.", {})
    c = scores.get("citation_rate")
    if c is not None:
        if c.get("value") is None:
            rec("ai.citation_unmeasurable", "info", "Citation rate cannot be measured with the current provider",
                "The tested provider returned no source links. Use Gemini with grounding enabled (or import answers from a platform that shows sources).", {})
        elif c.get("ci_high") is not None and c["ci_high"] < 0.3 and c["n"] >= 5:
            rec("ai.low_citation", "warning", "Few answers cite your domain",
                f"Your domain was cited in {c['successes']} of {c['n']} responses that provide sources.", {"successes": c["successes"], "n": c["n"]})
    if not has_competitors:
        rec("ai.no_competitors", "info", "Add competitors to unlock prominence and share of voice",
            "Without tracked competitors, prominence is undefined and share of voice would be trivially 100%.", {})
    for pv in prompt_rows:
        d = pv.to_dict() if hasattr(pv, "to_dict") else dict(pv)
        if d["status"] == "gap":
            top = max(d["competitor_mentions"].items(), key=lambda kv: kv[1])[1] if d["competitor_mentions"] else 0
            rec("ai.prompt_gap", "warning", f"You are absent from: \"{d['prompt'][:110]}\"",
                f"Not mentioned in any of {d['n']} response(s), while a competitor appeared in up to {top}. Consider content that answers this question directly.",
                {"prompt": d["prompt"], "n": d["n"], "competitor_mentions": d["competitor_mentions"]}, key=_h(d["prompt"]))
        elif d["status"] == "behind":
            rec("ai.competitor_ahead", "info", f"A competitor is recommended more often for: \"{d['prompt'][:110]}\"",
                f"You are recommended in {d['target_recs']} of {d['n']} response(s); a competitor in up to {max(d['competitor_recs'].values() or [0])}.",
                {"prompt": d["prompt"], "target_recs": d["target_recs"], "competitor_recs": d["competitor_recs"]}, key=_h(d["prompt"]))
    for km in keyword_metrics:
        if km.value == 0.0 and km.n >= 5:
            term = km.label
            rec("ai.attribute_missing", "info", f"Answers about {target_name} never mention \"{term}\"",
                f"None of {km.n} responses that mention your brand also mention \"{term}\". If this matters, make it prominent on your site and sources.",
                {"term": term, "n": km.n}, key=_h(term))
    out.sort(key=lambda r: (SEV_ORDER.get(r["severity"], 3), r["rule_id"]))
    return out[:60]
