"""Ground-truth facts and the Fact Drift check (Brand Inventory -> Ground-truth facts)."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components import gate
from ..components.ui import md, card_title, e, empty, sev_pill, table
from ..config import FEATURE_FACT_DRIFT
from ..engines import fact_drift as fd
from ..services import dashboard as dash
from ..services.diagnostics import FactDriftService

CATEGORIES = ["general", "pricing", "product", "company", "location", "people", "other"]
NEW = "➕ New fact"


def _lines(text: str) -> list[str]:
    return [x.strip() for x in (text or "").replace(",", "\n").splitlines() if x.strip()]


def render(ws: dict) -> None:
    if not gate.require(FEATURE_FACT_DRIFT, key="facts"):
        return
    repo, pid = ac.get_context().repo, ws["id"]
    facts = repo.list_facts(pid)
    by_key = {f["key"]: f for f in facts}

    if "_fact_next" in st.session_state:          # a widget's value can only be set before it is drawn
        st.session_state["fact_sel"] = st.session_state.pop("_fact_next")
    with st.container(key="card_facts"):
        card_title("Facts AI answers should get right", "You write the truth; ARGOS only compares text. Facts are User-provided.")
        sel = st.selectbox("Fact", [NEW] + list(by_key), key="fact_sel", label_visibility="collapsed")
        cur = by_key.get(sel)
        with st.form(f"fact_form_{sel}"):
            key = st.text_input("Short name", value=cur["key"] if cur else "", max_chars=80, disabled=bool(cur), placeholder="starter_price")
            claim = st.text_area("The correct statement", value=cur["claim"] if cur else "", height=80, max_chars=500,
                                 placeholder="The Starter plan costs $29 per month.")
            c1, c2, c3 = st.columns(3)
            cat = c1.selectbox("Category", CATEGORIES, index=CATEGORIES.index(cur["category"]) if cur and cur["category"] in CATEGORIES else 0)
            region = c2.text_input("Region (optional)", value=cur["region"] if cur else "", max_chars=16, placeholder="IN")
            lang = c3.text_input("Language (optional)", value=cur["language"] if cur else "", max_chars=16, placeholder="en")
            exp = st.text_area("Correct values (one per line)", value="\n".join(cur["expected"]) if cur else "", height=70, placeholder="$29")
            old = st.text_area("Outdated values to flag (one per line)", value="\n".join(cur["outdated"]) if cur else "", height=70, placeholder="$19")
            src = st.text_input("Source URL (optional)", value=cur["source_url"] if cur else "", max_chars=300)
            active = st.checkbox("Active", value=cur["active"] if cur else True)
            if st.form_submit_button("Save fact", type="primary"):
                try:
                    repo.upsert_fact(pid, (cur["key"] if cur else key).replace(" ", "_"), claim, category=cat, expected=_lines(exp), outdated=_lines(old),
                                     source_url=src, region=region, language=lang, active=active)
                    st.session_state["_fact_next"] = (cur["key"] if cur else key.strip().lower().replace(" ", "_")) if (cur or key.strip()) else NEW
                    st.rerun()
                except ValueError as ex:
                    st.error(md(ex))
        if cur and st.button("Delete this fact", key="fact_del"):
            repo.delete_fact(cur["id"])
            st.session_state["_fact_next"] = NEW
            st.rerun()
        if facts:
            table(["Fact", "Correct", "Outdated", "Scope", "Active"],
                  [[e(f["key"]), e(", ".join(f["expected"]) or "—"), e(", ".join(f["outdated"]) or "—"),
                    e(" / ".join(x for x in (f["region"], f["language"]) if x) or "all"), "yes" if f["active"] else "no"] for f in facts], raw_cols=(0, 1, 2, 3, 4))
        else:
            empty("No facts yet", "Add one above, e.g. your price or founding year.")

    with st.container(key="card_drift"):
        card_title("Check Fact Drift", "Compares stored AI answers with your facts. No AI call.")
        svc = FactDriftService(repo)
        runs = [r for r in repo.list_runs(pid, "ai", limit=30) if r["status"] in ("completed", "partial") and not (r.get("params") or {}).get("quick_test")]
        if not runs:
            empty("No answers to check", "Run a measurement or import answers first.")
            return
        rid = st.selectbox("Run", [r["id"] for r in runs], key="fd_run",
                           format_func=lambda i: next(f"#{r['id']} · {r['provider']}/{r['model']} · {dash.fmt_when(r['started_at'])}" for r in runs if r["id"] == i))
        a, b = st.columns(2)
        region = a.text_input("Only facts for region (optional)", key="fd_region", max_chars=16)
        lang = b.text_input("Only facts for language (optional)", key="fd_lang", max_chars=16)
        if st.button("Check Fact Drift", type="primary", key="fd_go", disabled=not facts):
            st.session_state["fd_result"] = (pid, rid, svc.check_run(pid, rid, region=region, language=lang))
        if not facts:
            st.caption("Add at least one fact first.")
        res = st.session_state.get("fd_result")
        if res and res[0] == pid:
            _show(res[1], res[2])


def _show(rid: int, rep: fd.DriftReport) -> None:
    c = rep.counts
    k = st.columns(4)
    k[0].metric("Outdated value seen", c.get(fd.STATUS_STALE, 0))
    k[1].metric("Possible conflict", c.get(fd.STATUS_CONFLICT, 0))
    k[2].metric("Consistent", c.get(fd.STATUS_OK, 0))
    k[3].metric("Not addressed", c.get(fd.STATUS_NONE, 0))
    st.caption(f"Run #{rid}: {rep.checked_facts} fact(s) × {rep.checked_responses} answer(s).")
    flagged = rep.flagged
    if not flagged:
        st.success("Nothing flagged in this run." if rep.checked_responses else "No usable answers in this run.")
    else:
        rows = [[sev_pill("error" if f.status == fd.STATUS_STALE else "warning"), e(f.fact_key), e(f.matched),
                 f'<div class="ev">“{e(f.evidence)}”</div><span class="sm">{e(f.platform_label or f.provider)} · {e(f.prompt_text[:80])}</span>',
                 e(f.message)] for f in flagged[:100]]
        table(["Level", "Fact", "Matched", "Evidence from the answer", "What it means"], rows, raw_cols=(0, 1, 2, 3, 4))
        if len(flagged) > 100:
            st.caption(f"Showing 100 of {len(flagged)}.")
    st.caption(rep.note)
