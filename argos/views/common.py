"""Shared helpers for pages."""
from __future__ import annotations

from typing import Optional

import streamlit as st

from .. import app_context as ac
from ..components.ui import empty, page_head
from ..services.workspace import ValidationError, WorkspaceService


def onboarding() -> None:
    page_head("Welcome to ARGOS")
    st.caption("Create a workspace for the brand you want to track. Everything is stored locally in SQLite.")
    with st.form("onboard"):
        name = st.text_input("Workspace name", max_chars=80, placeholder="My company")
        brand = st.text_input("Brand name", max_chars=80, placeholder="Acme")
        domain = st.text_input("Website domain", max_chars=120, placeholder="acme.com")
        keywords = st.text_input("Topics / what your brand is known for (comma-separated, optional)", max_chars=400, placeholder="email marketing, newsletters")
        if st.form_submit_button("Create workspace", type="primary"):
            try:
                svc = WorkspaceService(ac.get_context().repo)
                pid = svc.create_workspace(name)
                svc.set_target(pid, brand, domain)
                if keywords.strip():
                    svc.set_keywords(pid, [k for k in keywords.split(",") if k.strip()])
                ac.set_active_workspace(pid)
                st.rerun()
            except ValidationError as ex:
                st.error(str(ex))


def current_workspace() -> Optional[dict]:
    """Return the active workspace or render onboarding and stop the page."""
    pid = ac.active_workspace_id()
    if pid is None:
        onboarding()
        st.stop()
    return ac.get_context().repo.get_project(pid)


def require_brand(ws: dict) -> dict:
    """Pages that measure something need a target brand."""
    repo = ac.get_context().repo
    brand = next((b for b in repo.list_brands(ws["id"], role="target")), None)
    if brand is None:
        empty("No brand yet", "Add your brand under Brand Inventory first.")
        st.stop()
    return brand
