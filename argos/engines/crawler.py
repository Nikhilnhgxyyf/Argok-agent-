"""Polite, bounded, SSRF-safe site crawler.

* Scope: the exact host of the start URL (www / non-www treated as the same site).
* Limits: ``max_pages``, ``max_depth``, a wall-clock ``max_duration_s``, per-page byte cap.
* robots.txt: fetched first and applied to every URL **including redirect targets**; its
  Crawl-delay raises the per-request delay; if it cannot be fetched (5xx/network) nothing is crawled.
* Pacing: minimum delay + robots delay + latency-based slow-host throttle; stops politely after
  repeated 429/503 responses.
* Discovery: breadth-first from the start URL, then sitemap URLs while budget remains.
* Per-page checks: the vendored Open SEO Crawler ``page_checks`` (via ``page_parser``), then the
  vendored site-wide ``crawl_issues`` (duplicate/orphan/inlink faults) once the crawl is complete.
"""
from __future__ import annotations

import logging
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from ..security import UnsafeURLError, same_site_host, validate_url
from ..vendor.open_seo_crawler import page_checks as pc
from .bot_block import classify_block
from .http_client import FetchResult, SafeFetcher
from .page_parser import normalize_url, parse_html_page, run_vendor_checks
from .robots import RobotsPolicy, ai_crawler_report, fetch_robots, ua_token
from .sitemap import discover_sitemaps

log = logging.getLogger("argos.crawler")

HTML_TYPES = ("text/html", "application/xhtml+xml")
_SKIP_EXT = re.compile(
    r"\.(jpe?g|png|gif|webp|svg|ico|bmp|avif|pdf|zip|gz|tar|rar|7z|mp3|mp4|webm|mov|avi|wav|woff2?|ttf|eot|css|js|json|xml|"
    r"docx?|xlsx?|pptx?|csv|exe|dmg|apk)(\?.*)?$", re.I)
MAX_ROBOTS_DELAY = 30.0
STOP_AFTER_CONSECUTIVE_THROTTLED = 3
STOP_AFTER_CONSECUTIVE_BLOCKED = 3
MAX_BLOCKED_LISTED = 25


@dataclass
class CrawlConfig:
    start_url: str
    max_pages: int = 50
    max_depth: int = 3
    use_sitemap_seeds: bool = True
    check_external_links: bool = False
    max_external_checks: int = 20
    max_duration_s: float = 600.0

    def clamped(self) -> "CrawlConfig":
        return CrawlConfig(
            start_url=self.start_url, max_pages=max(1, min(self.max_pages, 500)), max_depth=max(0, min(self.max_depth, 10)),
            use_sitemap_seeds=self.use_sitemap_seeds, check_external_links=self.check_external_links,
            max_external_checks=max(0, min(self.max_external_checks, 100)), max_duration_s=max(10.0, min(self.max_duration_s, 3600.0)))


@dataclass
class CrawlOutput:
    domain: str
    start_url: str
    pages: list[dict[str, Any]] = field(default_factory=list)
    skipped_robots: list[str] = field(default_factory=list)
    robots: dict[str, Any] = field(default_factory=dict)
    sitemap: dict[str, Any] = field(default_factory=dict)
    ai_access: list[dict] = field(default_factory=list)
    broken_links: list[dict] = field(default_factory=list)
    external_checks: list[dict] = field(default_factory=list)
    site_vendor_issues: dict[str, list[str]] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    truncated: bool = False
    stopped_reason: str = ""
    notes: list[str] = field(default_factory=list)
    blocked_pages: list[dict[str, Any]] = field(default_factory=list)    # 401/403/challenge responses (kept out of ``pages``)
    blocked_count: int = 0
    throttled_count: int = 0                                           # 429/503 responses seen


