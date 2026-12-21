"""Entry links from the ARGOS website (``launchUrl`` in the website's src/config/env.ts).

The website opens this app with optional query parameters:
    ?agent=visibility|competitor|drift|report   -> the page that agent works in
    ?view=approvals|run-due                     -> the Autopilot page (approval queue / Run Due Agents button)
    ?tier=...                                   -> deliberately ignored (see below)

Rules: the link is read once per browser session and only AFTER the password gate has passed (so a locked instance still asks
for the password first and the link survives it); only values on the allow-lists below are honoured (anything else is ignored, so
a bad link just lands on the Dashboard); the link never writes anything. ``tier`` is not applied because the plan is a stored
setting, and a URL must not be able to change it.
"""
from __future__ import annotations

from typing import Mapping, Optional

import streamlit as st

AGENT_PAGE = {"visibility": "ai_visibility", "competitor": "competitors", "drift": "brands", "report": "reports"}
VIEW_PAGE = {"approvals": "autopilot", "run-due": "autopilot"}
_DONE = "_deeplink_done"


def _first(params: Mapping, name: str) -> str:
    v = params.get(name, "")
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    return str(v).strip().lower()[:32]


def target_page(params: Mapping) -> Optional[str]:
    """Page key the link asks for, or None. ``view`` is more specific than ``agent``, so it wins when both are present."""
    return VIEW_PAGE.get(_first(params, "view")) or AGENT_PAGE.get(_first(params, "agent"))


def route(pages: Mapping[str, st.Page], current_key: str) -> None:
    """Jump to the requested page on the first run of a session. Call after ``auth.gate()`` and ``st.navigation``."""
    if st.session_state.get(_DONE):
        return
    st.session_state[_DONE] = True
    key = target_page(st.query_params)
    if key and key != current_key and key in pages:
        st.switch_page(pages[key])
