"""Shared helpers for pages."""
from __future__ import annotations

from typing import Optional

import streamlit as st

from .. import app_context as ac
from ..components.ui import e, empty, html_block, page_head
from ..services.workspace import ValidationError, WorkspaceService


def _split_topics(text: str) -> list[str]:
    return [k.strip() for k in (text or "").replace("\n", ",").split(",") if k.strip()]


def provider_chips() -> None:
    """Provider readiness shown on the Welcome screen (what can run right now)."""
    provs = ac.get_providers()
    rows = "".join(
        f'<div class="row"><span><span class="dot {"on" if p.available else "off"}"></span>{e(p.label)}</span>'
        f'<span>{"ready" if p.available else "off · " + e(p.reason[:70])}</span></div>' for p in provs.values())
    html_block(f'<div class="side-card" style="max-width:34rem"><div class="t">Provider readiness</div>{rows}'
               f'<div class="d">No provider is needed to import answers or explore.</div></div>')


def seeded_message(seeded: int) -> str:
    return (f"Added {seeded} starter prompt(s). They are marked 'starter' in Discovery and can be edited or deleted."
            if seeded else "")


def onboarding() -> None:
    page_head("Welcome to ARGOS")
    st.caption("Create a workspace for the brand you track.")
    provider_chips()
    with st.form("onboard"):
        name = st.text_input("Workspace name", max_chars=80, placeholder="My company")
        brand = st.text_input("Brand name", max_chars=80, placeholder="Acme")
        domain = st.text_input("Website domain", max_chars=120, placeholder="acme.com")
        keywords = st.text_input("Topics: what category you compete in (comma-separated; used to write 5 starter prompts)", max_chars=400,
                                 placeholder="email marketing, newsletters")
        if st.form_submit_button("Create workspace", type="primary"):
            try:
                svc = ac.workspace_service()
                pid, seeded = svc.setup_workspace(name, brand, domain, _split_topics(keywords))
                ac.set_active_workspace(pid)
                if seeded:
                    st.session_state["flash"] = seeded_message(seeded)
                st.rerun()
            except ValidationError as ex:
                report_error(ex)


def report_error(ex: Exception) -> None:
    """Show a validation error. Plan-limit errors get a one-tap way to the plan selector instead of a dead end."""
    from ..services.workspace import LimitReached
    st.error(str(ex))
    if isinstance(ex, LimitReached) and not ac.tier_locked():
        goto("See plans", "settings", key=f"plans_{abs(hash(str(ex))) % 10_000}")


def goto(label: str, page_key: str, *, key: str) -> None:
    """Button that jumps to another page (silently absent when the page registry is unavailable, e.g. in unit tests)."""
    page = (st.session_state.get("_pages") or {}).get(page_key)
    if page is not None and st.button(label, key=key):
        st.switch_page(page)


def current_workspace() -> Optional[dict]:
    """Return the active workspace or render onboarding and stop the page."""
    pid = ac.active_workspace_id()
    if pid is None:
        onboarding()
        st.stop()
    flash = st.session_state.pop("flash", "")
    if flash:
        st.success(flash)
    return ac.get_context().repo.get_project(pid)


def require_brand(ws: dict) -> dict:
    """Pages that measure something need a target brand."""
    repo = ac.get_context().repo
    brand = next((b for b in repo.list_brands(ws["id"], role="target")), None)
    if brand is None:
        empty("No brand yet", "Add your brand under Brand Inventory first.")
        st.stop()
    return brand
