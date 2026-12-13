"""GEO Issues: evidence-based recommendations from AI visibility and the website audit, with a status lifecycle."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components.ui import card_title, e, empty, html_block, page_head, sev_pill
from .common import current_workspace

AREAS = {"ai_visibility": "AI visibility", "website": "Website", "competitor": "Competitor"}


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    pid = ws["id"]
    page_head("GEO Issues", workspace=ws["name"], sub="Every item links to measured evidence. Items disappear (become stale) when a newer run no longer shows the problem.")
    c1, c2 = st.columns([1, 1])
    area = c1.selectbox("Area", ["all", *AREAS], format_func=lambda a: "All areas" if a == "all" else AREAS[a], key="gi_area")
    status = c2.selectbox("Status", ["open", "done", "dismissed", "stale"], key="gi_status")
    rows = repo.list_recommendations(pid, statuses=(status,), area=None if area == "all" else area)
    if not rows:
        empty("Nothing here", "Run an AI visibility measurement or a website audit to generate recommendations." if status == "open" else "No items with this status.")
        return
    for r in rows:
        with st.container(key=f"card_issue_{r['id']}"):
            a, b = st.columns([8, 2])
            with a:
                html_block(f'{sev_pill(r["severity"])} &nbsp;<b>{e(r["title"])}</b> <span style="color:#8d89a8;font-size:.76rem">· {e(AREAS.get(r["area"], r["area"]))}</span>'
                           f'<div style="color:#c9c4e3;font-size:.84rem;margin-top:.3rem">{e(r["detail"])}</div>')
                if r["evidence"]:
                    with st.expander("Evidence"):
                        st.json(r["evidence"])
            with b:
                if status == "open":
                    if st.button("Mark done", key=f"gi_done_{r['id']}"):
                        repo.set_recommendation_status(r["id"], "done")
                        st.rerun()
                    if st.button("Dismiss", key=f"gi_dis_{r['id']}"):
                        repo.set_recommendation_status(r["id"], "dismissed")
                        st.rerun()
                elif status in ("done", "dismissed"):
                    if st.button("Reopen", key=f"gi_re_{r['id']}"):
                        repo.set_recommendation_status(r["id"], "open")
                        st.rerun()
