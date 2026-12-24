"""AI Visibility: run a measurement on a real provider you configured, or import answers you copied from another platform.

Every result is labelled with the provider/model that really produced it. Model text is shown as plain text only.
"""
from __future__ import annotations

import logging

import streamlit as st

from .. import app_context as ac
from ..ai.base import AIError
from ..components.ui import card_title, e, empty, html_block, md, page_head, quality_pill, table
from ..services import dashboard as dash
from ..services.ai_visibility import AIVisibilityService
from ..services.workspace import ValidationError, WorkspaceService
from . import diff_panel
from ..services.spend_guard import SpendGuard, manual_allowance, record_manual
from .common import current_workspace, goto, report_error, require_brand


def render() -> None:
    ws = current_workspace()
    ctx = ac.get_context()
    repo = ctx.repo
    pid = ws["id"]
    require_brand(ws)
    page_head("AI Visibility", workspace=ws["name"], agent="visibility", sub="Results are labelled with the platform actually tested.")
    tab_run, tab_import, tab_resp, tab_hist, tab_cmp = st.tabs(["Run measurement", "Import answers", "Review responses", "Run history", "Compare runs"])
    with tab_run:
        _run_tab(ws, ctx)
    with tab_import:
        _import_tab(ws, ctx)
    with tab_resp:
        _responses_tab(ws, ctx)
    with tab_hist:
        _history_tab(ws, ctx)
    with tab_cmp:
        diff_panel.render(ws)


def _no_prompts_block(ws, ctx) -> None:
    """Inline way out of the 'no active prompts' dead end: quick-add, starter prompts, or jump to Discovery."""
    repo, pid = ctx.repo, ws["id"]
    svc = ac.workspace_service()
    st.warning("No active prompts yet. Add one below to run.")
    with st.form("quick_add_prompt", clear_on_submit=True):
        txt = st.text_input("Quick add a prompt", max_chars=500, placeholder="What's the best CRM for freelancers?")
        if st.form_submit_button("Add prompt", type="primary"):
            try:
                added, _ = svc.add_prompts(pid, [txt], "custom")
                if added:
                    st.rerun()
                st.info("That prompt already exists.")
            except ValidationError as ex:
                report_error(ex)
    c1, c2 = st.columns(2)
    with c1:
        if repo.list_keywords(pid) and st.button("Generate 5 starter prompts", key="av_starter"):
            n = svc.seed_starter_prompts(pid, force=True)
            if n:
                st.rerun()
            st.info("Nothing new to add.")
    with c2:
        goto("Open Discovery", "discovery", key="av_goto_disc")


def _grounding_control(supports: bool) -> bool:
    """Large, touch-friendly toggle with an unmistakable ON/OFF state. Returns whether grounding will be used."""
    if not supports:
        st.caption("This provider cannot return sources, so Citation Rate will show N/A.")
        return False
    with st.container(key="grounding_ctl"):
        on = st.toggle("Enable Google Search grounding", value=True, key="run_ground",
                       help="Grounding returns the web sources behind an answer. Citation Rate is only measurable with it; "
                            "without it Citation Rate is N/A. It may use extra quota.")
    return bool(on)


def _show_run_result(repo, res, quick: bool) -> None:
    if res.status == "failed":
        st.error("No usable responses. " + md(res.stopped_reason or "; ".join(res.messages[:2])))
    else:
        st.success(("Quick test" if quick else "Run") + f" #{res.run_id} {res.status}: {res.ok} ok, {res.errors} error(s)."
                   + (f" Stopped: {res.stopped_reason}" if res.stopped_reason else ""))
    svc = AIVisibilityService(repo)
    errs = svc.run_errors(res.run_id)
    if errs:
        table(["Prompt", "Error", "What to do"], [[e(x["prompt"][:70]), e(x["kind"]), e(x["hint"] or x["message"][:120])] for x in errs[:20]], raw_cols=(0, 1, 2))
    g = svc.grounding_summary(res.run_id)
    if g["citation_capable"] and not g["with_sources"]:
        st.info("Grounding was on, but no source links came back. The model answered without searching, so Citation Rate reflects zero cited sources.")
    elif g["ok"] and not g["citation_capable"]:
        st.info("Grounding was off: Citation Rate is N/A for this run.")
    elif g["with_sources"]:
        st.caption(f"{g['with_sources']} of {g['ok']} answer(s) returned source links.")
    if res.excluded_branded:
        st.info(f"{res.excluded_branded} response(s) to branded prompts were left out of headline metrics.")


