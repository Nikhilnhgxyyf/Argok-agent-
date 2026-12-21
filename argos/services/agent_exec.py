"""Real executors for agent actions that spend provider requests. Registered by the app, never by the agent handlers.

``rerun_prompts`` re-runs the approved prompt ids through the same ``AIVisibilityService`` the Run measurement tab uses, with
the same safety rails (run cap, daily gateway cap) plus the monthly spend guard. Actual requests and any *known* cost are written
to the ledger after the run; the guard is checked before the run starts.
"""
from __future__ import annotations

from typing import Callable, Optional

from ..config import Settings
from ..database.repository import Repository
from .ai_visibility import AIVisibilityService
from .spend_guard import RequestBudget, SpendCapExceeded


def make_rerun_executor(repo: Repository, settings: Settings, make_gateway: Callable[[str], object],
                        get_providers: Callable[[], dict], get_weights: Callable[[], Optional[dict]]):
    def run(approval: dict, budget: RequestBudget) -> dict:
        payload = approval.get("payload") or {}
        ids = [int(i) for i in payload.get("prompt_ids", [])]
        if not ids:
            return {"note": "No prompts to run."}
        provs = get_providers()
        want = payload.get("provider")
        name = want if want in provs and provs[want].available else next((n for n, p in provs.items() if p.available), None)
        if name is None:
            raise RuntimeError("no provider available")
        d = budget.guard.check(requests=budget.max_requests)
        if not d.allowed:
            raise SpendCapExceeded(d.reason, d.cap)
        gw = make_gateway(name)
        samples = max(1, int(payload.get("samples_per_prompt", 1)))
        grounding = bool(payload.get("grounding")) and provs[name].supports_sources
        res = AIVisibilityService(repo).run(approval["project_id"], gw, samples_per_prompt=samples, grounding=grounding,
                                            max_requests=budget.max_requests, weights=get_weights(), prompt_ids=ids,
                                            note_prefix="Autopilot re-run.")
        done = repo.list_responses(res.run_id)
        live = [r for r in done if r["source"] == "live"]
        costs = [r["cost_usd"] for r in live if r.get("cost_usd") is not None]
        if live:
            budget.consume(len(live), cost_usd=sum(costs) if costs else None, provider=provs[name].label, model=provs[name].model,
                           note="autopilot rerun")
        return {"run_id": res.run_id, "status": res.status, "ok": res.ok, "errors": res.errors, "provider": name}
    return run


def build_executors(repo, settings, make_gateway, get_providers, get_weights) -> dict:
    return {"rerun_prompts": make_rerun_executor(repo, settings, make_gateway, get_providers, get_weights)}
