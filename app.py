"""ARGOS - AI Search & GEO Intelligence Platform (Streamlit entry point).

Run:  streamlit run app.py
"""
from __future__ import annotations

import streamlit as st

st.set_page_config(page_title="ARGOS · GEO Intelligence", page_icon="🔭", layout="wide", initial_sidebar_state="auto")

from argos import app_context as ac  # noqa: E402
from argos.components import auth, deeplink, intro, sidebar, theme  # noqa: E402
from argos.database.engine import DatabaseUnavailable  # noqa: E402
from argos.views import (ai_visibility, autopilot, brands, competitors, dashboard, discovery, issues, opportunities, reports,  # noqa: E402
                         settings, website)

theme.inject()
auth.gate()          # no-op unless ARGOS_APP_PASSWORD is set

try:
    ac.get_context()      # opens the database (SQLite by default, or DATABASE_URL); fails with a credential-free message
except DatabaseUnavailable as ex:
    st.error(f"**Database unavailable.** {ex}")
    st.info("Fix DATABASE_URL (or unset it to use the local SQLite file), then reload. ARGOS never silently switches database.")
    st.stop()

PAGES = [
    ("dashboard", "Dashboard", "dashboard", dashboard.render, "", True),
    ("discovery", "Discovery", "explore", discovery.render, "discovery", False),
    ("ai_visibility", "AI Visibility", "auto_awesome", ai_visibility.render, "ai-visibility", False),
    ("website", "Website Intelligence", "language", website.render, "website-intelligence", False),
    ("brands", "Brand Inventory", "sell", brands.render, "brand-inventory", False),
    ("competitors", "Competitor Intelligence", "groups", competitors.render, "competitor-intelligence", False),
    ("opportunities", "Opportunities", "ads_click", opportunities.render, "opportunities", False),
    ("issues", "GEO Issues", "report", issues.render, "geo-issues", False),
    ("reports", "Reports", "description", reports.render, "reports", False),
    ("autopilot", "Autopilot Agents", "smart_toy", autopilot.render, "autopilot", False),
    ("settings", "Settings", "settings", settings.render, "settings", False),
]

page_objs = []
for key, title, icon, fn, path, default in PAGES:
    kw = {"title": title, "default": True} if default else {"title": title, "url_path": path}
    page_objs.append((key, st.Page(fn, **kw)))

nav = st.navigation([p for _, p in page_objs], position="hidden")
current = next((k for k, p in page_objs if p.title == nav.title), "dashboard")
st.session_state["_pages"] = dict(page_objs)
deeplink.route(dict(page_objs), current)     # website entry link (?agent= / ?view=); runs once per session, after the password gate
intro.show_once()                            # garden animation for a few seconds on arrival, then the app (once per session; ARGOS_INTRO=0 disables)
nav_items = [(k, p, PAGES[i][2]) for i, (k, p) in enumerate(page_objs)]
sidebar.render(nav_items, current)
if ac.get_context().repo.list_projects():     # nothing to jump between before the first workspace exists
    sidebar.mobile_nav(nav_items, current)
nav.run()
