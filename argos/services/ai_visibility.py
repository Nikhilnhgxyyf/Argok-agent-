"""AI visibility measurement: send the user's prompts (unmodified, brand not injected) to a real provider, store the raw
responses, analyse them with the deterministic detector, persist mentions and scores.

Design rules enforced here
* Results are labelled with the provider/model that produced them (``platform_label``); nothing is relabelled.
* A prompt that names the target brand is *excluded from headline metrics* (it measures awareness, not discovery) and
  the exclusion is recorded in the run note.
* Runs are round-robin over prompts so a budget-limited (partial) run still covers every prompt evenly.
* Errors are stored as error rows (never silently dropped), and hard errors (auth/config/quota/budget) stop the run.
* Manual import stores responses the user pasted from another platform as provider 'manual', quality USER_PROVIDED.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from ..ai import base as aibase
from ..ai.base import AIError, LLMRequest
from ..ai.gateway import AIGateway, RunBudget
from ..database.repository import Repository, iso
from ..engines import competitor_analysis as ca
from ..engines import geo_scoring as gs
from ..engines.brand_detection import DETECTOR_VERSION, analyze_response
from ..methodology import methodology_version
from ..models import Quality
from .recommendations import ai_recommendations
from .workspace import EntitySet, ValidationError, WorkspaceService, clean, prompt_names_brand

log = logging.getLogger("argos.ai_visibility")
HARD_STOP = {aibase.AUTH, aibase.CONFIG, aibase.QUOTA, aibase.BUDGET}
MAX_MANUAL_TEXT = 50_000


# Short, actionable explanations for stored per-response errors (shown in the UI; the raw message stays available).
ERROR_HINTS = {
    aibase.QUOTA: "Daily quota reached. Wait for the reset or lower the number of prompts/samples.",
    aibase.RATE_LIMIT: "Too many requests per minute. Retry shortly or lower the rate limit in Settings.",
    aibase.AUTH: "The API key was rejected. Check GEMINI_API_KEY.",
    aibase.CONFIG: "Provider is not configured (key, package or model name).",
    aibase.NETWORK: "Network problem reaching the provider. Check your connection and retry.",
    aibase.TIMEOUT: "The provider took too long. Retry, or use a shorter prompt.",
    aibase.SERVER: "The provider had a server error. Retry later.",
    aibase.BLOCKED: "The provider declined this prompt (safety filter). Reword it or deactivate it.",
    aibase.BAD_RESPONSE: "Empty or unusable answer. Retry; for Gemini thinking models a larger output limit can help.",
    aibase.BUDGET: "The per-run or daily request cap was reached.",
}


@dataclass
class RunSummary:
    run_id: int
    status: str                       # completed | partial | failed
    requested: int
    ok: int
    errors: int
    stopped_reason: str = ""
    excluded_branded: int = 0
    messages: list[str] = field(default_factory=list)


class AIVisibilityService:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.ws = WorkspaceService(repo)

    # ------------------------------------------------------------------ preconditions
    def _require(self, pid: int) -> tuple[EntitySet, list[dict]]:
        es = self.ws.entity_set(pid)
        if es.target is None:
            raise ValidationError("Add your brand first (Brand Inventory).")
        prompts = self.repo.list_prompts(pid, active_only=True)
        return es, prompts

    # ------------------------------------------------------------------ live run
    def run(self, pid: int, gateway: AIGateway, *, samples_per_prompt: int = 1, temperature: float = 0.7, grounding: bool = False,
            max_output_tokens: int = 900, max_requests: int = 60, weights: Optional[dict] = None,
            on_progress: Optional[Callable[[int, int, str], None]] = None, should_stop: Optional[Callable[[], bool]] = None,
            prompt_ids: Optional[Sequence[int]] = None, note_prefix: str = "") -> RunSummary:
        es, prompts = self._require(pid)
        if prompt_ids is not None:
            wanted = set(prompt_ids)
            prompts = [p for p in prompts if p["id"] in wanted]
        if not prompts:
            raise ValidationError("Add at least one active prompt first (Discovery or AI Visibility).")
        samples = max(1, min(int(samples_per_prompt), 10))
        provider = gateway.provider
        total = len(prompts) * samples
        run_id = self.repo.start_run(
            pid, "ai", provider=provider.name, model=provider.model, methodology_version=methodology_version(weights),
            params={"samples_per_prompt": samples, "temperature": temperature, "grounding": bool(grounding), "max_output_tokens": max_output_tokens,
                    "prompts": len(prompts), "detector": DETECTOR_VERSION, "max_requests": max_requests,
                    "quick_test": prompt_ids is not None})
        budget = RunBudget(max_requests)
        ok = errors = done = 0
        stop = ""
        msgs: list[str] = []
        try:
            for s in range(samples):
                for p in prompts:
                    if should_stop and should_stop():
                        stop = "stopped by user"
                        raise StopIteration
                    done += 1
                    if on_progress:
                        on_progress(done, total, p["text"])
                    try:
                        gr = gateway.generate(LLMRequest(p["text"], temperature=temperature, max_output_tokens=max_output_tokens,
                                                         grounding=grounding), budget=budget, cache="off")
                    except AIError as e:
                        errors += 1
                        self._save_error(run_id, p, s, provider.name, provider.model, provider.platform_label, temperature, e)
                        msgs.append(f"{e.kind}: {e}")
                        if e.kind in HARD_STOP:
                            stop = f"{e.kind}: {e}"
                            raise StopIteration
                        continue
                    res = gr.result
                    dets = analyze_response(res.text, es.entities, res.sources, res.citation_capable)
                    self.repo.save_response(run_id, {
                        "prompt_id": p["id"], "prompt_text": p["text"], "platform_label": provider.platform_label, "provider": res.provider,
                        "model": res.model, "source": gr.source, "sample_idx": s, "temperature": temperature, "status": "ok", "error": "",
                        "text": res.text, "sources": res.sources, "citation_capable": res.citation_capable, "tokens_in": res.tokens_in,
                        "tokens_out": res.tokens_out, "cost_usd": res.cost_usd, "latency_ms": res.latency_ms}, [d.to_row() for d in dets])
                    ok += 1
        except StopIteration:
            pass
        status = "failed" if ok == 0 else ("partial" if (stop or done < total or errors) else "completed")
        note = stop or ("; ".join(dict.fromkeys(msgs))[:500] if msgs else "")
        if note_prefix:
            note = (note_prefix + (" " + note if note else ""))[:500]
        self.repo.finish_run(run_id, status, note)
        excluded = 0
        quick = prompt_ids is not None
        if ok and not quick:       # a quick test is a connectivity/grounding check: it never feeds headline scores or trends
            excluded = self.score_run(pid, run_id, weights=weights)
            self.refresh_recommendations(pid, run_id)
        if excluded:
            self.repo.finish_run(run_id, status, (note + " " if note else "") + f"{excluded} response(s) to prompts that name your brand were excluded from headline metrics.")
        return RunSummary(run_id, status, total, ok, errors, stop, excluded, list(dict.fromkeys(msgs)))

    def run_errors(self, run_id: int) -> list[dict]:
        """Per-response errors of a run: prompt, error kind, stored message and a short hint. Never raises."""
        out = []
        for r in self.repo.list_responses(run_id):
            if r["status"] != "error":
                continue
            kind, _, msg = (r["error"] or "").partition(": ")
            out.append({"prompt": r["prompt_text"], "kind": kind, "message": msg or r["error"], "hint": ERROR_HINTS.get(kind, "")})
        return out

    def grounding_summary(self, run_id: int) -> dict:
        """How many OK responses could return sources, and how many actually did (diagnoses 'Citation Rate is N/A or 0')."""
        ok = self.repo.list_responses(run_id, only_ok=True)
        return {"ok": len(ok), "citation_capable": sum(1 for r in ok if r["citation_capable"]),
                "with_sources": sum(1 for r in ok if r["sources"])}

    def _save_error(self, run_id, p, sample, provider, model, label, temperature, e: AIError) -> None:
        self.repo.save_response(run_id, {
            "prompt_id": p["id"], "prompt_text": p["text"], "platform_label": label, "provider": provider, "model": model, "source": "live",
            "sample_idx": sample, "temperature": temperature, "status": "error", "error": f"{e.kind}: {str(e)[:300]}", "text": "",
            "sources": [], "citation_capable": False}, [])

    # ------------------------------------------------------------------ manual import
    def import_manual(self, pid: int, platform_name: str, items: Sequence[dict], *, platform_shows_sources: bool = False,
                      weights: Optional[dict] = None) -> RunSummary:
        """Store responses the user copied from another platform. ``platform_name`` is whatever they truly tested."""
        es, _ = self._require(pid)
        platform = clean(platform_name, max_len=80, field="Platform name")
        slug = re.sub(r"[^a-z0-9]+", "-", platform.lower()).strip("-")[:60] or "manual"
        label = f"{platform} (user-provided)"
        clean_items = []
        for it in items:
            prompt = clean(it.get("prompt", ""), max_len=600, field="Prompt")
            text = (it.get("text") or "").strip()
            if not text:
                raise ValidationError("Each imported response needs text")
            if len(text) > MAX_MANUAL_TEXT:
                raise ValidationError(f"Response text is too long (max {MAX_MANUAL_TEXT} characters)")
            clean_items.append((prompt, text, list(it.get("sources") or [])))
        if not clean_items:
            raise ValidationError("Nothing to import")
        run_id = self.repo.start_run(pid, "ai", provider="manual", model=slug, methodology_version=methodology_version(weights),
                                     params={"imported": len(clean_items), "platform": platform, "detector": DETECTOR_VERSION},
                                     note="Responses pasted by the user; not generated by ARGOS.")
        for prompt, text, srcs in clean_items:
            dets = analyze_response(text, es.entities, srcs, platform_shows_sources)
            self.repo.save_response(run_id, {
                "prompt_id": None, "prompt_text": prompt, "platform_label": label, "provider": "manual", "model": slug, "source": "manual",
                "sample_idx": 0, "temperature": None, "status": "ok", "error": "", "text": text, "sources": srcs,
                "citation_capable": platform_shows_sources}, [d.to_row() for d in dets])
        self.repo.finish_run(run_id, "completed")
        excluded = self.score_run(pid, run_id, weights=weights)
        self.refresh_recommendations(pid, run_id)
        return RunSummary(run_id, "completed", len(clean_items), len(clean_items), 0, "", excluded)

    # ------------------------------------------------------------------ analysis / scoring
    def reanalyze(self, pid: int, run_id: int) -> int:
        """Re-run deterministic detection on stored text (e.g. after adding a competitor or alias). Returns responses updated."""
        es, _ = self._require(pid)
        n = 0
        for r in self.repo.list_responses(run_id, only_ok=True):
            dets = analyze_response(r["text"], es.entities, r["sources"], r["citation_capable"])
            self.repo.replace_mentions(r["id"], [d.to_row() for d in dets])
            n += 1
        return n

    def records_for_run(self, pid: int, run_id: int) -> tuple[list[gs.ResponseRecord], int]:
        """Records used for headline metrics (branded prompts excluded) and the number excluded."""
        es = self.ws.entity_set(pid)
        responses = self.repo.list_responses(run_id, only_ok=True)
        mentions = self.repo.list_mentions([r["id"] for r in responses])
        recs = gs.records_from_db(responses, mentions)
        if es.target is None:
            return recs, 0
        branded = {r["id"] for r in responses if prompt_names_brand(r["prompt_text"], es.target)}
        return [r for r in recs if r.response_id not in branded], len(branded)

    def score_run(self, pid: int, run_id: int, *, weights: Optional[dict] = None) -> int:
        """Compute and persist scores for one run (single provider/model scope). Returns number of branded responses excluded."""
        es = self.ws.entity_set(pid)
        run = self.repo.get_run(run_id)
        if es.target is None or run is None:
            return 0
        recs, excluded = self.records_for_run(pid, run_id)
        scope = gs.compute_scope(recs, target_id=es.target.id, competitor_ids=es.competitor_ids, domains=es.domains, weights=weights,
                                 measured_at=iso(), provider=run["provider"], model=run["model"],
                                 label=recs[0].platform_label if recs else f"{run['provider']} ({run['model']})")
        rows = gs.scope_rows(scope)
        if run["provider"] == "manual":                      # user-supplied responses: keep that provenance visible
            for r in rows:
                if r["quality"] == Quality.MEASURED.value:
                    r["quality"] = Quality.USER_PROVIDED.value
        self.repo.replace_scores(pid, run_id, rows)
        return excluded

    def refresh_recommendations(self, pid: int, run_id: int) -> int:
        """Rebuild the AI-visibility recommendations from one run's stored evidence (headline prompts only). Returns the count."""
        es = self.ws.entity_set(pid)
        run = self.repo.get_run(run_id)
        if es.target is None or run is None:
            return 0
        recs, _ = self.records_for_run(pid, run_id)
        responses = self.repo.list_responses(run_id, only_ok=True)
        mentions = self.repo.list_mentions([r["id"] for r in responses])
        items = ca.analysed_from_db(responses, mentions, recs)
        pv = ca.prompt_visibility(items, es.target.id, es.competitor_ids)
        km = ca.keyword_coverage(items, es.target.id, self.repo.list_keywords(pid))
        scores = {r["metric_key"]: r for r in self.repo.list_scores(pid, run_id=run_id, scope="target")}
        label = recs[0].platform_label if recs else f"{run['provider']} ({run['model']})"
        rows = ai_recommendations(target_name=es.target.name, scores=scores, prompt_rows=pv, has_competitors=bool(es.competitor_ids),
                                  keyword_metrics=km, provider_label=label)
        self.repo.replace_recommendations(pid, run_id, "ai_visibility", rows)
        return len(rows)
