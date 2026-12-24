"""Feature gating in the UI: a locked feature shows a short upgrade card instead of an error or a blank page."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..config import FEATURE_LABELS, minimum_tier_for
from .ui import e, html_block


def unlocked(feature: str) -> bool:
    return ac.feature(feature)


def upgrade_card(feature: str, *, key: str) -> None:
    need = minimum_tier_for(feature)
    label = FEATURE_LABELS.get(feature, feature)
    plan = ac.plan()
    html_block(f'<div class="empty"><b>🔒 {e(label)}</b>Included from {e(need.title if need else "a higher tier")}. You are on {e(plan.title)}.</div>')
    page = (st.session_state.get("_pages") or {}).get("settings")
    if page is not None and not ac.tier_locked() and st.button("Change plan", key=f"gate_{key}"):
        st.switch_page(page)


def require(feature: str, *, key: str) -> bool:
    """True when the feature is unlocked; otherwise renders the upgrade card and returns False (caller should return)."""
    if unlocked(feature):
        return True
    upgrade_card(feature, key=key)
    return False


def plan_chip() -> str:
    """Small badge markup for the sidebar (escaped)."""
    p = ac.plan()
    return f'<div class="plan-chip"><span class="tier">TIER {p.number}</span>{e(p.label)}</div>'
