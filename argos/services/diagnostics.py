"""Glue between the repository and the pure diagnostic engines (fact drift, score drop diff, extractability).

Nothing here calls an AI provider. All three services only read stored data.
"""
from __future__ import annotations

from typing import Optional

from ..database.repository import Repository
from ..engines import extractability as ex
from ..engines import fact_drift as fd
from ..engines import score_diff as sd


def _is_scored_ai_run(run: dict) -> bool:
    return run.get("kind") == "ai" and run.get("status") in ("completed", "partial") and not (run.get("params") or {}).get("quick_test")


class FactDriftService:
    def __init__(self, repo: Repository):
        self.repo = repo

    def latest_run(self, project_id: int) -> Optional[dict]:
        for r in self.repo.list_runs(project_id, "ai", limit=20):
            if _is_scored_ai_run(r):
                return r
        return None

    def check_run(self, project_id: int, run_id: int, *, region: str = "", language: str = "") -> fd.DriftReport:
        facts = self.repo.list_facts(project_id, active_only=True)
        responses = self.repo.list_responses(run_id, only_ok=True)
        return fd.check_facts(facts, responses, region=region, language=language)

    def check_latest(self, project_id: int, **kw) -> tuple[Optional[dict], fd.DriftReport]:
        run = self.latest_run(project_id)
        if not run:
            return None, fd.DriftReport()
        return run, self.check_run(project_id, run["id"], **kw)


class ScoreDropService:
    def __init__(self, repo: Repository):
        self.repo = repo

    def scored_runs(self, project_id: int) -> list[dict]:
        """Newest first. Quick tests and unfinished runs are excluded (they are never scored)."""
        return [r for r in self.repo.list_runs(project_id, "ai", limit=100) if _is_scored_ai_run(r)]

    def snapshot(self, project_id: int, run_id: int) -> sd.RunSnapshot:
        run = self.repo.get_run(run_id)
        if not run or run["project_id"] != project_id:
            raise ValueError("Run not found in this workspace.")
        responses = self.repo.list_responses(run_id)
        mentions = self.repo.list_mentions([r["id"] for r in responses])
        scores = [s for s in self.repo.list_scores(project_id, run_id=run_id, scope="target")
                  if (run.get("provider") is None or s.get("provider") == run.get("provider"))
                  and (run.get("model") is None or s.get("model") == run.get("model"))]
        brands = {b["id"]: {"name": b["name"], "role": b["role"], "domain": b.get("domain", "")} for b in self.repo.list_brands(project_id)}
        return sd.RunSnapshot(run=run, responses=responses, mentions=mentions, scores=scores, brands=brands)

    def diff(self, project_id: int, old_run_id: int, new_run_id: int) -> sd.DiffReport:
        old, new = self.snapshot(project_id, old_run_id), self.snapshot(project_id, new_run_id)
        target = next((b for b in new.brands.values() if b["role"] == "target"), {})
        return sd.diff_runs(old, new, target_domain=target.get("domain", ""))

    def diff_latest(self, project_id: int) -> tuple[Optional[sd.DiffReport], str]:
        """Newest scored run against the previous scored run with the same provider/model. ``(None, reason)`` if impossible."""
        runs = self.scored_runs(project_id)
        if len(runs) < 2:
            return None, "Need at least two completed runs to compare."
        new = runs[0]
        prev = next((r for r in runs[1:] if r.get("provider") == new.get("provider") and r.get("model") == new.get("model")), None)
        if prev is None:
            return None, "No earlier run used the same provider and model, so there is nothing comparable."
        return self.diff(project_id, prev["id"], new["id"]), ""


class DraftService:
    """Scores a page or draft. Facts and entity names come from the workspace so the scorer knows what to look for."""

    def __init__(self, repo: Repository):
        self.repo = repo

    def _entities(self, project_id: int) -> list[str]:
        out: list[str] = []
        for b in self.repo.list_brands(project_id, "target"):
            out.append(b["name"])
            out.extend(a for a in (b.get("aliases") or []) if isinstance(a, str))
        return out

    def score(self, project_id: int, content: str, *, kind: str = "auto") -> ex.ExtractReport:
        return ex.score_document(content, kind=kind, entities=self._entities(project_id), facts=self.repo.list_facts(project_id, active_only=True))

    def simulate(self, project_id: int, draft: str, *, kind: str = "auto", prompts: Optional[list[str]] = None) -> ex.PrepublishReport:
        if prompts is None:
            prompts = [p["text"] for p in self.repo.list_prompts(project_id)] if hasattr(self.repo, "list_prompts") else []
        return ex.simulate_prepublish(draft, prompts, kind=kind, entities=self._entities(project_id),
                                      facts=self.repo.list_facts(project_id, active_only=True))
