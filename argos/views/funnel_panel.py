"""Crawl-to-Citation Funnel table (used in Website Intelligence and Reports)."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components import gate
from ..components.ui import card_title, e, empty, quality_pill, table
from ..config import FEATURE_CRAWL_TO_CITATION
from ..engines.funnel import EVENT_LABELS, EVENT_TYPES
from ..services.funnel import FunnelService

EVENT_FORM_TYPES = ["referral", "citation", "bot_access", "crawl"]


def render(ws: dict, *, key_prefix: str) -> None:
    if not gate.require(FEATURE_CRAWL_TO_CITATION, key=f"funnel_{key_prefix}"):
        return
    repo, pid = ac.get_context().repo, ws["id"]
    svc = FunnelService(repo)
    with st.container(key=f"card_funnel_{key_prefix}"):
        card_title("Crawl-to-Citation Funnel", "robots.txt access → crawled pages → cited pages → tracked events")
        rep = svc.build(pid)
        rows = []
        for s in rep.stages:
            count = "N/A" if s.count is None else (f"{s.count} of {s.of}" if s.of else str(s.count))
            rate = "—" if s.rate is None else f"{s.rate:.0%}"
            rows.append([e(s.label), e(count), e(rate), quality_pill(s.quality), e(s.note)])
        table(["Stage", "Count", "Rate", "Source", "Note"], rows, raw_cols=(0, 1, 2, 3, 4))
        st.caption(rep.note)
        if rep.bots:
            with st.expander("Per-bot robots.txt access"):
                table(["Bot", "Vendor", "Purpose", "robots.txt"], [[e(b["token"]), e(b["vendor"]), e(b["purpose"]), e(b["state"])] for b in rep.bots],
                      raw_cols=(0, 1, 2, 3))
        if rep.cited_pages:
            with st.expander(f"Cited pages of your domain ({len(rep.cited_pages)})"):
                table(["URL", "In crawled sample"], [[e(c["url"][:100]), "yes" if c["crawled"] else "no"] for c in rep.cited_pages[:100]], raw_cols=(0, 1))
        a, b = st.columns(2)
        if a.button("Record latest audit as events", key=f"fn_rec_{key_prefix}", help="Stores the robots.txt decisions of the latest audit as measured bot-access events (once per audit)."):
            n = svc.record_latest_audit(pid)
            st.success(f"Recorded {n} event(s)." if n else "Nothing new to record.")
        with st.expander("Log an event you observed (user-provided)"):
            with st.form(f"fn_form_{key_prefix}", clear_on_submit=True):
                c1, c2 = st.columns(2)
                et = c1.selectbox("Type", EVENT_FORM_TYPES, format_func=lambda t: EVENT_LABELS[t])
                actor = c2.text_input("Who or what (bot, AI platform, referrer)", max_chars=80, placeholder="ChatGPT")
                url = st.text_input("URL (optional)", max_chars=300)
                c3, c4, c5 = st.columns(3)
                status = c3.text_input("Status", max_chars=24, placeholder="cited")
                region = c4.text_input("Region", max_chars=16, placeholder="IN")
                lang = c5.text_input("Language", max_chars=16, placeholder="en")
                if st.form_submit_button("Save event"):
                    svc.log_event(pid, et, actor=actor, url=url, status=status, region=region, language=lang)
                    st.rerun()
        if any(rep.events.values()):
            st.caption("Logged: " + " · ".join(f"{EVENT_LABELS[t]} {rep.events[t]}" for t in EVENT_TYPES if rep.events.get(t)))
