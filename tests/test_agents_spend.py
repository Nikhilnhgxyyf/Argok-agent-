"""Spend Cap Guard and Autopilot Agent Runner: hard caps, approvals, gating, no silent execution."""
from datetime import datetime, timedelta, timezone

import pytest

from argos import config as C
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.services import agents as A
from argos.services.spend_guard import RequestBudget, SpendCapExceeded, SpendGuard, current_period
from argos.services.workspace import WorkspaceService

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def settings(tier="scale", **kw):
    return C.load_settings({"ARGOS_TIER": tier, **{k: str(v) for k, v in kw.items()}}, load_env_file=False)


@pytest.fixture()
def repo(tmp_path):
    return Repository(make_engine(f"sqlite:///{tmp_path / 'g.db'}"))


@pytest.fixture()
def pid(repo):
    return WorkspaceService(repo).create_workspace("W")


# ------------------------------------------------------------------ guard
def test_request_cap_is_hard(repo):
    g = SpendGuard(repo, settings(ARGOS_MONTHLY_REQUEST_CAP=3).plan, clock=Clock())
    g.record_request(requests=2)
    g.record_request(requests=1)
    with pytest.raises(SpendCapExceeded) as e:
        g.record_request(requests=1)
    assert e.value.cap == "requests" and "cap reached" in str(e.value)
    assert repo.spend_totals(g.period())["requests"] == 3                    # the refused request was NOT recorded
    assert g.usage()["requests_remaining"] == 0


def test_spend_cap_counts_known_cost_only_and_rejects_over_cap_even_first_request(repo):
    g = SpendGuard(repo, settings(ARGOS_MONTHLY_SPEND_CAP_USD=1.0).plan, clock=Clock())
    g.record_request(cost_usd=0.6)
    g.record_request(cost_usd=None)                                         # unknown cost: allowed, recorded as NULL
    assert g.usage()["cost_usd"] == pytest.approx(0.6) and g.usage()["unknown_cost_requests"] == 1
    assert not g.check(cost_usd=0.5).allowed and g.check(cost_usd=0.5).cap == "spend"
    assert g.check(cost_usd=0.4).allowed
    with pytest.raises(SpendCapExceeded):
        g.record_request(cost_usd=5.0)


def test_block_unknown_cost_option(repo):
    g = SpendGuard(repo, settings().plan, clock=Clock(), block_unknown_cost=True)
    d = g.check(requests=1, cost_usd=None)
    assert not d.allowed and d.cap == "unknown_cost"
    assert g.check(requests=0).allowed


def test_run_cap_and_month_rollover(repo):
    clock = Clock()
    g = SpendGuard(repo, settings(ARGOS_MONTHLY_RUN_CAP=1, ARGOS_MONTHLY_REQUEST_CAP=1).plan, clock=clock)
    g.record_run()
    with pytest.raises(SpendCapExceeded) as e:
        g.record_run()
    assert e.value.cap == "runs"
    g.record_request()
    clock.t = datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)                 # new calendar month -> fresh allowance
    assert current_period(clock.t) == "2027-01" and g.check(requests=1, runs=1).allowed


def test_request_budget_limits_per_action_and_records(repo):
    g = SpendGuard(repo, settings().plan, clock=Clock())
    b = RequestBudget(g, max_requests=2, project_id=1, agent_id=2)
    b.consume(provider="gemini", model="m", cost_usd=0.01)
    b.consume()
    with pytest.raises(SpendCapExceeded) as e:
        b.consume()
    assert e.value.cap == "action" and b.used == 2 and b.remaining == 0
    rows = repo.list_spend(g.period())
    assert len(rows) == 2 and {r["agent_id"] for r in rows} == {2}


def test_ledger_survives_workspace_deletion(repo, pid):
    g = SpendGuard(repo, settings().plan, clock=Clock())
    g.record_request(requests=4, project_id=pid)
    repo.delete_project(pid)
    assert g.usage()["requests"] == 4


