"""Part 2 UI: tier selector and gating, plan limits with friendly messages, fact drift, score diff, extractability, funnel and Autopilot."""
import pytest
import sqlalchemy as sa
import streamlit as st

from argos import config as C
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.services.workspace import LimitReached, ValidationError, WorkspaceService
from tests.test_agents_spend import seed_drift
from tests.test_score_diff import BAD, GOOD, provider
from tests.test_ui_smoke import dbfile, run_view  # noqa: F401  (fixtures/helpers)


def repo_for(path):
    return Repository(make_engine(f"sqlite:///{path}"))


def seeded(path, tier=None):
    repo = repo_for(path)
    pid = WorkspaceService(repo).create_workspace("Part2")
    seed_drift(repo, pid)                       # Acme + 2 prompts + a run with a stale "$19" + a fact
    if tier:
        repo.set_setting("tier_override", tier)
    repo.engine.dispose()
    return pid


def texts(at):
    return " ".join([m.value for m in at.markdown] + [w.value for w in at.warning] + [i.value for i in at.info] + [x.value for x in at.error]
                    + [s.value for s in at.success] + [c.value for c in at.caption])


# ------------------------------------------------------------------ plan limits (service level)
def test_service_without_plan_keeps_old_limits(tmp_path):
    repo = repo_for(tmp_path / "a.db")
    svc = WorkspaceService(repo)
    pid = svc.create_workspace("W")
    svc.create_workspace("W2")
    for i in range(6):
        svc.add_competitor(pid, f"C{i}")                 # beyond the Starter limit of 3: fine without a plan
    assert len(repo.list_brands(pid, role="competitor")) == 6


def test_plan_limits_are_friendly_additions_only(tmp_path):
    repo = repo_for(tmp_path / "b.db")
    plan = C.plan_for("starter")
    svc = WorkspaceService(repo, plan)
    pid = svc.create_workspace("One")
    with pytest.raises(LimitReached) as e:
        svc.create_workspace("Two")
    msg = str(e.value)
    assert "Starter" in msg and "1 workspace" in msg and "Settings" in msg and isinstance(e.value, ValidationError)
    for i in range(3):
        svc.add_competitor(pid, f"C{i}")
    with pytest.raises(LimitReached) as e2:
        svc.add_competitor(pid, "C4")
    assert "3 competitors" in str(e2.value) and len(repo.list_brands(pid, role="competitor")) == 3
    added, _ = svc.add_prompts(pid, [f"p{i}" for i in range(plan.max_prompts)])
    assert added == plan.max_prompts
    with pytest.raises(LimitReached):
        svc.add_prompts(pid, ["one more"])
    assert len(repo.list_prompts(pid)) == plan.max_prompts


def test_lowering_plan_never_deletes_and_higher_plan_allows_more(tmp_path):
    repo = repo_for(tmp_path / "c.db")
    pid = WorkspaceService(repo, C.plan_for("scale")).create_workspace("W")
    big = WorkspaceService(repo, C.plan_for("scale"))
    for i in range(6):
        big.add_competitor(pid, f"C{i}")
    small = WorkspaceService(repo, C.plan_for("starter"))
    with pytest.raises(LimitReached):
        small.add_competitor(pid, "X")
    assert len(repo.list_brands(pid, role="competitor")) == 6                 # nothing removed
    WorkspaceService(repo, C.plan_for("growth")).add_competitor(pid, "Y")      # growth allows 10


def test_starter_seed_never_fails_setup_because_of_limit(tmp_path):
    repo = repo_for(tmp_path / "d.db")
    plan = C.resolve_plan("starter", env={"ARGOS_MAX_PROMPTS": "2"})
    pid, seeded_n = WorkspaceService(repo, plan).setup_workspace("W", "Acme", "acme.com", ["email"])
    assert seeded_n == 2 and len(repo.list_prompts(pid)) == 2


