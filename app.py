"""ARGOS - AI Search & GEO Intelligence Platform (Streamlit entry point).

Run:  streamlit run app.py
"""
from __future__ import annotations

import streamlit as st

st.set_page_config(page_title="ARGOS · GEO Intelligence", page_icon="🔭", layout="wide", initial_sidebar_state="expanded")

from argos.components import sidebar, theme  # noqa: E402
from argos.views import (ai_visibility, brands, competitors, dashboard, discovery, issues, opportunities, reports,  # noqa: E402
                         settings, website)

theme.inject()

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
    ("settings", "Settings", "settings", settings.render, "settings", False),
]

page_objs = []
for key, title, icon, fn, path, default in PAGES:
    kw = {"title": title, "default": True} if default else {"title": title, "url_path": path}
    page_objs.append((key, st.Page(fn, **kw)))

nav = st.navigation([p for _, p in page_objs], position="hidden")
current = next((k for k, p in page_objs if p.title == nav.title), "dashboard")
sidebar.render([(k, p, PAGES[i][2]) for i, (k, p) in enumerate(page_objs)], current)
nav.run()