# ------------------------------------------------------------------ runner
def seed_drift(repo, pid):
    """A target + one stored AI run whose answer carries a stale price, plus a matching fact."""
    from argos.ai import base
    from argos.ai.base import LLMResult
    from argos.ai.gateway import AIGateway
    from argos.services.ai_visibility import AIVisibilityService
    ws = WorkspaceService(repo)
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_prompts(pid, ["What does Acme cost?", "Is Acme good?"], "custom")

    class P(base.LLMProvider):
        name, model, supports_sources = "fake", "m1", False

        def check_available(self):
            return True, "ok"

        def generate(self, req):
            return LLMResult(text="The Acme Starter plan costs $19 per month." if "cost" in req.prompt else "Acme is good.",
                             provider="fake", model="m1", sources=[], citation_capable=False)
    AIVisibilityService(repo).run(pid, AIGateway(P(), repo, sleep=lambda s: None))
    repo.upsert_fact(pid, "starter_price", "Acme Starter plan costs $29 per month", expected=["$29"], outdated=["$19"])


def runner(repo, tier="scale", executors=None, clock=None, **kw):
    s = settings(tier, **kw)
    return A.AgentRunner(repo, s, executors=executors, clock=clock or Clock())


def test_runner_is_feature_gated(repo, pid):
    r = runner(repo, "growth")
    with pytest.raises(C.FeatureLocked):
        r.create_agent(pid, "x", "fact_watch")
    ag = repo.upsert_agent(pid, "x", "fact_watch", enabled=True)               # even if a row exists (e.g. restored/edited)
    rep = r.run_agent(ag)
    assert rep.status == "locked" and repo.list_approvals(pid) == []
    assert repo.get_agent(ag)["last_run_at"] is None                          # schedule not advanced while locked


def test_enabled_agent_cap_per_workspace(repo, pid):
    r = runner(repo, ARGOS_MAX_AGENTS=1)
    a = r.create_agent(pid, "a", "fact_watch")
    b = r.create_agent(pid, "b", "score_watch")
    r.enable(a)
    with pytest.raises(A.AgentError):
        r.enable(b)
    r.enable(a)                                                                # re-enabling the same one is fine
    with pytest.raises(A.AgentError):
        r.create_agent(pid, "c", "nonexistent")


def test_fact_watch_creates_pending_review_and_dedupes(repo, pid):
    seed_drift(repo, pid)
    r = runner(repo)
    ag = r.create_agent(pid, "facts", "fact_watch", interval_hours=6)
    r.enable(ag)
    rep = r.run_agent(ag)
    assert rep.status == "ok" and rep.created == 1
    item = repo.list_approvals(pid)[0]
    assert item["status"] == "pending" and item["action_type"] == "review_fact_drift" and item["est_requests"] == 0
    assert item["payload"]["fact_key"] == "starter_price" and "$19" in item["payload"]["findings"][0]["evidence"]
    again = r.run_agent(ag)
    assert again.created == 0 and again.deduped == 1 and len(repo.list_approvals(pid)) == 1
    a = repo.get_agent(ag)
    assert a["last_status"] == "ok" and a["next_run_at"] > a["last_run_at"]


def test_due_scheduling_uses_interval_and_run_due(repo, pid):
    seed_drift(repo, pid)
    clock = Clock()
    r = runner(repo, clock=clock)
    ag = r.create_agent(pid, "facts", "fact_watch", interval_hours=6)
    assert r.due() == []                                                       # disabled
    r.enable(ag)
    assert [a["id"] for a in r.due()] == [ag]
    assert len(r.run_due()) == 1 and r.due() == []
    clock.t = T0 + timedelta(hours=5, minutes=59)
    assert r.due() == []
    clock.t = T0 + timedelta(hours=6, seconds=1)
    assert [a["id"] for a in r.due()] == [ag]


