"""Discovery: build the question set that will be sent to AI platforms. Templates are deterministic; no search volume is claimed."""
from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from .. import app_context as ac
from ..components.ui import card_title, e, empty, html_block, page_head, table
from ..services import discovery
from ..services.workspace import ValidationError, WorkspaceService
from .common import current_workspace, require_brand


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    svc = WorkspaceService(repo)
    pid = ws["id"]
    brand = require_brand(ws)
    page_head("Discovery", workspace=ws["name"], sub="Prompts are the questions ARGOS asks AI platforms. Keep them unbranded: prompts that name your brand are excluded from headline metrics.")

    kws = repo.list_keywords(pid)
    l, r = st.columns([1, 1])
    with l, st.container(key="card_generate"):
        card_title("Generate unbranded prompts", "Deterministic templates from your topics (no AI call, no search-volume claims)")
        if not kws:
            empty("Add topics first", "Brand Inventory → Brand topics. Example: 'email marketing'.")
        else:
            per = st.slider("Prompts per topic", 1, 10, 5, key="disc_per")
            year = datetime.now(timezone.utc).year
            proposed = discovery.generate_prompts(kws, year=year, per_keyword=per, brand_terms=[brand["name"], *brand["aliases"]])
            st.caption(f"{len(proposed)} proposed")
            chosen = st.multiselect("Select prompts to add", proposed, default=proposed, key="disc_pick")
            if st.button("Add selected prompts", type="primary", key="disc_add"):
                try:
                    added, skipped = svc.add_prompts(pid, chosen, "discovery")
                    st.success(f"Added {added}, skipped {skipped} duplicate(s).")
                    st.rerun()
                except ValidationError as ex:
                    st.error(str(ex))
    with r, st.container(key="card_custom"):
        card_title("Add your own prompts", "One per line")
        txt = st.text_area("Prompts", height=170, key="disc_custom", placeholder="What's the best CRM for freelancers?")
        if st.button("Add prompts", key="disc_custom_add"):
            try:
                added, skipped = svc.add_prompts(pid, txt.splitlines(), "custom")
                st.success(f"Added {added}, skipped {skipped} duplicate(s).")
                st.rerun()
            except ValidationError as ex:
                st.error(str(ex))

    with st.container(key="card_prompts"):
        prompts = repo.list_prompts(pid)
        card_title("Prompt library", f"{len(prompts)} prompts · {sum(1 for p in prompts if p['active'])} active")
        if not prompts:
            empty("No prompts", "Generate or add prompts above.")
        else:
            from ..services.workspace import prompt_names_brand
            es = svc.entity_set(pid)
            for p in prompts:
                c1, c2, c3, c4 = st.columns([7, 1.6, 1.3, 1])
                c1.markdown(e(p["text"]) + (" &nbsp;<span class='pill sev-warning' title='Excluded from headline metrics'>names your brand</span>"
                                           if es.target and prompt_names_brand(p["text"], es.target) else ""), unsafe_allow_html=True)
                c2.caption(p["category"])
                on = c3.toggle("Active", value=bool(p["active"]), key=f"pa_{p['id']}")
                if on != bool(p["active"]):
                    repo.set_prompt_active(p["id"], on)
                    st.rerun()
                if c4.button("Delete", key=f"pd_{p['id']}"):
                    repo.delete_prompt(p["id"])
                    st.rerun()
