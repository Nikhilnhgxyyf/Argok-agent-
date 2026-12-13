"""Competitor Intelligence: evidence from stored responses only (no authority metrics, no invented data)."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components.ui import avatar, card_title, e, empty, html_block, page_head, table
from ..engines import competitor_analysis as ca
from ..services import dashboard as dash
from ..services.ai_visibility import AIVisibilityService
from ..services.workspace import WorkspaceService
from .common import current_workspace, require_brand

STATUS_TEXT = {"gap": "Competitor only", "behind": "Competitor ahead", "shared": "Shared", "owned": "You only", "absent": "No one mentioned"}


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    pid = ws["id"]
    require_brand(ws)
    page_head("Competitor Intelligence", workspace=ws["name"], sub="Derived from stored AI answers. DR, backlinks, referring domains and similar authority metrics are not available and are not shown.")
    sources = dash.list_sources(repo, pid)
    if not sources:
        empty("No AI responses yet", "Run an AI Visibility measurement first; competitor evidence comes from the answers it stores.")
        return
    labels = {s["key"]: s["label"] for s in sources}
    key = st.selectbox("Source", list(labels), format_func=labels.get, key="ci_source")
    src = next(s for s in sources if s["key"] == key)
    svc, ws_svc = AIVisibilityService(repo), WorkspaceService(repo)
    es = ws_svc.entity_set(pid)
    recs, excluded = svc.records_for_run(pid, src["run_id"])
    responses = repo.list_responses(src["run_id"], only_ok=True)
    mentions = repo.list_mentions([r["id"] for r in responses])
    items = ca.analysed_from_db(responses, mentions, recs)
    st.caption(f"{len(items)} responses analysed from {src['label']} · measured {dash.fmt_when(src['measured_at'])}"
               + (f" · {excluded} excluded (prompts naming your brand)" if excluded else ""))

    with st.container(key="card_pv"):
        card_title("Prompt-level visibility", "Where competitors appear and you do not")
        pv = ca.prompt_visibility(items, es.target.id, es.competitor_ids)
        if not pv:
            empty("No prompt data", "")
        else:
            names = es.names
            rows = []
            for p in pv:
                comp = ", ".join(f"{names.get(cid, cid)} ({n})" for cid, n in p.competitor_mentions.items() if n) or "—"
                rows.append([e(p.prompt), e(STATUS_TEXT.get(p.status, p.status)), f"{p.target_mentions}/{p.n}", e(comp)])
            table(["Prompt", "Status", "You mentioned", "Competitor mentions"], rows, raw_cols=(0, 1, 3))

    with st.container(key="card_evidence"):
        card_title("Competitor evidence", "Sentences where a competitor is mentioned and you are not")
        if not es.competitor_ids:
            empty("No competitors", "Add competitors in Brand Inventory.")
        for cid in es.competitor_ids:
            ev = ca.competitor_evidence(items, cid, es.target.id)
            with st.expander(f"{es.names[cid]} — {len(ev)} example(s)"):
                if not ev:
                    st.caption("No responses where this competitor appeared without you.")
                for x in ev:
                    html_block(f'<blockquote style="border-left:3px solid #7c5cf0;margin:.4rem 0;padding:.2rem .8rem;color:#d4d0ea">{e(x["sentence"])}</blockquote>')
                    html_block(f'<div class="card-foot">Prompt: {e(x["prompt"])} · {"recommended" if x["recommended"] else "mentioned"} · {e(x["platform"])}</div>')

    l, r = st.columns(2)
    with l, st.container(key="card_sources"):
        card_title("Cited domains", "Only for providers that return sources")
        sd = ca.source_domains(items)
        if not sd:
            empty("No citation data", "This provider returned no source links, so citations cannot be measured.")
        else:
            table(["Domain", "Responses", "Share"], [[e(x["domain"]), str(x["responses"]), f"{x['share'] * 100:.0f}%"] for x in sd[:12]], raw_cols=(0,))
    with r, st.container(key="card_discover"):
        card_title("Brands models mention that you don't track", "Heuristic candidates — verify before adding")
        cand = ca.discover_entities(items, [b.name for b in es.entities])
        if not cand:
            empty("No candidates", "")
        else:
            table(["Candidate", "Responses"], [[e(c.get("name", "")), str(c.get("responses", ""))] for c in cand], raw_cols=(0,))
