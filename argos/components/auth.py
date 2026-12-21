"""Optional password gate for deployed (public-URL) instances.

ARGOS has no user accounts. If you host it anywhere reachable by other people, anyone with the link could spend your Gemini quota and
use the crawler. Set ARGOS_APP_PASSWORD (environment variable or Streamlit secret) to require a password. Unset = open (fine for localhost).
The password is never logged or displayed; comparison is constant-time; repeated failures are delayed.
"""
from __future__ import annotations

import hmac
import time

import streamlit as st

from ..config import get_secret
from .ui import html_block


def required_password() -> str:
    return get_secret("ARGOS_APP_PASSWORD")


def gate() -> None:
    """Call before rendering anything. Stops the script until the right password is entered."""
    pw = required_password()
    if not pw or st.session_state.get("_argos_authed") is True:
        return
    html_block('<div class="page-head"><h1>ARGOS</h1></div><div class="page-sub">This instance is password protected.</div>')
    with st.form("argos_login"):
        entered = st.text_input("Password", type="password", key="_argos_pw_input")
        submitted = st.form_submit_button("Unlock", type="primary")
    if submitted:
        fails = int(st.session_state.get("_argos_fails", 0))
        if fails:
            time.sleep(min(2.0 ** fails, 8.0) / 4)            # slow down guessing from one session
        if hmac.compare_digest(entered.encode("utf-8"), pw.encode("utf-8")):
            st.session_state["_argos_authed"] = True
            st.session_state["_argos_fails"] = 0
            st.rerun()
        st.session_state["_argos_fails"] = fails + 1
        st.error("Wrong password.")
    st.stop()
