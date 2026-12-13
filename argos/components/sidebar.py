"""Left sidebar: logo, workspace selector, navigation (active page = purple gradient pill), data-status card."""
from __future__ import annotations

from typing import Sequence

import streamlit as st

from .. import app_context as ac
from ..services.workspace import ValidationError, WorkspaceService
from . import icons
from .ui import e, html_block


@st.dialog("New workspace")
def new_workspace_dialog() -> None:
    ctx = ac.get_context()
    st.caption("A workspace holds one brand, its competitors, prompts, runs and scores.")
    name = st.text_input("Workspace name", max_chars=80, key="nw_name")
    brand = st.text_input("Your brand name (optional now)", max_chars=80, key="nw_brand")
    domain = st.text_input("Your website domain (optional)", max_chars=120, placeholder="example.com", key="nw_domain")
    if st.button("Create workspace", type="primary", width="stretch"):
        try:
            svc = WorkspaceService(ctx.repo)
            pid = svc.create_workspace(name)
            if brand.strip():
                svc.set_target(pid, brand, domain)
            ac.set_active_workspace(pid)
            st.rerun()
        except ValidationError as ex:
            st.error(str(ex))


def render(pages: Sequence[tuple[str, st.Page, str]], current_key: str) -> None:
    """``pages`` = (key, page, icon). ``current_key`` marks the active pill."""
    ctx = ac.get_context()
    with st.sidebar:
        html_block(f'<div class="argos-logo"><div class="mark">{icons.svg("ai", 18)}</div>'
                   f'<div><div class="name">ARGOS</div><div class="sub">AI Search &amp; GEO Intelligence</div></div></div>')
        projects = ctx.repo.list_projects()
        if projects:
            ids = [p["id"] for p in projects]
            names = {p["id"]: p["name"] for p in projects}
            cur = ac.active_workspace_id()
            idx = ids.index(cur) if cur in ids else 0
            chosen = st.selectbox("Workspace", ids, index=idx, format_func=lambda i: names[i], key="ws_select", label_visibility="collapsed")
            if chosen != cur:
                ac.set_active_workspace(chosen)
                st.rerun()
        if st.button("＋  New workspace", key="btn_new_ws", width="stretch"):
            new_workspace_dialog()
        st.markdown("<div style='height:.6rem'></div>", unsafe_allow_html=True)
        with st.container(key="nav"):
            for key, page, ic in pages:
                label = page.title
                if st.button(label, key=f"nav_{key}", icon=f":material/{ic}:", type="primary" if key == current_key else "secondary",
                             width="stretch"):
                    st.switch_page(page)
        _status_card(ctx)


def _status_card(ctx: ac.Context) -> None:
    provs = ac.get_providers()
    rows = ""
    for name, p in provs.items():
        rows += f'<div class="row"><span><span class="dot {"on" if p.available else "off"}"></span>{e(p.label)}</span><span>{"ready" if p.available else "off"}</span></div>'
    html_block(f'<div class="side-card"><div class="t">Data &amp; providers</div>'
               f'<div class="d">All metrics come from stored measurements. Nothing is estimated unless labelled.</div>{rows}</div>')