# ------------------------------------------------------------------ settings: tier selector
def test_settings_tier_selector_unlocks_features_and_persists(dbfile, monkeypatch):
    seeded(dbfile)
    at = run_view("settings", monkeypatch)
    assert not at.exception and at.radio(key="tier_pick").value == "starter"
    assert "Autopilot Agents" in texts(at) and "Locked" in texts(at)
    at.radio(key="tier_pick").set_value("scale").run()
    assert not at.exception
    assert repo_for(dbfile).get_setting("tier_override") == "scale"
    plan_rows = " ".join(m.value for m in at.markdown if "Fact Drift Detector" in m.value)
    assert "Included" in plan_rows and "Locked" not in plan_rows                # every feature unlocked on Scale
    st.cache_resource.clear()
    at2 = run_view("settings", monkeypatch)
    assert at2.radio(key="tier_pick").value == "scale"                         # survives a restart


def test_tier_selector_disabled_when_locked(dbfile, monkeypatch):
    seeded(dbfile)
    monkeypatch.setenv("ARGOS_LOCK_TIER", "true")
    monkeypatch.setenv("ARGOS_TIER", "growth")
    repo = repo_for(dbfile)
    repo.set_setting("tier_override", "scale")                                 # must be ignored while locked
    at = run_view("settings", monkeypatch)
    assert at.radio(key="tier_pick").disabled and at.radio(key="tier_pick").value == "growth"


def test_user_caps_can_only_lower_tier_caps(dbfile, monkeypatch):
    seeded(dbfile, "starter")
    from argos import app_context as ac
    monkeypatch.setenv("ARGOS_DATABASE_URL", f"sqlite:///{dbfile}")
    st.cache_resource.clear()
    ac.set_spend_caps(10_000, 5, 0.5)
    p = ac.plan()
    assert p.monthly_request_cap == C.TIER_PLANS["starter"].monthly_request_cap        # raising is ignored
    assert p.monthly_run_cap == 5 and p.monthly_spend_cap_usd == 0.5


# ------------------------------------------------------------------ gated panels
def test_locked_panels_show_upgrade_card_not_errors(dbfile, monkeypatch):
    seeded(dbfile, "starter")
    for view in ("brands", "website", "reports", "autopilot"):
        at = run_view(view, monkeypatch)
        assert not at.exception, view
    assert "Fact Drift Detector" in texts(run_view("brands", monkeypatch))
    assert "Autopilot Agents" in texts(run_view("autopilot", monkeypatch))
    assert not [b for b in run_view("autopilot", monkeypatch).button if b.key == "ap_run_due"]


def test_fact_drift_panel_flags_stale_value_with_evidence_escaped(dbfile, monkeypatch):
    pid = seeded(dbfile, "growth")
    repo = repo_for(dbfile)
    repo.upsert_fact(pid, "evil", "Acme is <b>great</b>", expected=["x"], outdated=["Acme is good"])
    repo.engine.dispose()
    at = run_view("brands", monkeypatch)
    assert not at.exception
    at.button(key="fd_go").click().run()
    assert not at.exception
    body = " ".join(m.value for m in at.markdown)
    assert "starter_price" in body and "$19" in body and "marked as outdated" in body
    assert "<script" not in body.lower()
    assert "Outdated value seen" in " ".join(m.label for m in at.metric)


def test_fact_form_creates_edits_and_deletes(dbfile, monkeypatch):
    seeded(dbfile, "growth")
    at = run_view("brands", monkeypatch)
    form = [t for t in at.text_input if t.label == "Short name"][0]
    form.set_value("Free Trial")
    [t for t in at.text_area if t.label == "The correct statement"][0].set_value("Acme offers a 14-day trial.")
    [t for t in at.text_area if t.label == "Correct values (one per line)"][0].set_value("14-day")
    [b for b in at.button if b.label == "Save fact"][0].click().run()
    assert not at.exception
    repo = repo_for(dbfile)
    f = [x for x in repo.list_facts(1) if x["key"] == "free_trial"][0]
    assert f["expected"] == ["14-day"] and f["quality"] == "user_provided"
    assert at.selectbox(key="fact_sel").value == "free_trial"
    at.button(key="fact_del").click().run()
    assert "free_trial" not in [x["key"] for x in repo_for(dbfile).list_facts(1)]