def test_approval_flow_for_review_item_and_double_decisions(repo, pid):
    seed_drift(repo, pid)
    r = runner(repo)
    ag = r.create_agent(pid, "facts", "fact_watch")
    r.run_agent(ag)
    item = repo.list_approvals(pid)[0]
    assert r.execute(item["id"]).status == A.PENDING                           # cannot execute before approval
    assert r.approve(item["id"], "alice") and not r.approve(item["id"]) and not r.reject(item["id"])
    out = r.execute(item["id"])
    assert out.status == A.EXECUTED
    done = repo.get_approval(item["id"])
    assert done["status"] == "executed" and done["decided_by"] == "alice" and done["result"] == {"acknowledged": True}


def test_prompt_refresh_always_waits_without_executor_and_never_spends(repo, pid):
    seed_drift(repo, pid)
    r = runner(repo)
    ag = r.create_agent(pid, "refresh", "prompt_refresh", approval_required=False, params={"samples_per_prompt": 2})
    rep = r.run_agent(ag)
    item = repo.list_approvals(pid, status="pending")[0]
    assert rep.executed == 0 and item["action_type"] == "rerun_prompts" and item["est_requests"] == 4
    assert r.guard.usage()["requests"] == 0
    r.approve(item["id"])
    out = r.execute(item["id"])
    assert out.status == A.APPROVED and "No executor" in out.message
    assert r.guard.usage()["requests"] == 0


def test_executor_runs_only_after_approval_and_spends_through_guard(repo, pid):
    seed_drift(repo, pid)
    calls = []

    def rerun(ap, budget):
        for _ in range(ap["est_requests"]):
            budget.consume(provider="fake", model="m1", cost_usd=0.001)
        calls.append(ap["id"])
        return {"ok": True}
    r = runner(repo, executors={"rerun_prompts": rerun})
    ag = r.create_agent(pid, "refresh", "prompt_refresh", params={"samples_per_prompt": 2})   # approval_required default True
    r.run_agent(ag)
    item = repo.list_approvals(pid)[0]
    assert calls == []                                                          # created, not executed
    r.approve(item["id"])
    out = r.execute(item["id"])
    assert out.status == A.EXECUTED and calls == [item["id"]] and out.result["requests_used"] == 4
    u = r.guard.usage()
    assert u["requests"] == 4 and u["runs"] == 1 and u["cost_usd"] == pytest.approx(0.004)
    assert r.execute(item["id"]).status == A.EXECUTED and calls == [item["id"]]   # second call is a no-op, not a second run


def test_auto_execution_only_when_schedule_allows_and_executor_exists(repo, pid):
    seed_drift(repo, pid)
    calls = []
    r = runner(repo, executors={"rerun_prompts": lambda ap, b: calls.append(1) or b.consume() or {}})
    ag = r.create_agent(pid, "auto", "prompt_refresh", approval_required=False)
    rep = r.run_agent(ag)
    assert rep.executed == 1 and calls == [1]
    it = repo.list_approvals(pid)[0]
    assert it["status"] == "executed" and it["decided_by"].startswith("auto:")


def test_always_approve_actions_are_never_auto_executed(repo, pid):
    seed_drift(repo, pid)
    calls = []
    role = {"publisher": ("Publisher", "x", lambda ctx: [A.ProposedAction("publish_faq", "Publish FAQ", {}, est_requests=1, always_approve=True)])}
    r = A.AgentRunner(repo, settings(), executors={"publish_faq": lambda ap, b: calls.append(1) or {}}, roles=role, clock=Clock())
    ag = r.create_agent(pid, "pub", "publisher", approval_required=False)
    rep = r.run_agent(ag)
    assert calls == [] and rep.executed == 0 and repo.list_approvals(pid)[0]["status"] == "pending"


