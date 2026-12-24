"""Hard monthly caps for AI spend. Backed by the ``spend_ledgers`` table.

Three caps come from the active ``TierPlan``: provider requests, AI runs and *known* USD spend, all per calendar month (UTC).
Every request is checked **before** it is made and recorded **after**; once a cap is reached further requests raise
``SpendCapExceeded`` (kind ``budget``-like). Nothing here estimates prices: a request whose cost is unknown is recorded with
cost ``NULL`` and counts only against the request cap (set ``block_unknown_cost=True`` to refuse such requests when a USD cap
is set). The ledger is deployment-level on purpose, so deleting or restoring a workspace can never reset a cap.

Concurrency: a lock serialises check+record inside one process. Two separate processes sharing one database can overshoot by
at most the requests in flight; ARGOS is a single Streamlit process, so this is documented rather than engineered around.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from ..config import TierPlan
from ..database.repository import Repository

_LOCK = threading.Lock()


class SpendCapExceeded(Exception):
    """A monthly cap would be exceeded. The message is safe to show to the user."""

    def __init__(self, reason: str, cap: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.cap = cap          # "requests" | "runs" | "spend" | "unknown_cost"


@dataclass(frozen=True)
class GuardDecision:
    allowed: bool
    reason: str = ""
    cap: str = ""
    requests_remaining: int = 0
    runs_remaining: int = 0
    spend_remaining_usd: float = 0.0


def current_period(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m")


class SpendGuard:
    def __init__(self, repo: Repository, plan: TierPlan, *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 block_unknown_cost: bool = False):
        self.repo = repo
        self.plan = plan
        self.clock = clock
        self.block_unknown_cost = block_unknown_cost

    def period(self) -> str:
        return current_period(self.clock())

    def usage(self) -> dict:
        t = self.repo.spend_totals(self.period())
        p = self.plan
        t.update(request_cap=p.monthly_request_cap, run_cap=p.monthly_run_cap, spend_cap_usd=p.monthly_spend_cap_usd,
                 requests_remaining=max(0, p.monthly_request_cap - t["requests"]),
                 runs_remaining=max(0, p.monthly_run_cap - t["runs"]),
                 spend_remaining_usd=max(0.0, p.monthly_spend_cap_usd - t["cost_usd"]))
        return t

    def check(self, *, requests: int = 0, runs: int = 0, cost_usd: Optional[float] = None) -> GuardDecision:
        u = self.usage()
        rr, nr, sr = u["requests_remaining"], u["runs_remaining"], u["spend_remaining_usd"]

        def no(reason: str, cap: str) -> GuardDecision:
            return GuardDecision(False, reason, cap, rr, nr, sr)
        if requests > rr:
            return no(f"Monthly request cap reached ({u['requests']}/{u['request_cap']}). Resets next month or raise ARGOS_MONTHLY_REQUEST_CAP.", "requests")
        if runs > nr:
            return no(f"Monthly run cap reached ({u['runs']}/{u['run_cap']}).", "runs")
        if cost_usd is None:
            if requests and self.block_unknown_cost and self.plan.monthly_spend_cap_usd > 0:
                return no("This request has no known price, and unknown-cost requests are blocked while a spend cap is set.", "unknown_cost")
        elif cost_usd > sr + 1e-12:
            return no(f"Monthly spend cap reached (${u['cost_usd']:.2f} of ${u['spend_cap_usd']:.2f}).", "spend")
        return GuardDecision(True, "", "", rr, nr, sr)

    def ensure(self, **kw) -> None:
        d = self.check(**kw)
        if not d.allowed:
            raise SpendCapExceeded(d.reason, d.cap)

    def record_request(self, *, requests: int = 1, cost_usd: Optional[float] = None, provider: str = "", model: str = "",
                       tokens_in: Optional[int] = None, tokens_out: Optional[int] = None, project_id: Optional[int] = None,
                       agent_id: Optional[int] = None, note: str = "") -> None:
        """Check the caps and, if they allow it, write the ledger row. Raises ``SpendCapExceeded`` otherwise."""
        with _LOCK:
            self.ensure(requests=requests, cost_usd=cost_usd)
            self.repo.add_spend(self.period(), kind="request", requests=requests, cost_usd=cost_usd, provider=provider, model=model,
                                tokens_in=tokens_in, tokens_out=tokens_out, project_id=project_id, agent_id=agent_id, note=note)

    def record_run(self, *, project_id: Optional[int] = None, agent_id: Optional[int] = None, note: str = "") -> None:
        with _LOCK:
            self.ensure(runs=1)
            self.repo.add_spend(self.period(), kind="run", requests=0, project_id=project_id, agent_id=agent_id, note=note)


def manual_allowance(guard: SpendGuard, wanted: int) -> tuple[int, str]:
    """For AI calls a person starts by hand: how many of ``wanted`` requests the monthly caps still allow, and why if none."""
    u = guard.usage()
    if u["runs_remaining"] <= 0:
        return 0, f"Monthly run cap reached ({u['runs']}/{u['run_cap']}). Resets next month, or change it in Settings → Plan."
    if u["requests_remaining"] <= 0:
        return 0, f"Monthly request cap reached ({u['requests']}/{u['request_cap']}). Resets next month, or change it in Settings → Plan."
    if u["cost_usd"] > 0 and u["cost_usd"] >= u["spend_cap_usd"]:
        return 0, f"Monthly spend cap reached (${u['cost_usd']:.2f} of ${u['spend_cap_usd']:.2f}). Change it in Settings → Plan."
    return min(max(0, int(wanted)), u["requests_remaining"]), ""


def record_manual(guard: SpendGuard, *, requests: int, cost_usd: Optional[float] = None, provider: str = "", model: str = "",
                  project_id: Optional[int] = None, note: str = "") -> None:
    """Write a hand-started AI action to the ledger. It already happened, so this records and never refuses."""
    with _LOCK:
        guard.repo.add_spend(guard.period(), kind="run", requests=0, project_id=project_id, note=note)
        if requests > 0:
            guard.repo.add_spend(guard.period(), kind="request", requests=requests, cost_usd=cost_usd, provider=provider, model=model,
                                 project_id=project_id, note=note)


class RequestBudget:
    """What an agent action receives: a handle that spends from the guard one request at a time, capped per action too."""

    def __init__(self, guard: SpendGuard, *, max_requests: int, project_id: Optional[int] = None, agent_id: Optional[int] = None):
        self.guard, self.max_requests = guard, max(0, int(max_requests))
        self.project_id, self.agent_id = project_id, agent_id
        self.used = 0
        self.cost_usd = 0.0

    @property
    def remaining(self) -> int:
        return max(0, self.max_requests - self.used)

    def consume(self, requests: int = 1, *, cost_usd: Optional[float] = None, provider: str = "", model: str = "",
                tokens_in: Optional[int] = None, tokens_out: Optional[int] = None, note: str = "") -> None:
        if requests > self.remaining:
            raise SpendCapExceeded(f"This action's request limit ({self.max_requests}) is reached.", "action")
        self.guard.record_request(requests=requests, cost_usd=cost_usd, provider=provider, model=model, tokens_in=tokens_in,
                                  tokens_out=tokens_out, project_id=self.project_id, agent_id=self.agent_id, note=note)
        self.used += requests
        if cost_usd:
            self.cost_usd += cost_usd
