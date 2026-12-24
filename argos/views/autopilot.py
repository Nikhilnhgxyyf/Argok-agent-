"""Autopilot Agents (Tier 3): scheduled roles that *propose* work, a hard-capped AI budget, and a human approval queue.

Streamlit has no background scheduler: agents run only when you press Run Due Agents Now (or an external job opens the app).
Nothing paid or content-changing happens without an Approve.
"""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components import gate
from ..components.ui import md, card_title, e, empty, html_block, page_head, table
from ..config import FEATURE_AUTOPILOT, FeatureLocked
from ..services import dashboard as dash
from ..services.agents import ROLES, AgentError
from . import plan_panels
from .common import current_workspace

INTERVALS = {6: "Every 6 hours", 12: "Every 12 hours", 24: "Daily", 48: "Every 2 days", 168: "Weekly"}
STATUS_PILL = {"pending": "q-estimated", "approved": "q-user_provided", "executed": "q-measured", "failed": "sev-error", "rejected": "q-unavailable", "running": "sev-warning"}


def render() -> None:
    ws = current_workspace()
    page_head("Autopilot Agents", workspace=ws["name"], sub="Agents propose. You approve. Hard monthly caps apply.")
    if not gate.require(FEATURE_AUTOPILOT, key="autopilot"):
        return
    runner = ac.agent_runner()
    pid = ws["id"]
    msg = st.session_state.pop("ap_msg", None)
    if msg:
        (st.warning if msg[0] == "warn" else st.success)(md(msg[1]))

    with st.container(key="card_ap_actions"):
        c1, c2 = st.columns(2)
        if c1.button("Run Due Agents Now", type="primary", key="ap_run_due", width="stretch"):
            reps = runner.run_due()
            st.session_state["ap_msg"] = ("ok", "No agents are due." if not reps else " · ".join(f"{r.name}: {r.status} ({r.message or 'nothing to report'})" for r in reps))
            st.rerun()
        stuck = [a for a in ac.get_context().repo.list_approvals(pid, status="running")]
        if c2.button(f"Reset stuck actions ({len(stuck)})", key="ap_reset", width="stretch", disabled=not stuck,
                     help="Moves actions stuck in 'running' (for example after the app restarted) to 'failed'. Nothing is re-run."):
            n = runner.reset_stuck(pid)
            st.session_state["ap_msg"] = ("ok", f"Reset {n} action(s). Check the result, then re-approve if you still want it.")
            st.rerun()
        st.caption("No background scheduler on Streamlit: agents run when you press the button (or an external job opens this app). Nothing runs while the app is closed.")

    pending_n = len(ac.get_context().repo.list_approvals(pid, status="pending"))
    t1, t2, t3 = st.tabs([f"Approvals ({pending_n})", "Agents", "Spend & caps"])
    with t1:
        _approvals(runner, pid)
    with t2:
        _agents(runner, pid)
    with t3:
        plan_panels.caps_card("ap")
        with st.container(key="card_ledger"):
            card_title("This month's ledger", "Every provider request an agent made")
            plan_panels.ledger_table()


# ------------------------------------------------------------------------------------------------ approvals
def _decide(runner, aid: int, approve: bool) -> None:
    try:
        if not approve:
            ok = runner.reject(aid)
            st.session_state["ap_msg"] = ("ok", "Rejected." if ok else "That item was already decided.")
            return
        if not runner.approve(aid):
            st.session_state["ap_msg"] = ("warn", "That item was already decided.")
            return
        out = runner.execute(aid)
        st.session_state["ap_msg"] = (("ok" if out.status in ("executed", "approved") else "warn"), out.message)
    except FeatureLocked as ex:
        st.session_state["ap_msg"] = ("warn", str(ex))


def _run_approved(runner, aid: int) -> None:
    out = runner.execute(aid)
    st.session_state["ap_msg"] = (("ok" if out.status == "executed" else "warn"), out.message)


def _details(a: dict) -> None:
    p, t = a["payload"], a["action_type"]
    if t == "review_fact_drift":
        for f in p.get("findings", [])[:5]:
            st.text(f"{f['status'].replace('_', ' ')}: “{f['evidence']}”")
    elif t == "review_score_drop":
        st.text(f"{p.get('metric', '')}: {p.get('old')} → {p.get('new')} ({p.get('verdict', '')})")
        for d in p.get("drivers", []):
            st.text("• " + d["text"])
    elif t == "review_competitor_move":
        if p.get("appeared"):
            st.text("Appeared: " + ", ".join(p["appeared"]))
        if p.get("on_lost_prompts"):
            st.text("On prompts you lost: " + ", ".join(p["on_lost_prompts"]))
    elif t == "review_report":
        st.download_button("Download report (.md)", p.get("markdown", ""), file_name=f"argos-report-{a['id']}.md", mime="text/markdown", key=f"appr_dl_{a['id']}")
    elif t == "rerun_prompts":
        st.text(f"{len(p.get('prompt_ids', []))} prompt(s) × {p.get('samples_per_prompt', 1)} sample(s), grounding {'on' if p.get('grounding') else 'off'}")
        if p.get("clipped_from_requests"):
            st.caption(f"Clipped from {p['clipped_from_requests']} to fit the agent's per-run limit.")