class SiteCrawler:
    def __init__(self, fetcher: SafeFetcher, config: CrawlConfig, *, user_agent: str,
                 on_progress: Optional[Callable[[int, int, str], None]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.f = fetcher
        self.cfg = config.clamped()
        self.token = ua_token(user_agent)
        self.on_progress = on_progress
        self._clock = clock

    # ------------------------------------------------------------------
    def run(self) -> CrawlOutput:
        cfg = self.cfg
        target = validate_url(cfg.start_url, resolver=self.f.resolver, allow_private=self.f.allow_private)  # raises UnsafeURLError
        domain = target.host
        origin = f"{target.scheme}://{urlsplit(target.url).netloc}"
        out = CrawlOutput(domain=domain, start_url=target.url)
        t_start = self._clock()

        policy = fetch_robots(self.f, origin, self.token)
        out.robots = policy.to_dict()
        out.ai_access = ai_crawler_report(policy, target.url)
        if policy.deny_all:
            out.notes.append(policy.note)
            out.stopped_reason = "robots_unavailable"
            out.stats = self._stats(out, t_start)
            return out
        delay = min(policy.crawl_delay, MAX_ROBOTS_DELAY) if policy.crawl_delay else 0.0
        if policy.crawl_delay and policy.crawl_delay > MAX_ROBOTS_DELAY:
            out.notes.append(f"robots.txt Crawl-delay {policy.crawl_delay:g}s was capped at {MAX_ROBOTS_DELAY:g}s.")

        disallowed: list[str] = []

        def guard(u: str) -> Optional[str]:
            if not same_site_host(urlsplit(u).hostname or "", domain):
                return "Redirected to another host (not crawled)"
            if not policy.can_fetch(u, self.token):
                disallowed.append(u)
                return "Disallowed by robots.txt"
            return None

        if cfg.use_sitemap_seeds:
            out.sitemap = discover_sitemaps(self.f, origin, policy.sitemaps, domain,
                                            allow=lambda u: policy.can_fetch(u, self.token))
        else:
            out.sitemap = {"found": False, "skipped": True, "files": [], "urls": [], "url_count": 0}

        queue: deque[tuple[str, int]] = deque([(target.url, 0)])
        seen: set[str] = {normalize_url(target.url)}
        crawled: dict[str, dict] = {}
        inlinks: dict[str, list[str]] = {}
        raw_cache: dict[str, tuple[Any, str, dict]] = {}
        throttled_streak = 0
        blocked_streak = 0
        sitemap_seeded = False

        while True:
            if not queue:
                if cfg.use_sitemap_seeds and not sitemap_seeded:
                    sitemap_seeded = True
                    for u in out.sitemap.get("urls", []):
                        n = normalize_url(u)
                        if n not in seen and not _SKIP_EXT.search(urlsplit(u).path):
                            seen.add(n)
                            queue.append((u, 1))
                    continue
                break
            if len(out.pages) >= cfg.max_pages:
                out.truncated = True
                out.stopped_reason = out.stopped_reason or "max_pages"
                break
            if self._clock() - t_start > cfg.max_duration_s:
                out.truncated = True
                out.stopped_reason = "max_duration"
                out.notes.append("Crawl stopped: time limit reached.")
                break
            url, depth = queue.popleft()
            if not policy.can_fetch(url, self.token):
                out.skipped_robots.append(url)
                continue
            res = self.f.get(url, allowed_types=HTML_TYPES, extra_delay=delay, guard=guard)
            if self.on_progress:
                self.on_progress(len(out.pages), len(queue), url)

            if res.error_kind == "disallowed":
                if disallowed:
                    out.skipped_robots.append(disallowed[-1])
                continue
            reason = classify_block(res.status, res.headers, res.text) if not res.error else None
            if reason:
                blocked_streak += 1
                out.blocked_count += 1
                if len(out.blocked_pages) < MAX_BLOCKED_LISTED:
                    out.blocked_pages.append({"url": res.final_url or url, "status": res.status, "reason": reason})
                if not out.pages and normalize_url(url) == normalize_url(target.url):
                    out.truncated = True
                    out.stopped_reason = "blocked"
                    out.notes.append("The start page refused the crawler; stopped without sending more requests.")
                    break
                if blocked_streak >= STOP_AFTER_CONSECUTIVE_BLOCKED:
                    out.truncated = True
                    out.stopped_reason = "blocked"
                    out.notes.append(f"{blocked_streak} requests in a row were blocked; the crawl stopped politely.")
                    break
                continue
            blocked_streak = 0
            if res.status in (429, 503):
                out.throttled_count += 1
                throttled_streak += 1
                if throttled_streak >= STOP_AFTER_CONSECUTIVE_THROTTLED:
                    out.truncated = True
                    out.stopped_reason = "server_throttling"
                    out.notes.append("The server kept answering 429/503; the crawl stopped politely.")
                    out.pages.append(self._error_record(url, depth, res))
                    break
            else:
                throttled_streak = 0

            final_norm = normalize_url(res.final_url)
            if final_norm != normalize_url(url) and final_norm in crawled:
                continue  # redirect landed on a page we already have

            rec = self._build_record(res, url, depth, domain, raw_cache)
            out.pages.append(rec)
            crawled[final_norm] = rec
            for link in rec.get("internal_link_urls", []):
                inlinks.setdefault(link, []).append(rec["url"])
                if depth + 1 <= cfg.max_depth and link not in seen and not _SKIP_EXT.search(urlsplit(link).path):
                    seen.add(link)
                    queue.append((link, depth + 1))

        # --- site-wide checks from the vendored module ------------------------
        try:
            rows = [p for p in out.pages if p.get("status_code")]
            if not out.truncated:   # orphan/inlink logic is only sound on a complete crawl
                out.site_vendor_issues = pc.crawl_issues(rows, inlinks, domain) or {}
            else:
                out.site_vendor_issues = pc.crawl_issues(rows, None, domain) or {}
        except Exception as e:  # pragma: no cover - defensive; vendored code is documented as non-raising
            log.warning("vendored crawl_issues failed: %s", e)

        out.broken_links = self._broken_links(out.pages, crawled)
        if cfg.check_external_links:
            out.external_checks = self._check_external(out.pages, domain)
        out.stats = self._stats(out, t_start)
        return out

    # ------------------------------------------------------------------
    def _error_record(self, url: str, depth: int, res: FetchResult) -> dict[str, Any]:
        return {
            "url": res.final_url or url, "original_url": "", "status_code": res.status, "depth": depth, "title": "", "meta_description": "",
            "h1": "", "word_count": 0, "body_hash": "", "indexable": False, "canonical": "", "canonical_kind": "missing",
            "schema_types": [], "internal_links": 0, "external_links": 0, "response_ms": res.elapsed_ms,
            "internal_link_urls": [], "issues": [], "error": res.error, "error_kind": res.error_kind, "html": False,
            "redirects": [{"url": u, "status": s} for u, s in res.redirects], "extra": {},
        }

    def _build_record(self, res: FetchResult, url: str, depth: int, domain: str, cache: dict) -> dict[str, Any]:
        base = self._error_record(url, depth, res)
        if res.error:
            return base
        ctype = res.content_type.split(";")[0].strip().lower()
        is_html = ctype in HTML_TYPES or (not ctype and bool(res.text))
        if not is_html or res.body_skipped == "content_type":
            base["content_type"] = ctype
            base["indexable"] = 200 <= res.status < 300
            return base
        if res.body_skipped == "content_length":
            base["error"], base["error_kind"] = "Page is larger than the size limit; not analysed", "too_large"
            base["extra"] = {"truncated_body": True}
            return base
        if not res.text:
            return base
        rec, soup = parse_html_page(
            url=url, final_url=res.final_url, status=res.status, headers=res.headers, raw_html=res.text, depth=depth,
            domain=domain, response_ms=res.elapsed_ms, requested_url=url, redirect_chain=res.redirects)
        rec["html"] = True
        rec["error_kind"] = ""
        rec["truncated_body"] = res.truncated
        rec["redirects"] = [{"url": u, "status": s} for u, s in res.redirects]
        rec["issues"] = run_vendor_checks(rec, soup, res.text, res.headers, domain) if res.status < 400 else []
        rec["extra"] = {"headings": rec["headings"], "og": rec["og_tags"], "structured_data": rec["structured_data"],
                        "body_text": rec["body_text"], "images": {"total": rec["images_total"], "missing_alt": rec["images_missing_alt"],
                                                                  "empty_alt": rec["images_empty_alt"]},
                        "h1_count": rec["h1_count"], "viewport": rec["viewport"], "html_lang": rec["html_lang"],
                        "canonical_kind": rec["canonical_kind"], "noindex": rec["noindex"], "mixed_content": rec["security"]["mixed_content"],
                        "is_https": rec["security"]["is_https"], "hreflang": len(rec["hreflang"]),
                        "redirects": rec["redirects"], "x_robots_tag": rec["x_robots_tag"], "truncated_body": res.truncated}
        return rec

    @staticmethod
    def _broken_links(pages: list[dict], crawled: dict[str, dict]) -> list[dict]:
        """Internal links whose target WAS crawled and answered with an error. Uncrawled targets are unknown, not broken."""
        broken = []
        for p in pages:
            for link in p.get("internal_link_urls", []):
                t = crawled.get(link)
                if t is not None and (t.get("status_code", 0) >= 400 or (t.get("status_code") == 0 and t.get("error_kind") in ("network", "timeout"))):
                    broken.append({"source": p["url"], "target": link, "status": t.get("status_code") or 0})
        return broken

    def _check_external(self, pages: list[dict], domain: str) -> list[dict]:
        targets: list[str] = []
        for p in pages:
            for u in p.get("external_link_urls", []):
                if u not in targets:
                    targets.append(u)
        results = []
        policies: dict[str, RobotsPolicy] = {}
        for u in targets[: self.cfg.max_external_checks]:
            sp = urlsplit(u)
            origin = f"{sp.scheme}://{sp.netloc}"
            if origin not in policies:
                policies[origin] = fetch_robots(self.f, origin, self.token)
            pol = policies[origin]
            if pol.deny_all or not pol.can_fetch(u, self.token):
                results.append({"url": u, "status": None, "note": "not checked (robots.txt)"})
                continue
            r = self.f.get(u, allowed_types=("__no_body__",), extra_delay=min(pol.crawl_delay or 0.0, MAX_ROBOTS_DELAY),
                           max_bytes=1000)
            results.append({"url": u, "status": r.status or None, "note": r.error})
        return results

    def _stats(self, out: CrawlOutput, t_start: float) -> dict[str, Any]:
        pages = out.pages
        by_class: dict[str, int] = {}
        for p in pages:
            s = p.get("status_code") or 0
            key = f"{s // 100}xx" if s else "error"
            by_class[key] = by_class.get(key, 0) + 1
        times = [p["response_ms"] for p in pages if p.get("response_ms")]
        return {
            "pages_crawled": len(pages), "html_pages": sum(1 for p in pages if p.get("html")),
            "status_classes": by_class, "avg_response_ms": int(sum(times) / len(times)) if times else None,
            "skipped_by_robots": len(set(out.skipped_robots)), "broken_internal_links": len(out.broken_links),
            "duration_s": round(self._clock() - t_start, 2), "stopped_reason": out.stopped_reason,
            "max_pages": self.cfg.max_pages, "max_depth": self.cfg.max_depth,
            "blocked": out.blocked_count, "throttled": out.throttled_count, "blocked_pages": out.blocked_pages,
        }
