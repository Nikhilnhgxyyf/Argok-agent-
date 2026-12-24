"""Discovery: build the question set that will be sent to AI platforms. Templates are deterministic; no search volume is claimed."""
from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from .. import app_context as ac
from ..components.ui import card_title, e, empty, html_block, md, page_head, table
from ..database.repository import DuplicateError
from ..services import discovery
from ..services.workspace import ValidationError, WorkspaceService
from .common import current_workspace, report_error, require_brand


def render() -> None:
    ws = current_workspace()
    repo = ac.get_context().repo
    svc = ac.workspace_service()
    pid = ws["id"]
    brand = require_brand(ws)
    page_head("Discovery", workspace=ws["name"], sub="The questions ARGOS asks AI platforms. Keep them unbranded.")

    kws = repo.list_keywords(pid)
    if not repo.list_prompts(pid, active_only=True) and not svc.starter_already_offered(pid):
        n = svc.seed_starter_prompts(pid)          # once per workspace; deleting them later does not bring them back
        if n:
            st.success(f"Added {n} starter prompts. Edit or delete them below.")
    l, r = st.columns([1, 1])
    with l, st.container(key="card_generate"):
        card_title("Generate prompts", "From your topics. No AI call.")
        if not kws:
            empty("Add topics first", "Brand Inventory → Topics, e.g. 'email marketing'.")
        else:
            per = st.slider("Prompts per topic", 1, 10, 5, key="disc_per")
            year = datetime.now(timezone.utc).year
            proposed = discovery.generate_prompts(kws, year=year, per_keyword=per, brand_terms=[brand["name"], *brand["aliases"]])
            st.caption(f"{len(proposed)} proposed")
            chosen = st.multiselect("Select prompts to add", proposed, default=proposed, key="disc_pick")
            if st.button("Add selected prompts", type="primary", key="disc_add"):
                try:
                    added, skipped = svc.add_prompts(pid, chosen, "discovery")
                    st.session_state["flash"] = f"Added {added}, skipped {skipped} duplicate(s)."
                    st.rerun()
                except ValidationError as ex:
                    report_error(ex)
    with r, st.container(key="card_custom"):
        card_title("Add your own", "One per line")
        txt = st.text_area("Prompts", height=170, key=ac.wkey("disc_custom"), placeholder="What's the best CRM for freelancers?")
        if st.button("Add prompts", key="disc_custom_add"):
            try:
                added, skipped = svc.add_prompts(pid, txt.splitlines(), "custom")
                st.session_state["flash"] = f"Added {added}, skipped {skipped} duplicate(s)."
                st.rerun()
            except ValidationError as ex:
                report_error(ex)

    with st.container(key="card_prompts"):
        prompts = repo.list_prompts(pid)
        card_title("Prompt library", f"{len(prompts)} prompts · {sum(1 for p in prompts if p['active'])} active")
        if not prompts:
            empty("No prompts", "Generate or add some above.")
            if kws and st.button("Generate 5 starter prompts", key="disc_starter"):
                svc.seed_starter_prompts(pid, force=True)
                st.rerun()
        else:
            from ..services.workspace import prompt_names_brand
            es = svc.entity_set(pid)

            def _toggle(pid_: int, key_: str) -> None:
                repo.set_prompt_active(pid_, bool(st.session_state[key_]))

            def _delete(pid_: int) -> None:
                repo.delete_prompt(pid_)

            for p in prompts:
                c1, c2, c3, c4 = st.columns([6, 1.2, 1.6, 1.3], vertical_alignment="center")
                tags = ""
                if p["category"] == discovery.STARTER_CATEGORY:
                    tags += " <span class='pill' title='Generated for you. Edit or delete it.'>starter</span>"
                if es.target and prompt_names_brand(p["text"], es.target):
                    tags += " <span class='pill sev-warning' title='Excluded from headline metrics'>names your brand</span>"
                c1.markdown(md(p["text"]) + tags, unsafe_allow_html=True)
                c2.toggle("Active", value=bool(p["active"]), key=f"pa_{p['id']}", on_change=_toggle, args=(p["id"], f"pa_{p['id']}"))
                with c3.popover("Edit", width="stretch"):
                    new_text = st.text_area("Prompt", value=p["text"], key=f"pe_{p['id']}", max_chars=500, height=90)
                    if st.button("Save", key=f"ps_{p['id']}", type="primary"):
                        try:
                            from ..services.workspace import clean
                            repo.update_prompt(p["id"], clean(new_text, max_len=500, field="Prompt"), "custom")
                            st.rerun()
                        except (ValidationError, DuplicateError) as ex:
                            st.error(str(ex))
                c4.button("Delete", key=f"pd_{p['id']}", on_click=_delete, args=(p["id"],))
