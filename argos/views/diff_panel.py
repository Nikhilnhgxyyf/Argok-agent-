"""Score Drop Diff: pick Run A and Run B, get a plain-English account of what moved and what changed alongside it."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components import gate
from ..components.ui import card_title, e, empty, md, table
from ..config import FEATURE_SCORE_DROP_DIFF
from ..engines import score_diff as sd
from ..services import dashboard as dash
from ..services.diagnostics import ScoreDropService

VERDICT = {"likely_change": "Likely real", "within_noise": "Within noise", "unknown_noise": "Noise unknown", "unavailable": "N/A"}
KIND = {"lost": "Dropped out", "shifted_down": "Fell", "gained": "Appeared", "shifted_up": "Rose"}


def render(ws: dict) -> None:
    if not gate.require(FEATURE_SCORE_DROP_DIFF, key="diff"):
        return
    repo, pid = ac.get_context().repo, ws["id"]
    svc = ScoreDropService(repo)
    runs = svc.scored_runs(pid)
    with st.container(key="card_diff"):
        card_title("Why did my score change?", "Compares two stored runs. No AI call.")
        if len(runs) < 2:
            empty("Need two runs", "Run a measurement at least twice (same provider and model) to compare.")
            return
        label = lambda i: next(f"#{r['id']} · {r['provider']}/{r['model']} · {dash.fmt_when(r['started_at'])}" for r in runs if r["id"] == i)  # noqa: E731
        ids = [r["id"] for r in runs]
        newest = runs[0]
        prev = next((r for r in runs[1:] if (r["provider"], r["model"]) == (newest["provider"], newest["model"])), runs[1])
        a, b = st.columns(2)
        run_a = a.selectbox("Run A (before)", ids, index=ids.index(prev["id"]), format_func=label, key="diff_a")
        run_b = b.selectbox("Run B (after)", ids, index=0, format_func=label, key="diff_b")
        if run_a == run_b:
            st.warning("Pick two different runs.")
            return
        if st.button("Explain the change", type="primary", key="diff_go"):
            st.session_state["diff_res"] = (pid, run_a, run_b, svc.diff(pid, run_a, run_b))
        res = st.session_state.get("diff_res")
        if res and res[0] == pid and (res[1], res[2]) == (run_a, run_b):
            _show(res[3])
        elif res and res[0] == pid:
            st.caption("Selection changed. Press Explain the change to refresh.")


def _show(rep: sd.DiffReport) -> None:
    head = {"drop": "Visibility dropped", "gain": "Visibility improved", "flat": "No change", "within_noise": "Change is within normal variation",
            "unknown": "No comparable scores"}[rep.direction]
    st.markdown(f"#### {head}")
    for line in sd.explain(rep):
        st.markdown(md(line))
    rows = [[e(sd.METRIC_LABELS.get(m.key, m.key)), e(sd._fmt(m.old, m.unit)), e(sd._fmt(m.new, m.unit)),
             e("N/A" if m.delta is None else (f"{m.delta * 100:+.0f} pts" if m.unit == "rate" else f"{m.delta:+.1f}")), e(VERDICT.get(m.verdict, m.verdict))] for m in rep.metrics]
    if rows:
        table(["Metric", "Run A", "Run B", "Change", "Verdict"], rows, raw_cols=(0, 1, 2, 3, 4))
    if rep.prompt_changes:
        st.markdown("**Prompts that moved**")
        table(["Prompt", "Change", "A", "B", "Competitors in B"],
              [[e(c.prompt[:90]), e(KIND[c.kind]), f"{c.old_rate:.0%}", f"{c.new_rate:.0%}", e(", ".join(c.competitors_now) or "—")] for c in rep.prompt_changes[:40]],
              raw_cols=(0, 1, 2, 3, 4))
    cols = st.columns(2)
    if rep.new_source_domains or rep.lost_source_domains:
        cols[0].markdown("**Sources**")
        cols[0].caption(md("New: " + (", ".join(rep.new_source_domains[:10]) or "none") + " · Gone: " + (", ".join(rep.lost_source_domains[:10]) or "none")))
    cols[1].caption(f"Answers OK: {rep.ok[0]} → {rep.ok[1]} · errors {rep.errors[0]} → {rep.errors[1]}")
    st.caption(rep.note)
