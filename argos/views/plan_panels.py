"""Panels shared by Settings -> Plan and the Autopilot page: monthly usage meters and the hard-cap form."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components.ui import card_title, e, table
from ..config import resolve_plan
from ..services.spend_guard import SpendGuard


def usage_meters() -> dict:
    plan = ac.plan()
    u = SpendGuard(ac.get_context().repo, plan).usage()
    c = st.columns(3)
    c[0].metric("Requests", f"{u['requests']} / {u['request_cap']}")
    c[1].metric("Runs", f"{u['runs']} / {u['run_cap']}")
    c[2].metric("Known spend", f"${u['cost_usd']:.2f} / ${u['spend_cap_usd']:.2f}")
    if u["request_cap"]:
        st.progress(min(1.0, u["requests"] / u["request_cap"]), text=f"{u['requests_remaining']} request(s) left this month ({u['period']} UTC)")
    if u["unknown_cost_requests"]:
        st.caption(f"{u['unknown_cost_requests']} request(s) had no known price (set GEMINI_PRICE_IN_PER_M / GEMINI_PRICE_OUT_PER_M); "
                   "they count toward the request cap only.")
    return u


def caps_card(prefix: str) -> None:
    plan = ac.plan()
    with st.container(key=f"card_caps_{prefix}"):
        card_title("Monthly AI caps", "Hard limits. You can only lower them below the tier maximum.")
        usage_meters()
        base = resolve_plan(plan.key)            # the tier's own maximum (before your lower caps)
        with st.form(f"caps_form_{prefix}"):
            a, b, d = st.columns(3)
            rq = a.number_input("Requests / month", 0, int(base.monthly_request_cap), int(plan.monthly_request_cap), 10)
            rn = b.number_input("Runs / month", 0, int(base.monthly_run_cap), int(plan.monthly_run_cap), 1)
            us = d.number_input("Known spend / month (USD)", 0.0, float(base.monthly_spend_cap_usd), float(plan.monthly_spend_cap_usd), 0.5)
            x, y = st.columns(2)
            save = x.form_submit_button("Save caps", type="primary")
            reset = y.form_submit_button("Reset to tier default")
        if save:
            ac.set_spend_caps(int(rq), int(rn), float(us))
            st.rerun()
        if reset:
            ac.set_spend_caps(None, None, None)
            st.rerun()


def ledger_table(limit: int = 15) -> None:
    from ..services.spend_guard import current_period
    rows = ac.get_context().repo.list_spend(current_period(), limit)
    if not rows:
        st.caption("No spend recorded this month.")
        return
    table(["When (UTC)", "Kind", "Provider / model", "Requests", "Cost", "Note"],
          [[e(r["created_at"][:16].replace("T", " ")), e(r["kind"]), e(f"{r['provider']} {r['model']}".strip() or "—"), str(r["requests"]),
            "N/A" if r["cost_usd"] is None else f"${r['cost_usd']:.4f}", e(r["note"])] for r in rows], raw_cols=(0, 1, 2, 3, 4, 5))