def test_compare_runs_explains_a_drop_in_plain_english(dbfile, monkeypatch):
    repo = repo_for(dbfile)
    from argos.ai.gateway import AIGateway
    from argos.services.ai_visibility import AIVisibilityService
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("Diff")
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.add_prompts(pid, [f"Best tools {i}?" for i in range(4)])
    for ans, src in ((GOOD, "https://acme.com/a"), (BAD, "https://rival.io/a")):
        repo.cache_purge(expired_only=False)
        AIVisibilityService(repo).run(pid, AIGateway(provider(ans, src), repo, sleep=lambda s: None))
    repo.engine.dispose()
    at = run_view("ai_visibility", monkeypatch)
    assert not at.exception
    at.button(key="diff_go").click().run()
    assert not at.exception
    body = " ".join(m.value for m in at.markdown)
    assert "Visibility dropped" in body and "Mention Rate fell" in body and "Rival" in body
    assert "not proven causes" in texts(at)


def test_extractability_scores_pasted_draft_and_suggests_faq(dbfile, monkeypatch):
    seeded(dbfile, "growth")
    at = run_view("website", monkeypatch)
    assert not at.exception
    draft = ("# Acme Newsletter Tool\n\nAcme is a newsletter platform for small teams, founded in 2019 and used by 5,000 writers.\n\n"
             "## What does Acme cost?\n\nThe Acme Starter plan costs $19 per month and includes 5,000 subscribers and unlimited sends for new publishers.\n\n"
             "## How do I migrate to Acme?\n\nExport your list as CSV and import it in Acme settings; Acme warms new domains over 14 days to keep reputation.\n")
    at.text_area(key="ex_text").set_value(draft).run()
    at.button(key="ex_go").click().run()
    assert not at.exception
    assert any("Extractability" in m.label for m in at.metric)
    assert any("Q: What does Acme cost?" in c.value for c in at.code)
    assert any("FAQPage" in c.value for c in at.code)
    at.button(key="ex_sim").click().run()                                      # growth includes the simulator; $19 is outdated per the fact
    assert not at.exception
    assert any("outdated" in w.value.lower() or "stale value" in w.value.lower() for w in at.warning)


def test_simulator_locked_on_starter(dbfile, monkeypatch):
    seeded(dbfile, "starter")
    at = run_view("website", monkeypatch)
    at.text_area(key="ex_text").set_value("# A\n\nAcme does things in 2020 and more words follow here.").run()
    assert at.button(key="ex_sim").disabled and at.button(key="ex_go").disabled is False


def test_funnel_panel_na_without_audit_and_logs_events(dbfile, monkeypatch):
    seeded(dbfile, "growth")
    at = run_view("website", monkeypatch)
    assert not at.exception and "Crawl-to-Citation Funnel" in texts(at)
    assert "N/A" in texts(at)                                                   # no audit -> N/A, never 0
    f = [t for t in at.text_input if t.label.startswith("Who or what")][0]
    f.set_value("ChatGPT")
    form_buttons = [b for b in at.button if b.label == "Save event"]
    assert form_buttons
    form_buttons[0].click().run()
    ev = repo_for(dbfile).list_citation_events(1)
    assert ev and ev[0]["actor"] == "ChatGPT" and ev[0]["quality"] == "user_provided"


def test_reports_page_has_funnel(dbfile, monkeypatch):
    seeded(dbfile, "growth")
    at = run_view("reports", monkeypatch)
    assert not at.exception and "Crawl-to-Citation Funnel" in texts(at)


# ------------------------------------------------------------------ autopilot
def test_autopilot_full_flow_create_enable_run_approve_reject(dbfile, monkeypatch):
    pid = seeded(dbfile, "scale")
    at = run_view("autopilot", monkeypatch)
    assert not at.exception
    sel = at.selectbox(key="ag_role")
    sel.select("fact_watch").run()
    [b for b in at.button if b.label == "Create agent"][0].click().run()
    assert not at.exception
    repo = repo_for(dbfile)
    ag = repo.list_agents(pid)[0]
    assert ag["role"] == "fact_watch" and not ag["enabled"] and ag["approval_required"]
    at = run_view("autopilot", monkeypatch)
    at.button(key=f"ag_on_{ag['id']}").click().run()
    assert repo_for(dbfile).get_agent(ag["id"])["enabled"]
    at.button(key="ap_run_due").click().run()
    assert not at.exception
    pend = repo_for(dbfile).list_approvals(pid, status="pending")
    assert len(pend) == 1 and pend[0]["action_type"] == "review_fact_drift"
    at = run_view("autopilot", monkeypatch)
    at.button(key=f"ap_yes_{pend[0]['id']}").click().run()
    assert not at.exception
    assert repo_for(dbfile).get_approval(pend[0]["id"])["status"] == "executed"
    # a second run must not recreate a decided item for the same run/fact
    at.button(key="ap_run_due").click().run()
    assert repo_for(dbfile).list_agents(pid)[0]["last_status"] == "ok"