def _approvals(runner, pid: int) -> None:
    repo = ac.get_context().repo
    pend = repo.list_approvals(pid, status="pending")
    if not pend:
        empty("Nothing waiting", "Enable an agent and press Run Due Agents Now. Items that need your sign-off appear here.")
    for a in pend:
        with st.container(key=f"appr_{a['id']}"):
            cost = "unknown cost" if a["est_cost_usd"] is None else f"≈ ${a['est_cost_usd']:.2f}"
            html_block(f'<div><b>{e(a["title"])}</b><br><span style="color:var(--muted);font-size:.76rem">{e(a["action_type"].replace("_", " "))} · '
                       f'{a["est_requests"]} request(s) · {cost} · {e(dash.fmt_when(a["created_at"]))}</span></div>')
            with st.expander("Details"):
                _details(a)
            b1, b2 = st.columns(2)
            b1.button("Approve", key=f"ap_yes_{a['id']}", type="primary", width="stretch", on_click=_decide, args=(runner, a["id"], True))
            b2.button("Reject", key=f"ap_no_{a['id']}", width="stretch", on_click=_decide, args=(runner, a["id"], False))
    ready = repo.list_approvals(pid, status="approved")
    if ready:
        st.markdown("**Approved, not run yet**")
        for a in ready:
            with st.container(key=f"appr_{a['id']}"):
                st.text(a["title"])
                st.button("Run now", key=f"ap_run_{a['id']}", width="stretch", on_click=_run_approved, args=(runner, a["id"]))
    running = repo.list_approvals(pid, status="running")
    if running:
        st.warning(f"{len(running)} action(s) show as running. If the app restarted, use Reset stuck actions above.")
    hist = [a for a in repo.list_approvals(pid, limit=40) if a["status"] in ("executed", "rejected", "failed")][:15]
    if hist:
        st.markdown("**Recent**")
        table(["When", "Item", "Status", "Detail"], [[e(dash.fmt_when(a["decided_at"] or a["created_at"])), e(a["title"][:70]),
                                                       f'<span class="pill {STATUS_PILL.get(a["status"], "flat")}">{e(a["status"])}</span>',
                                                       e(str(a["result"].get("error") or (f"{a['result'].get('requests_used', 0)} request(s)" if a["result"].get("requests_used") else "")))] for a in hist],
              raw_cols=(0, 1, 2, 3))


# ------------------------------------------------------------------------------------------------ agents
def _agents(runner, pid: int) -> None:
    repo = ac.get_context().repo
    plan = ac.plan()
    agents = repo.list_agents(pid)
    with st.container(key="card_ap_agents"):
        card_title("Scheduled agents", f"{sum(1 for a in agents if a['enabled'])} of {plan.max_agents} enabled")
        if not agents:
            empty("No agents yet", "Create one below. Agents start switched off.")
        for a in agents:
            label = ROLES.get(a["role"], (a["role"],))[0]
            with st.container(key=f"appr_ag_{a['id']}"):
                html_block(f'<div><b>{e(a["name"])}</b> <span style="color:var(--muted);font-size:.76rem">· {e(label)} · {e(INTERVALS.get(a["interval_hours"], str(a["interval_hours"]) + " h"))} · '
                           f'{"asks first" if a["approval_required"] else "may auto-run"} · {a["max_requests_per_run"]} req/run</span></div>'
                           f'<div style="color:var(--muted);font-size:.74rem">Last: {e(a["last_status"] or "never")} {e(dash.fmt_when(a["last_run_at"]) if a["last_run_at"] else "")} {e(a["last_message"][:100])}</div>')
                c1, c2, c3 = st.columns(3)
                if a["enabled"]:
                    if c1.button("Disable", key=f"ag_off_{a['id']}", width="stretch"):
                        runner.disable(a["id"])
                        st.rerun()
                elif c1.button("Enable", key=f"ag_on_{a['id']}", width="stretch", type="primary"):
                    try:
                        runner.enable(a["id"])
                        st.rerun()
                    except (AgentError, FeatureLocked) as ex:
                        st.error(md(ex))
                if c2.button("Run now", key=f"ag_run_{a['id']}", width="stretch"):
                    r = runner.run_agent(a["id"])
                    st.session_state["ap_msg"] = ("ok" if r.status in ("ok", "noop") else "warn", f"{r.name}: {r.status}. {r.message or '; '.join(r.blocked)}")
                    st.rerun()
                if c3.button("Delete", key=f"ag_del_{a['id']}", width="stretch"):
                    runner.repo.delete_agent(a["id"])
                    st.rerun()
    with st.container(key="card_ap_new"):
        card_title("New agent")
        role = st.selectbox("Role", list(ROLES), format_func=lambda k: ROLES[k][0], key="ag_role")
        st.caption(ROLES[role][1])
        with st.form("ag_new"):
            name = st.text_input("Name", value=ROLES[role][0], max_chars=80)
            interval = st.selectbox("How often", list(INTERVALS), index=2, format_func=lambda h: INTERVALS[h])
            ask = st.toggle("Ask me before it acts", value=True, help="Actions that use AI requests or change content always wait for approval when this is on.")
            maxreq = st.number_input("Max requests per run", 0, 500, 20, 5)
            samples, ground = 1, False
            if role == "prompt_refresh":
                samples = st.number_input("Samples per prompt", 1, 5, 1)
                ground = st.toggle("Use search grounding", value=False)
            if st.form_submit_button("Create agent", type="primary"):
                try:
                    runner.create_agent(pid, name, role, interval_hours=int(interval), approval_required=bool(ask), max_requests_per_run=int(maxreq),
                                        params={"samples_per_prompt": int(samples), "grounding": bool(ground)} if role == "prompt_refresh" else {})
                    st.rerun()
                except (AgentError, FeatureLocked, ValueError) as ex:
                    st.error(md(ex))
