"""Reports: export stored results as Markdown, HTML, CSV or JSON. All untrusted text is escaped by the report builder."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components.ui import card_title, empty, page_head
from ..reports import builder
from ..services import backup as backup_svc
from . import funnel_panel
from .common import current_workspace


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    page_head("Reports", workspace=ws["name"], agent="report", sub="Stored measurements only.")
    data = builder.collect(repo, ws["id"])
    if not data["ai"]["sources"] and not data["site"]:
        empty("Nothing to report yet", "Run an AI visibility measurement or a website audit first.")
        return
    stamp = data["generated_at"][:10]
    safe = "".join(ch if ch.isalnum() else "-" for ch in ws["name"]).strip("-").lower() or "workspace"
    with st.container(key="card_exports"):
        card_title("Download", f"Generated {data['generated_at']}")
        c = st.columns(4)
        c[0].download_button("Markdown", builder.to_markdown(data), file_name=f"argos-{safe}-{stamp}.md", mime="text/markdown", key="dl_md")
        c[1].download_button("HTML (standalone)", builder.to_html(data), file_name=f"argos-{safe}-{stamp}.html", mime="text/html", key="dl_html")
        c[2].download_button("Scores CSV", builder.scores_csv(data), file_name=f"argos-{safe}-{stamp}.csv", mime="text/csv", key="dl_csv")
        c[3].download_button("JSON", builder.to_json(data), file_name=f"argos-{safe}-{stamp}.json", mime="application/json", key="dl_json")
    with st.container(key="card_backup_hint"):
        card_title("Workspace backup", "Re-importable copy of everything in this workspace")
        st.download_button("Workspace backup (.json)", lambda: backup_svc.export_json(repo, [ws["id"]]), file_name=f"argos-backup-{safe}-{stamp}.json",
                           mime="application/json", key="dl_backup")
        st.caption("Restore it from Settings → Data. Reports above are for reading; a backup is for restoring.")
    funnel_panel.render(ws, key_prefix="rep")
    with st.container(key="card_preview"):
        card_title("Preview (Markdown source)")
        st.text(builder.to_markdown(data)[:12000])
