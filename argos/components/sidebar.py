"""Left sidebar: logo, workspace selector, navigation (active page = white pill with a hairline ring), data-status card."""
from __future__ import annotations

from typing import Sequence

import streamlit as st
import streamlit.components.v1 as components

from .. import app_context as ac
from ..services.workspace import ValidationError, WorkspaceService
from ..config import FEATURE_AUTOPILOT
from . import gate, icons, theme
from .ui import e, html_block


@st.dialog("New workspace")
def new_workspace_dialog() -> None:
    ctx = ac.get_context()
    st.caption("A workspace holds one brand, its competitors, prompts, runs and scores.")
    name = st.text_input("Workspace name", max_chars=80, key="nw_name")
    brand = st.text_input("Your brand name (optional now)", max_chars=80, key="nw_brand")
    domain = st.text_input("Your website domain (optional)", max_chars=120, placeholder="example.com", key="nw_domain")
    topics = st.text_input("Topics / category (optional; used to write 5 starter prompts)", max_chars=400, placeholder="email marketing, newsletters", key="nw_topics")
    if st.button("Create workspace", type="primary", width="stretch"):
        try:
            svc = ac.workspace_service()
            pid, seeded = svc.setup_workspace(name, brand, domain, [t for t in topics.split(",") if t.strip()])
            ac.set_active_workspace(pid)
            if seeded:
                st.session_state["flash"] = (f"Added {seeded} starter prompt(s). They are marked 'starter' in Discovery and can be edited or deleted.")
            st.rerun()
        except ValidationError as ex:
            st.error(str(ex))


def render(pages: Sequence[tuple[str, st.Page, str]], current_key: str) -> None:
    """``pages`` = (key, page, icon). ``current_key`` marks the active pill."""
    ctx = ac.get_context()
    with st.sidebar:
        html_block(f'<div class="argos-logo"><div class="mark" aria-hidden="true"><i></i><i></i><i></i><i></i></div>'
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
        html_block(gate.plan_chip())
        if st.button("＋  New workspace", key="btn_new_ws", width="stretch"):
            new_workspace_dialog()
        st.markdown("<div style='height:.6rem'></div>", unsafe_allow_html=True)
        with st.container(key="nav"):
            for key, page, ic in pages:
                # page_link navigates client-side in ONE script run (a button + switch_page costs two) and, unlike a button,
                # Streamlit closes the sidebar for it on phones.
                lock = " 🔒" if key == "autopilot" and not ac.feature(FEATURE_AUTOPILOT) else ""
                st.page_link(page, label=page.title + lock, icon=f":material/{ic}:", width="stretch")
        keys = [k for k, _, _ in pages]
        if current_key in keys:
            st.markdown(f"<style>{theme.active_nav_css(keys.index(current_key))}</style>", unsafe_allow_html=True)
        _status_card(ctx)
    last = st.session_state.get("_last_page")
    st.session_state["_last_page"] = current_key
    if last is not None and last != current_key:
        _close_sidebar_on_phone()


def _close_sidebar_on_phone() -> None:
    """After navigating, close the sidebar overlay on phones so the new page is not hidden behind it (desktop untouched)."""
    components.html("<script>try{var p=window.parent;if(p.innerWidth<=768){var b=p.document.querySelector("
                    "'[data-testid=\"stSidebarCollapseButton\"] button');if(b){b.click();}}}catch(e){}</script>", height=0)


def mobile_nav(pages: Sequence[tuple[str, st.Page, str]], current_key: str) -> None:
    """Compact quick-jump selector at the top of the main area. CSS shows it only below 768px; on desktop the sidebar is the
    navigation. It never replaces the sidebar, so navigation is never hidden once a workspace exists."""
    keys = [k for k, _, _ in pages]
    by_key = {k: p for k, p, _ in pages}
    def _jump() -> None:                      # callback: navigates in the same run as the tap (no extra rerun)
        target = st.session_state.get(f"mnav_{current_key}")
        if target in by_key and target != current_key:
            st.switch_page(by_key[target])

    with st.container(key="mobilenav"):
        st.selectbox("Jump to page", keys, index=keys.index(current_key) if current_key in keys else 0,
                     format_func=lambda k: by_key[k].title, key=f"mnav_{current_key}", label_visibility="collapsed", on_change=_jump)


def _status_card(ctx: ac.Context) -> None:
    provs = ac.get_providers()
    rows = ""
    for name, p in provs.items():
        rows += f'<div class="row"><span><span class="dot {"on" if p.available else "off"}"></span>{e(p.label)}</span><span>{"ready" if p.available else "off"}</span></div>'
    html_block(f'<div class="side-card"><div class="t">Data &amp; providers</div>'
               f'<div class="d">All metrics come from stored measurements. Nothing is estimated unless labelled.</div>{rows}</div>')