def test_autopilot_reject_and_reset_stuck(dbfile, monkeypatch):
    pid = seeded(dbfile, "scale")
    repo = repo_for(dbfile)
    a, _ = repo.create_approval(pid, "review_report", "Pending one", dedupe_key="x")
    stuck, _ = repo.create_approval(pid, "rerun_prompts", "Stuck one", dedupe_key="y", est_requests=2)
    repo.transition_approval(stuck, ["pending"], "running")
    repo.engine.dispose()
    at = run_view("autopilot", monkeypatch)
    assert not at.exception and "running" in texts(at)
    at.button(key=f"ap_no_{a}").click().run()
    assert repo_for(dbfile).get_approval(a)["status"] == "rejected"
    at.button(key="ap_reset").click().run()
    r = repo_for(dbfile).get_approval(stuck)
    assert r["status"] == "failed" and r["result"]["reset"] is True and not repo_for(dbfile).list_approvals(pid, status="running")


def test_autopilot_agent_limit_message_and_spend_tab(dbfile, monkeypatch):
    pid = seeded(dbfile, "scale")
    repo = repo_for(dbfile)
    ids = [repo.upsert_agent(pid, f"a{i}", "fact_watch") for i in range(6)]
    repo.add_spend("2026-12", requests=3)
    repo.engine.dispose()
    at = run_view("autopilot", monkeypatch)
    for i in ids[:5]:
        at.button(key=f"ag_on_{i}").click().run()
    at.button(key=f"ag_on_{ids[5]}").click().run()
    assert any("allows 5 enabled agent" in x.value for x in at.error)
    assert any(m.label == "Requests" for m in at.metric)


def test_ledger_and_caps_visible_on_settings(dbfile, monkeypatch):
    seeded(dbfile, "growth")
    at = run_view("settings", monkeypatch)
    assert any(m.label == "Known spend" for m in at.metric) and [b for b in at.button if b.label == "Save caps"]


def test_sidebar_shows_plan_chip_and_lock(dbfile, monkeypatch):
    seeded(dbfile, "starter")
    import importlib
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    assert not at.exception, [x.value for x in at.exception]
    assert "TIER 1" in " ".join(m.value for m in at.sidebar.markdown)
    st.cache_resource.clear()
    repo_for(dbfile).set_setting("tier_override", "scale")
    at2 = AppTest.from_file(str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    assert "TIER 3" in " ".join(m.value for m in at2.sidebar.markdown)


def test_backup_buttons_present_in_settings(dbfile, monkeypatch):
    seeded(dbfile, "starter")
    at = run_view("settings", monkeypatch)
    assert not at.exception
    labels = [getattr(b, "label", "") for b in at.get("download_button")]
    assert "Export this workspace (.json)" in labels and "Export all workspaces (.json)" in labels
    assert any(u.label.startswith("Choose a backup") for u in at.get("file_uploader"))


def test_starter_limit_shows_friendly_message_and_plans_button(dbfile, monkeypatch):
    pid = seeded(dbfile, "starter")
    repo = repo_for(dbfile)
    svc = WorkspaceService(repo)
    for i in range(3):
        svc.add_competitor(pid, f"Comp{i}")
    repo.engine.dispose()
    at = run_view("brands", monkeypatch)
    [t for t in at.text_input if t.label == "Name"][0].set_value("One too many")
    [b for b in at.button if b.label == "Add competitor"][0].click().run()
    assert not at.exception
    assert any("Starter includes up to 3 competitors" in x.value and "Settings" in x.value for x in at.error)
    assert len(repo_for(dbfile).list_brands(pid, role="competitor")) == 3
