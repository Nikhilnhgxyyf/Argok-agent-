"""Brand Inventory: your brand, competitors, and the topics (brand attributes) you want AI answers to associate with you."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components.ui import avatar, card_title, e, empty, html_block, md, page_head, table
from ..engines.brand_detection import Entity, ambiguity_warning, match_forms
from ..services.workspace import ValidationError, WorkspaceService, alias_warnings
from . import facts_panel
from .common import current_workspace, report_error


def _aliases(text: str) -> list[str]:
    return [a.strip() for a in text.replace("\n", ",").split(",") if a.strip()]


def _entity(b: dict) -> Entity:
    return Entity(b["id"], b["name"], tuple(b["aliases"]), b["domain"], b["case_sensitive"], b["role"])


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    svc = ac.workspace_service()
    page_head("Brand Inventory", workspace=ws["name"], agent="drift", sub="Entered by you. No authority metrics are looked up.")
    tab_inv, tab_facts = st.tabs(["Brands & topics", "Ground-truth facts"])
    with tab_inv:
        _inventory(ws, repo, svc)
    with tab_facts:
        facts_panel.render(ws)


def _inventory(ws, repo, svc) -> None:
    pid = ws["id"]
    brands = repo.list_brands(pid)
    target = next((b for b in brands if b["role"] == "target"), None)
    comps = [b for b in brands if b["role"] == "competitor"]

    left, right = st.columns([1, 1])
    with left, st.container(key="card_brand"):
        card_title("Your brand", "Names, aliases and domain are matched in answers")
        kws = repo.list_keywords(pid)
        with st.form("target_form", enter_to_submit=False):
            name = st.text_input("Brand name", value=target["name"] if target else "", max_chars=80)
            domain = st.text_input("Website domain", value=target["domain"] if target else "", placeholder="acme.com", max_chars=120)
            aliases = st.text_area("Aliases: other names, product lines, domains", value=", ".join(target["aliases"]) if target else "", height=70,
                                   placeholder="Acme Pro, acme-store.com", help="Only names that identify your brand. Category words belong in Topics.")
            cs = st.checkbox("Case-sensitive matching", value=bool(target and target["case_sensitive"]),
                             help="Useful for short or ambiguous names.")
            if st.form_submit_button("Save brand", type="primary"):
                try:
                    svc.set_target(pid, name, domain, _aliases(aliases), cs)
                    st.session_state["flash"] = "Brand saved."
                    st.rerun()
                except ValidationError as ex:
                    st.error(md(ex))
        if target:
            for w in alias_warnings(target["aliases"], kws):
                st.warning(md(w))
            amb = ambiguity_warning(_entity(target))
            if amb:
                st.caption(md(amb))
            with st.expander("Forms ARGOS will recognise"):
                st.caption(" · ".join(match_forms(_entity(target))))
    with right, st.container(key="card_keywords"):
        card_title("Topics", "The category you compete in. Not matched as brand names.")
        with st.form("kw_form"):
            txt = st.text_area("Topics, one per line or comma-separated", value="\n".join(kws), height=150, placeholder="wireless earbuds\nsmartwatches")
            if st.form_submit_button("Save topics"):
                try:
                    items = [k.strip() for k in txt.replace("\n", ",").split(",") if k.strip()]
                    svc.set_keywords(pid, items)
                    st.session_state["flash"] = "Topics saved."
                    st.rerun()
                except ValidationError as ex:
                    st.error(md(ex))

    with st.container(key="card_competitors_inv"):
        card_title("Competitors", f"{len(comps)} tracked · max 15")
        if comps:
            rows = [[f'{avatar(c["name"])}<b>{e(c["name"])}</b>', e(c["domain"] or "—"), e(", ".join(c["aliases"]) or "—")] for c in comps]
            table(["Competitor", "Domain", "Aliases"], rows, raw_cols=(0, 1, 2))
        else:
            empty("No competitors yet", "Add at least one for share of voice.")
        a, b = st.columns([1, 1])
        with a:
            with st.form("add_comp", enter_to_submit=False):
                st.markdown("**Add competitor**")
                cn = st.text_input("Name", max_chars=80, key=ac.wkey("cn"))
                cd = st.text_input("Domain (optional)", max_chars=120, key=ac.wkey("cd"))
                ca = st.text_input("Aliases (optional, comma-separated)", max_chars=300, key=ac.wkey("ca"))
                if st.form_submit_button("Add competitor"):
                    try:
                        svc.add_competitor(pid, cn, cd, _aliases(ca))
                        for k in (ac.wkey("cn"), ac.wkey("cd"), ac.wkey("ca")):      # clear only after success, so a rejected entry is not lost
                            st.session_state.pop(k, None)
                        st.session_state["flash"] = "Competitor added."
                        st.rerun()
                    except ValidationError as ex:
                        report_error(ex)
        with b:
            if comps:
                st.markdown("**Remove competitor**")
                pick = st.selectbox("Competitor", [c["id"] for c in comps], format_func=lambda i: next(c["name"] for c in comps if c["id"] == i), key="rm_pick")
                if st.button("Remove", key="rm_btn"):
                    svc.remove_brand(pick)
                    st.rerun()
                st.caption("Removing also deletes its stored mentions.")