def _run_tab(ws, ctx) -> None:
    repo, pid, s = ctx.repo, ws["id"], ctx.settings
    provs = ac.get_providers()
    with st.container(key="card_run"):
        card_title("Run on a live provider")
        names = list(provs)
        avail = [n for n in names if provs[n].available]
        for n in names:
            p = provs[n]
            html_block(f'<div style="font-size:.82rem;margin:.15rem 0"><span class="dot {"on" if p.available else "off"}"></span><b>{e(p.label)}</b> '
                       f'<span style="color:var(--muted)">· {e(p.model)} · {e(p.reason if not p.available else "ready")}</span></div>')
        if st.button("Re-check providers", key="recheck"):
            ac.refresh_providers()
            st.rerun()
        if not avail:
            empty("No provider available", "Set GEMINI_API_KEY or start Ollama. You can still import answers in the next tab.")
            return
        prompts = repo.list_prompts(pid, active_only=True)
        if not prompts:
            _no_prompts_block(ws, ctx)
            return
        c1, c2, c3 = st.columns(3)
        with c1:
            pname = st.selectbox("Provider", avail, format_func=lambda n: f"{provs[n].label} · {provs[n].model}", key="run_provider")
        with c2:
            samples = st.number_input("Samples per prompt", 1, 10, 1, key="run_samples", help="Repeats show how stable answers are.")
        with c3:
            temp = st.slider("Temperature", 0.0, 1.5, 0.7, 0.1, key="run_temp")
        supports = provs[pname].supports_sources
        gw = None
        try:
            gw = ac.make_gateway(pname)
        except RuntimeError as ex:
            st.error(md(ex))
        planned = len(prompts) * int(samples)
        cap_run, left_today = s.max_requests_per_run, (gw.remaining_today() if gw else 0)
        st.caption(f"{planned} request(s) · run cap {cap_run} · {left_today} left today")
        if planned > min(cap_run, max(left_today, 0)):
            st.warning("Over a request cap: the run will stop early and be saved as partial.")
        grounding = _grounding_control(supports)     # toggle, state chip and buttons sit together, directly above the result
        if supports:       # state chip directly above the buttons
            chip = ('<span class="state-chip on">GROUNDING ON</span>Citation Rate will be measured.' if grounding
                    else '<span class="state-chip off">GROUNDING OFF</span>Citation Rate will show N/A.')
            html_block(f'<div style="margin:.5rem 0 .3rem;font-size:.85rem">{chip}</div>')
        with st.container(key="run_buttons"):
            b1, b2 = st.columns(2)
            go = b1.button("Run measurement", type="primary", key="run_go", disabled=gw is None, width="stretch")
            quick_label = "Quick Test (1 prompt, grounded)" if supports else "Quick Test (1 prompt)"
            quick = b2.button(quick_label, key="run_quick", disabled=gw is None, width="stretch",
                              help=f"Asks only: {prompts[0]['text'][:80]}")
        guard = SpendGuard(repo, ac.plan())
        allowed, why = manual_allowance(guard, 1 if quick else min(planned, cap_run))
        if (go or quick) and not allowed:
            st.error(why)
        elif go or quick:
            bar = st.progress(0.0, text="Starting…")

            def prog(done: int, total: int, text: str) -> None:
                bar.progress(min(done / max(total, 1), 1.0), text=f"{done}/{total}: {text[:70]}")
            try:
                with st.spinner("Asking the model…"):
                    kw = dict(prompt_ids=[prompts[0]["id"]], note_prefix="Quick test (1 prompt); not representative.") if quick else {}
                    res = AIVisibilityService(repo).run(pid, gw, samples_per_prompt=1 if quick else int(samples), temperature=float(temp),
                                                        grounding=True if (quick and supports) else grounding, max_requests=allowed,
                                                        weights=ac.geo_weights(), on_progress=prog, **kw)
                sent = [r for r in repo.list_responses(res.run_id) if not (r["status"] == "error" and r["error"].startswith(("budget", "quota")))]
                costs = [r["cost_usd"] for r in sent if r["cost_usd"] is not None]
                record_manual(guard, requests=len(sent), cost_usd=sum(costs) if costs else None, provider=provs[pname].label,
                              model=provs[pname].model, project_id=pid, note="quick test" if quick else "measurement")
                bar.empty()
                _show_run_result(repo, res, bool(quick))
            except ValidationError as ex:
                bar.empty()
                st.error(md(ex))
            except AIError as ex:
                bar.empty()
                st.error(md(f"{ex.kind}: {ex}"))
            except Exception as ex:        # never leave a raw traceback on screen
                logging.getLogger("argos.ui").exception("measurement run failed")
                bar.empty()
                st.error(f"Unexpected error: {type(ex).__name__}. Nothing was lost; stored responses are in Run history.")


