"""AI Visibility: run a measurement on a real provider you configured, or import answers you copied from another platform.

Every result is labelled with the provider/model that really produced it. Model text is shown as plain text only.
"""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..ai.base import AIError
from ..components.ui import card_title, e, empty, html_block, page_head, quality_pill, table
from ..services import dashboard as dash
from ..services.ai_visibility import AIVisibilityService
from ..services.workspace import ValidationError, WorkspaceService
from .common import current_workspace, require_brand


def render() -> None:
    ws = current_workspace()
    ctx = ac.get_context()
    repo = ctx.repo
    pid = ws["id"]
    require_brand(ws)
    page_head("AI Visibility", workspace=ws["name"], sub="Measures how often AI answers mention, recommend and cite your brand. Results are labelled with the platform actually tested.")
    tab_run, tab_import, tab_resp, tab_hist = st.tabs(["Run measurement", "Import answers", "Review responses", "Run history"])
    with tab_run:
        _run_tab(ws, ctx)
    with tab_import:
        _import_tab(ws, ctx)
    with tab_resp:
        _responses_tab(ws, ctx)
    with tab_hist:
        _history_tab(ws, ctx)


def _run_tab(ws, ctx) -> None:
    repo, pid, s = ctx.repo, ws["id"], ctx.settings
    provs = ac.get_providers()
    with st.container(key="card_run"):
        card_title("Run on a live provider", "Ollama runs locally and is free; Gemini uses your own API key and quota")
        names = list(provs)
        avail = [n for n in names if provs[n].available]
        for n in names:
            p = provs[n]
            html_block(f'<div style="font-size:.82rem;margin:.15rem 0"><span class="dot {"on" if p.available else "off"}"></span><b>{e(p.label)}</b> '
                       f'<span style="color:#8d89a8">· {e(p.model)} · {e(p.reason if not p.available else "ready")}</span></div>')
        if st.button("Re-check providers", key="recheck"):
            ac.refresh_providers()
            st.rerun()
        if not avail:
            empty("No provider is available", "Start Ollama locally (`ollama serve`, then `ollama pull " + s.ollama_model + "`) or set GEMINI_API_KEY in your environment. "
                                              "You can still import answers you copied from any AI platform in the next tab.")
            return
        prompts = repo.list_prompts(pid, active_only=True)
        if not prompts:
            empty("No active prompts", "Add prompts in Discovery first.")
            return
        c1, c2, c3 = st.columns(3)
        with c1:
            pname = st.selectbox("Provider", avail, format_func=lambda n: f"{provs[n].label} · {provs[n].model}", key="run_provider")
        with c2:
            samples = st.number_input("Samples per prompt", 1, 10, 1, key="run_samples", help="Repeating a prompt shows how stable answers are; repeats of one prompt are not independent.")
        with c3:
            temp = st.slider("Temperature", 0.0, 1.5, 0.7, 0.1, key="run_temp")
        grounding = False
        if provs[pname].supports_sources:
            grounding = st.checkbox("Enable Google Search grounding (returns sources → enables citation rate; may use extra quota)", value=False, key="run_ground")
        planned = len(prompts) * int(samples)
        gw = None
        try:
            gw = ac.make_gateway(pname)
        except RuntimeError as ex:
            st.error(str(ex))
        cap_run, left_today = s.max_requests_per_run, (gw.remaining_today() if gw else 0)
        st.caption(f"{planned} request(s) planned · per-run cap {cap_run} · {left_today} left today for this provider (daily cap {s.max_requests_per_day}).")
        if planned > min(cap_run, max(left_today, 0)):
            st.warning("The plan exceeds a request cap; the run will stop early and be saved as partial.")
        if st.button("Run measurement", type="primary", key="run_go", disabled=gw is None):
            bar = st.progress(0.0, text="Starting…")

            def prog(done: int, total: int, text: str) -> None:
                bar.progress(min(done / max(total, 1), 1.0), text=f"{done}/{total}: {text[:70]}")
            try:
                with st.spinner("Asking the model…"):
                    res = AIVisibilityService(repo).run(pid, gw, samples_per_prompt=int(samples), temperature=float(temp), grounding=grounding,
                                                        max_requests=cap_run, weights=ac.geo_weights(), on_progress=prog)
                bar.empty()
                if res.status == "failed":
                    st.error("The run produced no usable responses. " + (res.stopped_reason or "; ".join(res.messages[:2])))
                else:
                    st.success(f"Run #{res.run_id} {res.status}: {res.ok} ok, {res.errors} error(s)." + (f" Stopped: {res.stopped_reason}" if res.stopped_reason else ""))
                if res.excluded_branded:
                    st.info(f"{res.excluded_branded} response(s) to prompts that name your brand were excluded from headline metrics.")
            except ValidationError as ex:
                bar.empty()
                st.error(str(ex))
            except AIError as ex:
                bar.empty()
                st.error(f"{ex.kind}: {ex}")


def _import_tab(ws, ctx) -> None:
    repo, pid = ctx.repo, ws["id"]
    with st.container(key="card_import"):
        card_title("Import answers from another AI platform", "ARGOS does not scrape or automate any chatbot website. Paste answers you collected yourself.")
        st.caption("Results are stored as user-provided under the platform name you type, and are never merged with live provider results.")
        platform = st.text_input("Platform you actually used (e.g. ChatGPT free, Perplexity, Claude app)", max_chars=80, key="imp_platform")
        shows = st.checkbox("This platform showed source links I can paste (enables citation rate)", key="imp_shows")
        prompts = repo.list_prompts(pid, active_only=True)
        prompt = st.selectbox("Prompt you asked", [p["text"] for p in prompts] + ["(other — type below)"], key="imp_prompt") if prompts else "(other — type below)"
        custom = st.text_input("Prompt text", value="" if prompt != "(other — type below)" else "", max_chars=600, key="imp_custom") if prompt == "(other — type below)" else prompt
        text = st.text_area("Answer text", height=200, max_chars=50000, key="imp_text")
        sources = st.text_area("Source URLs shown by the platform (optional, one per line)", height=80, key="imp_sources") if shows else ""
        if "imp_batch" not in st.session_state:
            st.session_state["imp_batch"] = []
        b1, b2 = st.columns([1, 1])
        if b1.button("Add to batch", key="imp_add"):
            if text.strip() and custom.strip():
                srcs = [{"uri": u.strip(), "title": ""} for u in sources.splitlines() if u.strip().lower().startswith(("http://", "https://"))]
                st.session_state["imp_batch"].append({"prompt": custom, "text": text, "sources": srcs})
                st.rerun()
            else:
                st.error("Both a prompt and the answer text are required.")
        batch = st.session_state["imp_batch"]
        if batch:
            st.caption(f"{len(batch)} answer(s) in batch")
            table(["Prompt", "Characters"], [[e(b["prompt"][:80]), str(len(b["text"]))] for b in batch], raw_cols=(0,))
            if b2.button("Import batch", type="primary", key="imp_go"):
                try:
                    res = AIVisibilityService(repo).import_manual(pid, platform, batch, platform_shows_sources=shows, weights=ac.geo_weights())
                    st.session_state["imp_batch"] = []
                    st.success(f"Imported {res.ok} answer(s) as run #{res.run_id} (user-provided).")
                    st.rerun()
                except ValidationError as ex:
                    st.error(str(ex))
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
        with st.expander(f"{r['prompt_text'][:90]} — {tag}"):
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
