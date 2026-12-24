"""ARGOS garden intro: roses and vines grow around the wordmark for a few seconds, then the real app appears.

Shown once per browser session, on the page the visitor actually lands on (after the password gate and after the website's
?agent= / ?view= link has been applied). It is a full-screen layer over a normal, fully rendered app: the layer fades itself
out with a CSS animation (see theme.py), so there is nothing to wait for and nothing to break if the video is slow. The
visitor can skip it, it is hidden for reduced-motion visitors, and ARGOS_INTRO=0 turns it off.
"""
from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

ASSET = Path(__file__).resolve().parents[1] / "assets" / "argos-grow.mp4"
KEY = "_intro_done"
CONTAINER_KEY = "argos_intro"


def enabled() -> bool:
    off = os.environ.get("ARGOS_INTRO", "1").strip().lower() in {"0", "false", "no", "off"}
    return not off and ASSET.is_file()


def show_once() -> None:
    """Render the intro layer on the first run of a session; later runs (every click) render nothing."""
    if st.session_state.get(KEY):
        return
    st.session_state[KEY] = True
    if not enabled():
        return
    with st.container(key=CONTAINER_KEY):
        st.video(str(ASSET), format="video/mp4", autoplay=True, muted=True, loop=False)
        st.button("Skip", key="argos_intro_skip")      # any click reruns the script, and the layer is simply not drawn again