def _import_tab(ws, ctx) -> None:
    repo, pid = ctx.repo, ws["id"]
    with st.container(key="card_import"):
        card_title("Import answers from another AI platform", "ARGOS does not scrape or automate any chatbot website. Paste answers you collected yourself.")
        st.caption("Results are stored as user-provided under the platform name you type, and are never merged with live provider results.")
        platform = st.text_input("Platform you actually used (e.g. ChatGPT free, Perplexity, Claude app)", max_chars=80, key=ac.wkey("imp_platform"))
        shows = st.checkbox("This platform showed source links I can paste (enables citation rate)", key="imp_shows")
        prompts = repo.list_prompts(pid, active_only=True)
        prompt = st.selectbox("Prompt you asked", [p["text"] for p in prompts] + ["(other — type below)"], key="imp_prompt") if prompts else "(other — type below)"
        custom = st.text_input("Prompt text", max_chars=600, key=ac.wkey("imp_custom")) if prompt == "(other — type below)" else prompt
        text = st.text_area("Answer text", height=200, max_chars=50000, key=ac.wkey("imp_text"))
        sources = st.text_area("Source URLs shown by the platform (optional, one per line)", height=80, key=ac.wkey("imp_sources")) if shows else ""
        if "imp_batch" not in st.session_state:
            st.session_state["imp_batch"] = []
        b1, b2 = st.columns([1, 1])
        def _add_to_batch(prompt_text: str) -> None:      # callback: may empty the answer box before it is drawn again
            answer = st.session_state.get(ac.wkey("imp_text"), "")
            if not (answer.strip() and prompt_text.strip()):
                st.session_state["_imp_error"] = True
                return
            urls = str(st.session_state.get(ac.wkey("imp_sources"), "")) if shows else ""
            srcs = [{"uri": u.strip(), "title": ""} for u in urls.splitlines() if u.strip().lower().startswith(("http://", "https://"))]
            st.session_state.setdefault("imp_batch", []).append({"prompt": prompt_text, "text": answer, "sources": srcs})
            st.session_state[ac.wkey("imp_text")] = ""
            st.session_state[ac.wkey("imp_sources")] = ""

        b1.button("Add to batch", key="imp_add", on_click=_add_to_batch, args=(custom,))
        if st.session_state.pop("_imp_error", False):
            st.error("Both a prompt and the answer text are required.")
        batch = st.session_state["imp_batch"]
        if batch:
            st.caption(f"{len(batch)} answer(s) in batch")
            table(["Prompt", "Characters"], [[e(b["prompt"][:80]), str(len(b["text"]))] for b in batch], raw_cols=(0,))
            if b2.button("Import batch", type="primary", key="imp_go"):
                try:
                    res = AIVisibilityService(repo).import_manual(pid, platform, batch, platform_shows_sources=shows, weights=ac.geo_weights())
                    st.session_state["imp_batch"] = []
                    st.session_state["flash"] = f"Imported {res.ok} answer(s) as run #{res.run_id} (user-provided)."
                    st.rerun()
                except ValidationError as ex:
                    st.error(md(ex))
            if st.button("Clear batch", key="imp_clear"):
                st.session_state["imp_batch"] = []
                st.rerun()


