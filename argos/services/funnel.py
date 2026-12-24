"""Crawl-to-Citation Funnel service: reads stored audits, answers and events; can log events. No network access."""
from __future__ import annotations

from typing import Optional

from ..database.repository import Repository
from ..engines.funnel import FunnelReport, build_funnel


class FunnelService:
    def __init__(self, repo: Repository):
        self.repo = repo

    def build(self, pid: int) -> FunnelReport:
        run = self.repo.latest_run(pid, "site", status=("completed", "partial"))
        audit = self.repo.get_site_audit(run["id"]) if run else None
        pages = self.repo.list_pages(run["id"]) if run else []
        target = next(iter(self.repo.list_brands(pid, role="target")), None)
        answers: list[dict] = []
        for r in self.repo.list_runs(pid, "ai", limit=20):
            if r["status"] in ("completed", "partial") and not (r.get("params") or {}).get("quick_test"):
                answers.extend(self.repo.list_responses(r["id"], only_ok=True))
        return build_funnel(ai_access=(audit or {}).get("ai_access", []), pages=pages, answers=answers,
                            events=self.repo.list_citation_events(pid, limit=5000), target_domain=(target or {}).get("domain", ""),
                            have_audit=audit is not None)

    def record_latest_audit(self, pid: int) -> int:
        """Store the latest audit's robots.txt decisions as ``bot_access`` events (measured). Idempotent per audit run."""
        run = self.repo.latest_run(pid, "site", status=("completed", "partial"))
        audit = self.repo.get_site_audit(run["id"]) if run else None
        if not audit:
            return 0
        if any((e.get("data") or {}).get("audit_run_id") == run["id"] for e in self.repo.list_citation_events(pid, event_type="bot_access", limit=5000)):
            return 0
        n = 0
        for a in audit.get("ai_access", []):
            if a.get("allowed") is None:
                continue
            self.repo.add_citation_event(pid, "bot_access", actor=a["token"], url=audit.get("start_url", ""),
                                         status="allowed" if a["allowed"] else "disallowed", quality="measured",
                                         data={"audit_run_id": run["id"], "source": "robots.txt policy", "purpose": a.get("purpose", "")})
            n += 1
        return n

    def log_event(self, pid: int, event_type: str, *, actor: str = "", url: str = "", status: str = "", region: str = "", language: str = "") -> int:
        """A person-entered event: always ``user_provided``."""
        return self.repo.add_citation_event(pid, event_type, actor=actor.strip()[:80], url=url.strip()[:500], status=status.strip()[:24],
                                            quality="user_provided", region=region.strip()[:16], language=language.strip()[:16])
