"""Brand Inventory: your brand, competitors, and the topics (brand attributes) you want AI answers to associate with you."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components.ui import avatar, card_title, e, empty, html_block, page_head, table
from ..services.workspace import ValidationError, WorkspaceService
from .common import current_workspace


def _aliases(text: str) -> list[str]:
    return [a.strip() for a in text.replace("\n", ",").split(",") if a.strip()]


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    svc = WorkspaceService(repo)
    pid = ws["id"]
    page_head("Brand Inventory", workspace=ws["name"], sub="Everything here is entered by you. ARGOS does not look up authority metrics (DR, backlinks, referring domains).")
    brands = repo.list_brands(pid)
    target = next((b for b in brands if b["role"] == "target"), None)
    comps = [b for b in brands if b["role"] == "competitor"]

    left, right = st.columns([1, 1])
    with left, st.container(key="card_brand"):
        card_title("Your brand", "Names are matched with word boundaries; aliases and domain also count")
        with st.form("target_form"):
            name = st.text_input("Brand name", value=target["name"] if target else "", max_chars=80)
            domain = st.text_input("Website domain", value=target["domain"] if target else "", placeholder="acme.com", max_chars=120)
            aliases = st.text_area("Aliases (comma-separated, e.g. product names)", value=", ".join(target["aliases"]) if target else "", height=70)
            cs = st.checkbox("Case-sensitive matching (useful for short or ambiguous names)", value=bool(target and target["case_sensitive"]))
            if st.form_submit_button("Save brand", type="primary"):
                try:
                    svc.set_target(pid, name, domain, _aliases(aliases), cs)
                    st.success("Saved.")
                    st.rerun()
                except ValidationError as ex:
                    st.error(str(ex))
    with right, st.container(key="card_keywords"):
        card_title("Brand topics", "What you want AI answers to say about you (used to find missing brand information)")
        kws = repo.list_keywords(pid)
        with st.form("kw_form"):
            txt = st.text_area("Topics / attributes, one per line or comma-separated", value="\n".join(kws), height=150)
            if st.form_submit_button("Save topics"):
                try:
                    items = [k.strip() for k in txt.replace("\n", ",").split(",") if k.strip()]
                    svc.set_keywords(pid, items)
                    st.success("Saved.")
                    st.rerun()
                except ValidationError as ex:
                    st.error(str(ex))

    with st.container(key="card_competitors_inv"):
        card_title("Competitors", f"{len(comps)} tracked · up to 15")
        if comps:
            rows = [[f'{avatar(c["name"])}<b>{e(c["name"])}</b>', e(c["domain"] or "—"), e(", ".join(c["aliases"]) or "—")] for c in comps]
            table(["Competitor", "Domain", "Aliases"], rows, raw_cols=(0, 1, 2))
        else:
            empty("No competitors yet", "Add the brands you compete with; share of voice and prominence need at least one.")
        a, b = st.columns([1, 1])
        with a:
            with st.form("add_comp", clear_on_submit=True):
                st.markdown("**Add competitor**")
                cn = st.text_input("Name", max_chars=80, key="cn")
                cd = st.text_input("Domain (optional)", max_chars=120, key="cd")
                ca = st.text_input("Aliases (optional, comma-separated)", max_chars=300, key="ca")
                if st.form_submit_button("Add competitor"):
                    try:
                        svc.add_competitor(pid, cn, cd, _aliases(ca))
                        st.rerun()
                    except ValidationError as ex:
                        st.error(str(ex))
        with b:
            if comps:
                st.markdown("**Remove competitor**")
                pick = st.selectbox("Competitor", [c["id"] for c in comps], format_func=lambda i: next(c["name"] for c in comps if c["id"] == i), key="rm_pick")
                if st.button("Remove", key="rm_btn"):
                    svc.remove_brand(pick)
                    st.rerun()
                st.caption("Removing a competitor also deletes its stored mentions. Re-run analysis from AI Visibility to refresh scores.")
