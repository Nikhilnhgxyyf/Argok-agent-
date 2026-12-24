"""Opportunities: concrete gaps found in stored AI answers. Optional AI-written content brief is labelled as a draft."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..ai.base import AIError
from ..components.ui import md, card_title, e, empty, html_block, page_head, table
from ..engines import competitor_analysis as ca
from ..services import dashboard as dash
from ..services.ai_helpers import content_brief
from ..services.ai_visibility import AIVisibilityService
from ..services.workspace import WorkspaceService
from ..services.spend_guard import SpendGuard, manual_allowance, record_manual
from .common import current_workspace, require_brand


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    pid = ws["id"]
    brand = require_brand(ws)
    page_head("Opportunities", workspace=ws["name"], sub="Where competitors appear and you do not.")
    sources = dash.list_sources(repo, pid)
    if not sources:
        empty("No AI responses yet", "Opportunities are derived from stored answers. Run or import a measurement first.")
        return
    labels = {s["key"]: s["label"] for s in sources}
    key = st.selectbox("Source", list(labels), format_func=labels.get, key="op_source")
    src = next(s for s in sources if s["key"] == key)
    es = WorkspaceService(repo).entity_set(pid)
    recs, _ = AIVisibilityService(repo).records_for_run(pid, src["run_id"])
    responses = repo.list_responses(src["run_id"], only_ok=True)
    items = ca.analysed_from_db(responses, repo.list_mentions([r["id"] for r in responses]), recs)

    with st.container(key="card_gaps"):
        card_title("Prompt gaps", "Prompts where a competitor is mentioned and you are not")
        pv = [p for p in ca.prompt_visibility(items, es.target.id, es.competitor_ids) if p.status in ("gap", "behind")]
        if not pv:
            empty("No gaps in this sample", "Either you are mentioned wherever competitors are, or too few responses were analysed.")
        else:
            table(["Prompt", "Status", "You", "Competitors who appeared"],
                  [[e(p.prompt), e(p.status), f"{p.target_mentions}/{p.n}", e(", ".join(f"{es.names.get(c, c)} ({n})" for c, n in p.competitor_mentions.items() if n))] for p in pv],
                  raw_cols=(0, 1, 2, 3))
    l, r = st.columns(2)
    with l, st.container(key="card_missing"):
        card_title("Brand information coverage", "Share of answers mentioning you that also mention each topic you entered")
        cov = ca.keyword_coverage(items, es.target.id, repo.list_keywords(pid))
        if not cov:
            empty("No topics", "Add topics in Brand Inventory.")
        else:
            table(["Topic", "Coverage", "Basis"], [[e(m.label), m.display(), f"{m.successes}/{m.n}" if m.available else "n/a"] for m in cov], raw_cols=(0, 1, 2))
            st.caption("0% means answers never associate your brand with that topic in this sample (missing brand information).")
    with r, st.container(key="card_srcgap"):
        card_title("Source gap", "Domains cited when your domain was not")
        gap = ca.source_gap(items, brand["domain"], {c: d for c, d in es.domains.items() if c in es.competitor_ids})
        if not gap:
            empty("No citation data", "Needs a provider that returns source links.")
        else:
            table(["Domain", "Responses", "Competitor"], [[e(g["domain"]), str(g["responses"]), e(es.names.get(g["competitor_id"], "—") if g["competitor_id"] else "—")] for g in gap], raw_cols=(0, 1, 2))

    with st.container(key="card_brief"):
        card_title("Content brief (optional AI draft)", "Uses your configured provider; the brief is a draft to review, never a measurement")
        gaps = [p for p in pv]
        provs = {n: p for n, p in ac.get_providers().items() if p.available}
        if not gaps or not provs:
            st.caption("Needs at least one prompt gap and an available provider (Ollama or Gemini).")
            return
        q = st.selectbox("Question", [g.prompt for g in gaps], key="brief_q")
        pname = st.selectbox("Provider", list(provs), format_func=lambda n: provs[n].label, key="brief_p")
        if st.button("Draft brief", key="brief_go"):
            ev = []
            for cid in es.competitor_ids:
                ev += [x["sentence"] for x in ca.competitor_evidence(items, cid, es.target.id) if x["prompt"] == q]
            guard = SpendGuard(ac.get_context().repo, ac.plan())
            allowed, why = manual_allowance(guard, 1)
            if not allowed:
                st.error(why)
                return
            try:
                res = content_brief(ac.make_gateway(pname), brand["name"], q, ev)
                record_manual(guard, requests=1 if res.source == "live" else 0, cost_usd=res.result.cost_usd, provider=provs[pname].label,
                              model=provs[pname].model, project_id=ws["id"], note="content brief")
                st.markdown("**AI-generated draft — verify every claim before use**")
                st.text(res.result.text)
            except (AIError, RuntimeError) as ex:
                st.error(md(ex))
