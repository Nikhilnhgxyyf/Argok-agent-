"""Autopilot Agent Runner (Tier 3). Agents *propose* actions; humans approve anything that costs money or changes content.

Design rules
* Feature-gated: nothing runs unless the plan includes ``autopilot_agents``; enabled agents per workspace are capped by the plan.
* No background scheduler exists in Streamlit. ``run_due()`` is called by the app (a button, or an external cron hitting the app),
  and the Agents page must say so. Nothing runs while the app is closed.
* An agent never calls an AI provider itself. A role handler only reads stored data and returns ``ProposedAction`` items.
  Paid work happens only in an *executor* (registered per action type) that receives a ``RequestBudget`` backed by the spend guard.
* Actions that need requests or change content stay ``pending`` until a person approves them, unless the schedule has
  ``approval_required = 0`` AND the action is not flagged ``always_approve`` AND an executor is registered. The spend guard
  applies either way, and a refused cap never creates an approval.
* Identical pending proposals are de-duplicated, so a daily agent does not pile up copies.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from ..config import FEATURE_AUTOPILOT, FeatureLocked, Settings, TierPlan, require_feature
from ..database.repository import Repository, iso
from .diagnostics import FactDriftService, ScoreDropService
from .spend_guard import RequestBudget, SpendCapExceeded, SpendGuard

PENDING, APPROVED, REJECTED, EXECUTED, FAILED = "pending", "approved", "rejected", "executed", "failed"
MAX_FINDINGS_IN_PAYLOAD = 10


@dataclass
class ProposedAction:
    action_type: str
    title: str
    payload: dict = field(default_factory=dict)
    est_requests: int = 0
    est_cost_usd: Optional[float] = None
    always_approve: bool = False          # content/publishing changes: never auto-executed
    dedupe_parts: tuple = ()

    def dedupe_key(self, project_id: int) -> str:
        raw = json.dumps([project_id, self.action_type, self.dedupe_parts or self.title], default=str, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()[:32]


@dataclass
class AgentContext:
    repo: Repository
    project_id: int
    agent: dict
    now: datetime


Handler = Callable[[AgentContext], list]
Executor = Callable[[dict, RequestBudget], dict]


# ------------------------------------------------------------------------------------------------ role handlers
def _fact_watch(ctx: AgentContext) -> list[ProposedAction]:
    run, rep = FactDriftService(ctx.repo).check_latest(ctx.project_id)
    if not run:
        return []
    by_fact: dict[str, list] = {}
    for f in rep.flagged:
        by_fact.setdefault(f.fact_key, []).append(f)
    out = []
    for key, items in sorted(by_fact.items()):
        worst = "stale_value" if any(i.status == "stale_value" for i in items) else "possible_conflict"
        out.append(ProposedAction(
            "review_fact_drift", f"Fact '{key}' flagged in {len(items)} answer(s) ({worst.replace('_', ' ')})",
            {"fact_key": key, "run_id": run["id"], "status": worst,
             "findings": [{"response_id": i.response_id, "status": i.status, "matched": i.matched, "evidence": i.evidence}
                          for i in items[:MAX_FINDINGS_IN_PAYLOAD]]},
            dedupe_parts=(key, run["id"], worst)))
    return out


def _score_watch(ctx: AgentContext) -> list[ProposedAction]:
    rep, _ = ScoreDropService(ctx.repo).diff_latest(ctx.project_id)
    if rep is None or rep.direction != "drop":
        return []
    h = rep.headline
    return [ProposedAction(
        "review_score_drop", f"{h.key.replace('_', ' ')} fell between runs {rep.old_run_id} and {rep.new_run_id}",
        {"old_run_id": rep.old_run_id, "new_run_id": rep.new_run_id, "metric": h.key, "old": h.old, "new": h.new,
         "verdict": h.verdict, "warnings": rep.warnings, "drivers": [{"kind": d.kind, "text": d.text} for d in rep.drivers[:6]]},
        dedupe_parts=(rep.old_run_id, rep.new_run_id))]


def _prompt_refresh(ctx: AgentContext) -> list[ProposedAction]:
    params = ctx.agent.get("params") or {}
    prompts = [p for p in ctx.repo.list_prompts(ctx.project_id, active_only=True)]
    if not prompts:
        return []
    ids = [p["id"] for p in prompts]
    samples = max(1, int(params.get("samples_per_prompt", 1)))
    est = len(ids) * samples
    return [ProposedAction("rerun_prompts", f"Re-run {len(ids)} prompt(s) x {samples} sample(s)",
                           {"prompt_ids": ids, "samples_per_prompt": samples, "grounding": bool(params.get("grounding", False))},
                           est_requests=est, dedupe_parts=(tuple(ids), samples, ctx.now.strftime("%Y-%m-%d")))]


def _competitor_watch(ctx: AgentContext) -> list[ProposedAction]:
    rep, _ = ScoreDropService(ctx.repo).diff_latest(ctx.project_id)
    if rep is None:
        return []
    names = list(rep.competitors_appeared)
    taking = next((d.items for d in rep.drivers if d.kind == "competitors_on_lost_prompts"), [])
    for n in taking:
        if n not in names:
            names.append(n)
    if not names:
        return []
    return [ProposedAction(
        "review_competitor_move", "Competitor movement: " + ", ".join(names[:4]) + (" …" if len(names) > 4 else ""),
        {"old_run_id": rep.old_run_id, "new_run_id": rep.new_run_id, "appeared": rep.competitors_appeared, "on_lost_prompts": list(taking),
         "note": "Based on stored answers of two runs with the same provider and model."},
        dedupe_parts=(rep.old_run_id, rep.new_run_id, tuple(sorted(names))))]


def _report_compile(ctx: AgentContext) -> list[ProposedAction]:
    from ..reports import builder
    data = builder.collect(ctx.repo, ctx.project_id)
    if not data["ai"]["sources"] and not data["site"]:
        return []
    md = builder.to_markdown(data)
    day = ctx.now.strftime("%Y-%m-%d")
    return [ProposedAction("review_report", f"Report compiled for {day}", {"markdown": md[:30000], "truncated": len(md) > 30000, "generated_at": data["generated_at"]},
                           dedupe_parts=(day, len(md)))]


ROLES: dict[str, tuple[str, str, Handler]] = {
    "fact_watch": ("Fact Watch", "Checks the latest answers against your ground-truth facts. No AI requests.", _fact_watch),
    "score_watch": ("Score Watch", "Compares the latest two runs and flags real drops. No AI requests.", _score_watch),
    "competitor_watch": ("Competitor Monitor", "Flags competitors that appeared or took over prompts between runs. No AI requests.", _competitor_watch),
    "report_compile": ("Report Compiler", "Compiles the latest stored results into a Markdown report. No AI requests.", _report_compile),
    "prompt_refresh": ("Visibility Checker", "Proposes re-running your prompts. Uses AI requests, so it always waits for your approval.", _prompt_refresh),
}


@dataclass
class AgentRunReport:
    agent_id: int
    name: str
    status: str                    # ok | locked | capped | error | noop
    message: str
    created: int = 0
    deduped: int = 0
    executed: int = 0
    blocked: list[str] = field(default_factory=list)


class AgentError(ValueError):
    """Message is safe to show to the user."""


class AgentRunner:
    def __init__(self, repo: Repository, settings: Settings, *, executors: Optional[dict[str, Executor]] = None,
                 roles: Optional[dict] = None, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 guard: Optional[SpendGuard] = None):
        self.repo, self.settings, self.clock = repo, settings, clock
        self.executors = dict(executors or {})
        self.roles = dict(roles or ROLES)
        self.guard = guard or SpendGuard(repo, settings.plan, clock=clock)

    @property
    def plan(self) -> TierPlan:
        return self.settings.plan

    # ------------------------------------------------------------------ management
    def create_agent(self, project_id: int, name: str, role: str, *, interval_hours: int = 24, approval_required: bool = True,
                     max_requests_per_run: int = 20, params: Optional[dict] = None) -> int:
        require_feature(self.settings, FEATURE_AUTOPILOT)
        if role not in self.roles:
            raise AgentError(f"Unknown agent role '{role}'.")
        return self.repo.upsert_agent(project_id, name, role, interval_hours=interval_hours, enabled=False,
                                      approval_required=approval_required, max_requests_per_run=max_requests_per_run, params=params)

    def enable(self, agent_id: int) -> None:
        require_feature(self.settings, FEATURE_AUTOPILOT)
        ag = self.repo.get_agent(agent_id)
        if not ag:
            raise AgentError("Agent not found.")
        on = [a for a in self.repo.list_agents(ag["project_id"], enabled_only=True) if a["id"] != agent_id]
        if len(on) >= self.plan.max_agents:
            raise AgentError(f"{self.plan.title} allows {self.plan.max_agents} enabled agent(s) per workspace.")
        self.repo.set_agent_enabled(agent_id, True, next_run_at=iso(self.clock()))

    def disable(self, agent_id: int) -> None:
        self.repo.set_agent_enabled(agent_id, False)

    def reset_stuck(self, project_id: Optional[int] = None) -> int:
        """Release actions left in ``running`` (e.g. the app restarted mid-action). They become ``failed``; nothing is re-run."""
        return self.repo.reset_running_approvals(project_id)

    # ------------------------------------------------------------------ running
    def due(self) -> list[dict]:
        now = iso(self.clock())
        return [a for a in self.repo.list_agents(enabled_only=True) if not a["next_run_at"] or a["next_run_at"] <= now]

    def run_due(self) -> list[AgentRunReport]:
        return [self.run_agent(a["id"]) for a in self.due()]

    def run_agent(self, agent_id: int) -> AgentRunReport:
        ag = self.repo.get_agent(agent_id)
        if not ag:
            raise AgentError("Agent not found.")
        now = self.clock()
        rep = AgentRunReport(agent_id, ag["name"], "ok", "")
        try:
            require_feature(self.settings, FEATURE_AUTOPILOT)
        except FeatureLocked as e:
            rep.status, rep.message = "locked", str(e)
            return rep                                  # no state change: the schedule is not advanced while locked
        role = self.roles.get(ag["role"])
        if role is None:
            rep.status, rep.message = "error", f"Unknown role '{ag['role']}'."
            self._finish(ag, rep, now)
            return rep
        try:
            proposals = role[2](AgentContext(self.repo, ag["project_id"], ag, now))
        except Exception as e:                           # a buggy handler must not take the app down
            rep.status, rep.message = "error", f"{type(e).__name__} while running the agent."
            self._finish(ag, rep, now)
            return rep
        run_budget = ag["max_requests_per_run"]
        for p in proposals:
            if p.est_requests > run_budget:
                if run_budget <= 0:
                    rep.blocked.append(f"{p.title}: agent request limit is 0")
                    continue
                p.payload["clipped_from_requests"] = p.est_requests
                p.est_requests = run_budget
            if p.est_requests:
                d = self.guard.check(requests=p.est_requests, cost_usd=p.est_cost_usd)
                if not d.allowed:
                    rep.status = "capped"
                    rep.blocked.append(f"{p.title}: {d.reason}")
                    continue
            auto = (not ag["approval_required"]) and not p.always_approve and p.action_type in self.executors
            aid, created = self.repo.create_approval(
                ag["project_id"], p.action_type, p.title, schedule_id=ag["id"], payload=p.payload, est_requests=p.est_requests,
                est_cost_usd=p.est_cost_usd, dedupe_key=p.dedupe_key(ag["project_id"]))
            rep.created += int(created)
            rep.deduped += int(not created)
            if auto and created:
                self.repo.transition_approval(aid, [PENDING], APPROVED, decided_by=f"auto:{ag['name']}")
                if self.execute(aid).status == EXECUTED:
                    rep.executed += 1
        parts = [f"{rep.created} new item(s)"]
        if rep.deduped:
            parts.append(f"{rep.deduped} already pending")
        if rep.executed:
            parts.append(f"{rep.executed} auto-executed")
        if rep.blocked:
            parts.append(f"{len(rep.blocked)} blocked")
        rep.message = ", ".join(parts)
        self._finish(ag, rep, now)
        return rep

    def _finish(self, ag: dict, rep: AgentRunReport, now: datetime) -> None:
        self.repo.record_agent_run(ag["id"], status=rep.status, message=rep.message or "; ".join(rep.blocked),
                                   ran_at=iso(now), next_run_at=iso(now + timedelta(hours=ag["interval_hours"])))

    # ------------------------------------------------------------------ approvals
    def approve(self, approval_id: int, by: str = "user") -> bool:
        require_feature(self.settings, FEATURE_AUTOPILOT)
        return self.repo.transition_approval(approval_id, [PENDING], APPROVED, decided_by=by)

    def reject(self, approval_id: int, by: str = "user") -> bool:
        return self.repo.transition_approval(approval_id, [PENDING], REJECTED, decided_by=by)

    def execute(self, approval_id: int) -> "ExecOutcome":
        """Run an *approved* action through its executor. The spend guard is enforced per request via ``RequestBudget``."""
        ap = self.repo.get_approval(approval_id)
        if not ap:
            raise AgentError("Approval item not found.")
        if ap["status"] != APPROVED:
            return ExecOutcome(ap["status"], "Only approved items can be executed.")
        fn = self.executors.get(ap["action_type"])
        if fn is None:
            # review-type items have nothing to execute: approving them is the acknowledgement
            if ap["est_requests"] == 0 and ap["action_type"].startswith("review_"):
                self.repo.transition_approval(approval_id, [APPROVED], EXECUTED, result={"acknowledged": True})
                return ExecOutcome(EXECUTED, "Acknowledged.")
            return ExecOutcome(APPROVED, f"No executor is registered for '{ap['action_type']}' in this app yet.")
        # claim the item first so a double click cannot run it twice
        if not self.repo.transition_approval(approval_id, [APPROVED], "running"):
            return ExecOutcome(ap["status"], "Already being executed.")
        budget = RequestBudget(self.guard, max_requests=ap["est_requests"], project_id=ap["project_id"], agent_id=ap["schedule_id"])
        try:
            if ap["est_requests"]:
                self.guard.record_run(project_id=ap["project_id"], agent_id=ap["schedule_id"], note=ap["action_type"])
            result = fn(ap, budget) or {}
        except SpendCapExceeded as e:
            self.repo.transition_approval(approval_id, ["running"], FAILED,
                                          result={"error": str(e), "cap": e.cap, "requests_used": budget.used})
            return ExecOutcome(FAILED, str(e))
        except Exception as e:
            self.repo.transition_approval(approval_id, ["running"], FAILED,
                                          result={"error": f"{type(e).__name__}", "requests_used": budget.used})
            return ExecOutcome(FAILED, f"The action failed ({type(e).__name__}).")
        result = {**result, "requests_used": budget.used}
        self.repo.transition_approval(approval_id, ["running"], EXECUTED, result=result)
        return ExecOutcome(EXECUTED, "Done.", result)


@dataclass
class ExecOutcome:
    status: str
    message: str
    result: dict = field(default_factory=dict)