def _responses_tab(ws, ctx) -> None:
    repo, pid = ctx.repo, ws["id"]
    runs = [r for r in repo.list_runs(pid, "ai", limit=50)]
    if not runs:
        empty("No runs yet", "Responses appear after a live run or an import.")
        return
    rid = st.selectbox("Run", [r["id"] for r in runs], format_func=lambda i: next(f"#{r['id']} · {r['provider']}/{r['model']} · {r['status']} · {dash.fmt_when(r['started_at'])}" for r in runs if r["id"] == i), key="rv_run")
    es = WorkspaceService(repo).entity_set(pid)
    responses = repo.list_responses(rid)
    mentions = repo.list_mentions([r["id"] for r in responses])
    by_resp: dict[int, dict[int, dict]] = {}
    for m in mentions:
        by_resp.setdefault(m["response_id"], {})[m["brand_id"]] = m
    st.caption(f"{len(responses)} stored response(s). Text below is shown as plain text, exactly as stored.")
    for r in responses[:60]:
        tag = "error" if r["status"] == "error" else r["platform_label"]
        with st.expander(md(f"{r['prompt_text'][:90]} — {tag}")):
            if r["status"] == "error":
                st.code(r["error"], language=None)
                continue
            st.text(r["text"])
            if r["sources"]:
                html_block('<div class="card-foot">Sources returned by the provider: ' + e(", ".join(str(s.get("domain") or s.get("title") or s.get("uri"))[:60] for s in r["sources"][:8])) + "</div>")
            det = by_resp.get(r["id"], {})
            rows = []
            for ent in es.entities:
                m = det.get(ent.id)
                if m:
                    rows.append([e(ent.name), "yes" if m["mentioned"] else "no", "yes" if m["recommended"] else "no",
                                 "n/a" if m["cited"] is None else ("yes" if m["cited"] else "no"), e(m["evidence"][:160])])
            if rows:
                table(["Brand", "Mentioned", "Recommended", "Cited", "Evidence sentence"], rows, raw_cols=(0, 4))
            with st.popover("Label this response (improves detector validation)"):
                for ent in es.entities:
                    a, b = st.columns(2)
                    hm = a.checkbox(f"{ent.name}: mentioned", value=bool(det.get(ent.id, {}).get("mentioned")), key=f"lm_{r['id']}_{ent.id}")
                    hr = b.checkbox("recommended", value=bool(det.get(ent.id, {}).get("recommended")), key=f"lr_{r['id']}_{ent.id}")
                    if st.button(f"Save label for {ent.name}", key=f"ls_{r['id']}_{ent.id}"):
                        repo.save_label(r["id"], ent.id, hm, hr, reviewer="local-user")
                        st.success("Saved")


def _history_tab(ws, ctx) -> None:
    repo, pid = ctx.repo, ws["id"]
    runs = repo.list_runs(pid, "ai", limit=50)
    if not runs:
        empty("No runs yet", "Only runs that actually happened are listed.")
        return
    rows = [[f"#{r['id']}", e(f"{r['provider']} / {r['model']}"), e(r["status"]), e(dash.fmt_when(r["started_at"])), e(r["methodology_version"] or ""), e(r.get("note", "")[:120])] for r in runs]
    table(["Run", "Provider / model", "Status", "Started", "Method", "Note"], rows, raw_cols=(0, 1, 2, 3, 4, 5))
    c1, c2 = st.columns([1, 3])
    with c1:
        pick = st.selectbox("Re-analyse run", [r["id"] for r in runs], key="rean_pick")
    with c2:
        st.caption("Re-runs the deterministic detector on stored text (after adding a competitor or alias) and recomputes scores. No AI calls.")
        if st.button("Re-analyse and re-score", key="rean_go"):
            svc = AIVisibilityService(repo)
            n = svc.reanalyze(pid, pick)
            svc.score_run(pid, pick, weights=ac.geo_weights())
            svc.refresh_recommendations(pid, pick)
            st.success(f"Re-analysed {n} response(s).")