def test_cap_reached_creates_no_approval_and_reports_why(repo, pid):
    seed_drift(repo, pid)
    r = runner(repo, ARGOS_MONTHLY_REQUEST_CAP=3)
    ag = r.create_agent(pid, "refresh", "prompt_refresh", params={"samples_per_prompt": 2})    # needs 4 > 3
    rep = r.run_agent(ag)
    assert rep.status == "capped" and rep.created == 0 and "request cap" in rep.blocked[0]
    assert repo.list_approvals(pid) == []


def test_per_run_request_limit_clips_the_estimate(repo, pid):
    seed_drift(repo, pid)
    r = runner(repo)
    ag = r.create_agent(pid, "refresh", "prompt_refresh", max_requests_per_run=2, params={"samples_per_prompt": 5})
    r.run_agent(ag)
    it = repo.list_approvals(pid)[0]
    assert it["est_requests"] == 2 and it["payload"]["clipped_from_requests"] == 10


def test_executor_cannot_exceed_monthly_cap_mid_action(repo, pid):
    seed_drift(repo, pid)

    def greedy(ap, budget):
        for _ in range(10):
            budget.consume()
        return {}
    r = runner(repo, executors={"rerun_prompts": greedy}, ARGOS_MONTHLY_REQUEST_CAP=3)
    ag = r.create_agent(pid, "refresh", "prompt_refresh", max_requests_per_run=10)
    # cap 3 < est 2 prompts*1 sample = 2 -> allowed to propose; the executor then tries 10 but its action limit is 2
    r.run_agent(ag)
    it = repo.list_approvals(pid)[0]
    r.approve(it["id"])
    out = r.execute(it["id"])
    assert out.status == A.FAILED and repo.get_approval(it["id"])["result"]["requests_used"] == 2
    assert r.guard.usage()["requests"] == 2


def test_executor_failure_is_recorded_without_leaking_details(repo, pid):
    seed_drift(repo, pid)

    def boom(ap, budget):
        raise RuntimeError("api key sk-SECRET leaked")
    r = runner(repo, executors={"rerun_prompts": boom})
    ag = r.create_agent(pid, "refresh", "prompt_refresh")
    r.run_agent(ag)
    it = repo.list_approvals(pid)[0]
    r.approve(it["id"])
    out = r.execute(it["id"])
    stored = repo.get_approval(it["id"])
    assert out.status == A.FAILED and "SECRET" not in out.message and "SECRET" not in str(stored["result"])
    assert stored["result"]["error"] == "RuntimeError"


def test_score_watch_flags_a_real_drop_only(repo, pid):
    from tests.test_score_diff import GOOD, BAD, provider
    from argos.ai.gateway import AIGateway
    from argos.services.ai_visibility import AIVisibilityService
    ws = WorkspaceService(repo)
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.add_prompts(pid, [f"Best tools {i}?" for i in range(4)], "custom")

    def go(ans, src):
        repo.cache_purge(expired_only=False)
        AIVisibilityService(repo).run(pid, AIGateway(provider(ans, src), repo, sleep=lambda s: None))
    r = runner(repo)
    ag = r.create_agent(pid, "watch", "score_watch")
    go(GOOD, "https://acme.com/a")
    assert r.run_agent(ag).created == 0                                        # one run: nothing to compare
    go(GOOD, "https://acme.com/a")
    assert r.run_agent(ag).created == 0                                        # no change
    go(BAD, "https://rival.io/a")
    assert r.run_agent(ag).created == 1
    it = repo.list_approvals(pid)[0]
    assert it["action_type"] == "review_score_drop" and it["payload"]["drivers"]


def test_handler_crash_is_contained(repo, pid):
    def bad(ctx):
        raise ValueError("internal detail")
    r = A.AgentRunner(repo, settings(), roles={"bad": ("Bad", "x", bad)}, clock=Clock())
    ag = r.create_agent(pid, "b", "bad")
    rep = r.run_agent(ag)
    assert rep.status == "error" and "internal detail" not in rep.message and repo.get_agent(ag)["last_status"] == "error"
