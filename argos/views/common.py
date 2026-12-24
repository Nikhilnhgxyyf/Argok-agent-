"""Shared helpers for pages."""
from __future__ import annotations

from typing import Optional

import streamlit as st

from .. import app_context as ac
from ..components.ui import e, empty, html_block, md, page_head
from ..services.workspace import ValidationError, WorkspaceService


def _split_topics(text: str) -> list[str]:
    return [k.strip() for k in (text or "").replace("\n", ",").split(",") if k.strip()]


def provider_chips() -> None:
    """Provider readiness shown on the Welcome screen (what can run right now)."""
    provs = ac.get_providers()
    rows = "".join(
        f'<div class="row"><span><span class="dot {"on" if p.available else "off"}"></span>{e(p.label)}</span>'
        f'<span>{"ready" if p.available else "off · " + e(p.reason[:200])}</span></div>' for p in provs.values())
    html_block(f'<div class="side-card" style="max-width:min(34rem,100%)"><div class="t">Provider readiness</div>{rows}'
               f'<div class="d">No provider is needed to import answers or explore.</div></div>')


def seeded_message(seeded: int) -> str:
    return (f"Added {seeded} starter prompt(s). They are marked 'starter' in Discovery and can be edited or deleted."
            if seeded else "")


def onboarding() -> None:
    html_block('<div class="hero"><div class="eyebrow">Welcome to ARGOS</div><h1>See how AI answers talk about your brand</h1>'
               '<p>Set up your workspace once. You can change every detail later.</p>'
               '<ol class="steps"><li><b>1</b>Tell us your brand</li><li><b>2</b>Ask or import AI answers</li><li><b>3</b>See what to fix</li></ol></div>')
    with st.container(key="card_onboard"):
        workspace_form("onboard")
    with st.expander("AI provider status"):
        provider_chips()


def workspace_form(prefix: str) -> None:
    """The one workspace-creation form (welcome screen and "New workspace" dialog). Nothing is created until the button is
    pressed: the Enter / return key on a phone keyboard would otherwise submit after the very first field."""
    with st.form(f"{prefix}_form", enter_to_submit=False, border=False):
        name = st.text_input("Workspace name", max_chars=80, placeholder="My company", key=f"{prefix}_name")
        brand = st.text_input("Brand name", max_chars=80, placeholder="Acme", key=f"{prefix}_brand")
        domain = st.text_input("Website domain (optional)", max_chars=120, placeholder="acme.com", key=f"{prefix}_domain")
        topics = st.text_input("Topics or category (optional)", max_chars=400, placeholder="email marketing, newsletters",
                               key=f"{prefix}_topics", help="Comma-separated. Used to write 5 starter prompts for you.")
        submitted = st.form_submit_button("Create workspace", type="primary", width="stretch")
    if not submitted:
        return
    missing = [label for label, value in (("workspace name", name), ("brand name", brand)) if not value.strip()]
    if missing:
        st.error(f"Please enter the {' and the '.join(missing)}.")
        return
    try:
        pid, seeded = ac.workspace_service().setup_workspace(name, brand, domain, _split_topics(topics))
    except ValidationError as ex:
        report_error(ex)
        return
    ac.set_active_workspace(pid)
    st.session_state["flash"] = seeded_message(seeded) or "Workspace created."
    st.rerun()


def report_error(ex: Exception) -> None:
    """Show a validation error. Plan-limit errors get a one-tap way to the plan selector instead of a dead end."""
    from ..services.workspace import LimitReached
    st.error(md(ex))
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
