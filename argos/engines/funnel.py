"""Crawl-to-Citation Funnel ``funnel-v1``: robots.txt access -> crawled pages -> cited pages -> tracked events.

Every stage states how it was obtained. Nothing is inferred: a stage with no stored data is ``unavailable`` (shown as N/A),
and a page is "cited" only when a provider-returned source URL points at it (URLs written inside answer text never count).
robots.txt access is what the file *asks* for, not proof of what any crawler did.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence
from urllib.parse import urlsplit

from ..security import host_matches_domain, normalize_domain, source_host

FUNNEL_VERSION = "funnel-v1"
EVENT_TYPES = ("bot_access", "crawl", "citation", "referral")
EVENT_LABELS = {"bot_access": "AI bot visits", "crawl": "Crawl events", "citation": "Citations", "referral": "Referral visits"}


@dataclass
class Stage:
    key: str
    label: str
    count: Optional[int]
    of: Optional[int]
    quality: str                   # measured | user_provided | unavailable
    note: str = ""

    @property
    def rate(self) -> Optional[float]:
        return None if self.count is None or not self.of else self.count / self.of


@dataclass
class FunnelReport:
    version: str = FUNNEL_VERSION
    stages: list[Stage] = field(default_factory=list)
    bots: list[dict] = field(default_factory=list)            # per AI crawler: token, vendor, purpose, state
    cited_pages: list[dict] = field(default_factory=list)     # {"url","crawled"}
    events: dict[str, int] = field(default_factory=dict)
    note: str = "robots.txt access is what the file asks for, not proof of crawler behaviour. Cited = a source URL returned by the provider."


def norm_url(url: str) -> str:
    """Comparable form: host without www, path without trailing slash, no query or fragment."""
    p = urlsplit((url or "").strip())
    host = normalize_domain(p.netloc or "")
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "/").rstrip("/") or "/"
    return f"{host}{path}".lower()


def build_funnel(*, ai_access: Sequence[dict], pages: Sequence[dict], answers: Iterable[dict], events: Sequence[dict],
                 target_domain: str, have_audit: bool) -> FunnelReport:
    rep = FunnelReport()
    # 1. robots.txt access
    if not have_audit or not ai_access:
        rep.stages.append(Stage("robots", "robots.txt allows AI search and fetch bots", None, None, "unavailable", "Run a website audit first."))
    else:
        rel = [a for a in ai_access if a.get("purpose") in ("search", "user_fetch")]
        known = [a for a in rel if a.get("allowed") is not None]
        unknown = len(rel) - len(known)
        rep.stages.append(Stage("robots", "robots.txt allows AI search and fetch bots", sum(1 for a in known if a["allowed"]), len(known), "measured",
                                f"{unknown} bot(s) unknown (robots.txt unreachable)" if unknown else "Search and user-fetch bots only; training bots are listed below."))
        for a in ai_access:
            rep.bots.append({"token": a["token"], "vendor": a.get("vendor", ""), "purpose": a.get("purpose", ""),
                             "state": "unknown" if a["allowed"] is None else ("allowed" if a["allowed"] else "disallowed")})
    # 2. crawled pages
    if not have_audit or not pages:
        rep.stages.append(Stage("crawled", "Pages crawled successfully (HTTP 200)", None, None, "unavailable", "No crawl data."))
        ok_urls: set[str] = set()
    else:
        ok = [p for p in pages if p.get("status_code") == 200]
        ok_urls = {norm_url(p["url"]) for p in ok}
        rep.stages.append(Stage("crawled", "Pages crawled successfully (HTTP 200)", len(ok), len(pages), "measured", "Crawled sample only, not the whole site."))
    # 3. cited pages
    dom = normalize_domain(target_domain) if target_domain else ""
    capable = 0
    cited: dict[str, str] = {}
    for r in answers:
        if r.get("status") != "ok" or not r.get("citation_capable"):
            continue
        capable += 1
        for src in r.get("sources") or []:
            h = source_host(src)
            if h and dom and host_matches_domain(h, dom):
                raw = src.get("url") or src.get("uri") or ""
                if raw:
                    cited.setdefault(norm_url(raw), raw)
    if not dom:
        rep.stages.append(Stage("cited", "Crawled pages cited in AI answers", None, None, "unavailable", "Add your brand's domain in Brand Inventory."))
    elif not capable:
        rep.stages.append(Stage("cited", "Crawled pages cited in AI answers", None, None, "unavailable",
                                "No answers with sources yet (run with grounding on)."))
    else:
        inside = [k for k in cited if k in ok_urls]
        for k, raw in sorted(cited.items()):
            rep.cited_pages.append({"url": raw, "crawled": k in ok_urls})
        rep.stages.append(Stage("cited", "Crawled pages cited in AI answers", len(inside) if ok_urls else None, len(ok_urls) or None, "measured",
                                f"{len(cited)} distinct page(s) of your domain were cited in {capable} source-capable answer(s); "
                                f"{len(cited) - len(inside)} are outside the crawled sample." if ok_urls else
                                f"{len(cited)} distinct page(s) of your domain were cited in {capable} source-capable answer(s). No crawl to compare with."))
    # 4. tracked events
    counts = {t: 0 for t in EVENT_TYPES}
    manual = 0
    for ev in events:
        if ev["event_type"] in counts:
            counts[ev["event_type"]] += 1
            manual += ev.get("quality") == "user_provided"
    rep.events = counts
    total = sum(counts.values())
    if not total:
        rep.stages.append(Stage("events", "Tracked events (bot visits, citations, referrals)", None, None, "unavailable", "Nothing logged yet."))
    else:
        rep.stages.append(Stage("events", "Tracked events (bot visits, citations, referrals)", total, None, "user_provided" if manual == total else "measured",
                                ", ".join(f"{EVENT_LABELS[t].lower()} {n}" for t, n in counts.items() if n) + (f" · {manual} typed by you" if manual else "")))
    return rep
