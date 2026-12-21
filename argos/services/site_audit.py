"""Website audit orchestration: safe crawl -> deterministic technical audit -> SQLite persistence -> health scores -> recommendations."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..config import Settings
from ..database.repository import Repository, iso
from ..engines.bot_block import explain
from ..engines.crawler import CrawlConfig, CrawlOutput, SiteCrawler
from ..engines.http_client import SafeFetcher
from ..engines.statistics import rate_metric
from ..engines.technical_audit import HEALTH_VERSION, audit_crawl
from ..security import UnsafeURLError, validate_url
from .recommendations import website_recommendations
from .workspace import ValidationError

log = logging.getLogger("argos.site_audit")


@dataclass
class AuditSummary:
    run_id: int
    status: str
    pages: int
    health: Optional[float]
    issues: int
    stopped_reason: str = ""
    notes: list[str] = field(default_factory=list)
    blocked: int = 0
    message: str = ""                 # actionable explanation when the site blocked or throttled the crawler (empty otherwise)


class SiteAuditService:
    def __init__(self, repo: Repository, settings: Settings, *, fetcher_factory: Optional[Callable[[], SafeFetcher]] = None):
        self.repo, self.settings = repo, settings
        self._factory = fetcher_factory

    def _fetcher(self) -> SafeFetcher:
        if self._factory:
            return self._factory()
        s = self.settings
        return SafeFetcher(user_agent=s.crawl_user_agent, timeout=s.crawl_timeout_s, max_bytes=s.crawl_max_page_bytes,
                           min_delay=s.crawl_delay_s, allow_private=s.allow_private_networks)

    def run(self, pid: int, url: str, *, max_pages: Optional[int] = None, max_depth: Optional[int] = None, check_external: bool = False,
            use_sitemap: bool = True, on_progress: Optional[Callable[[int, int, str], None]] = None) -> AuditSummary:
        s = self.settings
        fetcher = self._fetcher()
        try:
            validate_url(url, resolver=fetcher.resolver, allow_private=fetcher.allow_private)
        except UnsafeURLError as e:
            raise ValidationError(f"This URL cannot be audited: {e}") from e
        cfg = CrawlConfig(start_url=url, max_pages=max_pages or s.crawl_max_pages, max_depth=s.crawl_max_depth if max_depth is None else max_depth,
                          use_sitemap_seeds=use_sitemap, check_external_links=check_external)
        run_id = self.repo.start_run(pid, "site", params={"start_url": url, "max_pages": cfg.clamped().max_pages, "max_depth": cfg.clamped().max_depth,
                                                          "sitemap": use_sitemap, "external_checks": check_external,
                                                          "user_agent": s.crawl_user_agent, "health_version": HEALTH_VERSION})
        try:
            out: CrawlOutput = SiteCrawler(fetcher, cfg, user_agent=s.crawl_user_agent, on_progress=on_progress).run()
            result = audit_crawl(out)
        except UnsafeURLError as e:
            self.repo.finish_run(run_id, "failed", f"URL rejected: {e}")
            raise ValidationError(f"This URL cannot be audited: {e}") from e
        except Exception:
            log.exception("site audit failed")
            self.repo.finish_run(run_id, "failed", "Unexpected error during the audit (see application log).")
            return AuditSummary(run_id, "failed", 0, None, 0, "error", ["Unexpected error during the audit (see application log)."],
                                message="The audit hit an unexpected error. Nothing was scored. Try again, or lower Max pages.")

        health = result["health"]
        stats = dict(out.stats)
        stats["duplicates"] = {k: len(v) for k, v in result["duplicates"].items()}
        stats["external_checks"] = out.external_checks
        stats["skipped_by_robots_urls"] = sorted(set(out.skipped_robots))[:50]
        stats["notes"] = out.notes
        throttled = out.throttled_count > 0 or (out.robots.get("http_status") in (429, 503) and out.robots.get("status") == "unreachable")
        message = explain(out.blocked_pages if out.blocked_count else [], domain=out.domain, pages_ok=len(out.pages), throttled=throttled)
        if message:
            stats["block_message"] = message
            out.notes.append(message[:300])
        audit = {"domain": out.domain, "start_url": out.start_url, "robots": out.robots, "sitemap": {k: v for k, v in out.sitemap.items() if k != "urls"},
                 "ai_access": out.ai_access, "health": health, "stats": stats, "site_issues": result["site_issues"],
                 "pages_crawled": len(out.pages), "truncated": out.truncated}
        now = iso()
        for p in out.pages:
            p["fetched_at"] = now
        self.repo.save_site_audit(run_id, pid, audit, out.pages)

        status = "failed" if not out.pages else ("partial" if (out.truncated or out.stopped_reason not in ("", "complete", "queue_exhausted")) else "completed")
        self.repo.finish_run(run_id, status, "; ".join(out.notes)[:500])
        self.repo.replace_scores(pid, run_id, self._score_rows(health, now))
        recs = website_recommendations(result["site_issues"], out.pages)
        self.repo.replace_recommendations(pid, run_id, "website", recs)
        total_issues = len(result["site_issues"]) + result["page_issue_count"]
        return AuditSummary(run_id, status, len(out.pages), health["score"], total_issues, out.stopped_reason, list(out.notes),
                            blocked=out.blocked_count, message=message)

    @staticmethod
    def _score_rows(health: dict, now: str) -> list[dict]:
        rows = []
        if health["score"] is None:
            rows.append({"metric_key": "website_health", "scope": "site", "value": None, "quality": "unavailable", "unit": "index", "n": health.get("n_pages", 0),
                         "measured_at": now, "note": health.get("note", ""), "methodology_version": health["version"]})
        else:
            rows.append({"metric_key": "website_health", "scope": "site", "value": health["score"], "quality": "estimated", "unit": "index",
                         "n": health["n_pages"], "measured_at": now, "note": health["note"], "methodology_version": health["version"],
                         "components": {"checks": [{k: c[k] for k in ("id", "weight", "applicable", "passed", "rate")} for c in health["checks"]]}})
        for c in health["checks"]:
            if not c["applicable"]:
                continue
            m = rate_metric(f"check:{c['id']}", c["label"], c["passed"], c["applicable"], measured_at=now)
            rows.append({"metric_key": m.key, "scope": "site", "value": m.value, "quality": m.quality.value, "unit": "rate", "n": m.n,
                         "successes": m.successes, "failures": m.failures, "ci_low": m.ci_low, "ci_high": m.ci_high, "ci_method": m.ci_method,
                         "measured_at": now, "note": c.get("note", ""), "methodology_version": health["version"]})
        return rows
