"""Chunk Extractability scorer and Pre-Publish Draft Simulator (Website Intelligence sub-tab)."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components import gate
from ..components.ui import card_title, e, empty, md, table
from ..config import FEATURE_EXTRACTABILITY, FEATURE_PREPUBLISH
from ..engines import extractability as ex
from ..services.diagnostics import DraftService
from ..services.page_fetch import fetch_page_html
from ..services.workspace import ValidationError

MAX_DRAFT_CHARS = 60_000


def render(ws: dict) -> None:
    if not gate.require(FEATURE_EXTRACTABILITY, key="extract"):
        return
    ctx = ac.get_context()
    repo, pid = ctx.repo, ws["id"]
    svc = DraftService(repo)
    sim_ok = ac.feature(FEATURE_PREPUBLISH)
    with st.container(key="card_extract"):
        card_title("Score a page or draft", "How easy each passage is to quote on its own. A readability proxy, not a citation prediction.")
        mode = st.radio("Source", ["Paste text or HTML", "Fetch a URL"], horizontal=True, key="ex_mode", label_visibility="collapsed")
        content, kind = "", "auto"
        if mode == "Paste text or HTML":
            content = st.text_area("Draft (Markdown, plain text or HTML)", height=240, max_chars=MAX_DRAFT_CHARS, key=ac.wkey("ex_text"),
                                   placeholder="# Acme Newsletter Tool\n\nAcme is …")
        else:
            url = st.text_input("Public page URL", max_chars=300, key=ac.wkey("ex_url"), placeholder="https://example.com/pricing")
            st.caption("Fetched once, politely: robots.txt is checked first and private addresses are refused.")
            if st.button("Fetch page", key="ex_fetch", disabled=not url.strip()):
                try:
                    with st.spinner("Fetching…"):
                        st.session_state["ex_html"] = (url.strip(), fetch_page_html(url, ctx.settings))
                except ValidationError as err:
                    st.session_state.pop("ex_html", None)
                    st.error(md(err))
            fetched_url, fetched = st.session_state.get("ex_html") or ("", "")
            content, kind = (fetched if fetched_url == url.strip() else ""), "html"
            if content:
                st.caption(f"Fetched {len(content):,} characters.")
        c1, c2 = st.columns(2)
        score_go = c1.button("Score extractability", type="primary", key="ex_go", disabled=not content.strip())
        sim_go = c2.button("Simulate against my prompts", key="ex_sim", disabled=not content.strip() or not sim_ok,
                           help=None if sim_ok else "Pre-Publish Simulator is included from Growth.")
        if score_go:
            st.session_state["ex_res"] = ("score", pid, svc.score(pid, content, kind=kind))
        if sim_go:
            st.session_state["ex_res"] = ("sim", pid, svc.simulate(pid, content, kind=kind))
        if not sim_ok:
            st.caption("🔒 Pre-Publish Simulator is included from Growth.")
        res = st.session_state.get("ex_res")
        if res and res[1] == pid:
            _show(res[2].extract if res[0] == "sim" else res[2])
            if res[0] == "sim":
                _show_sim(res[2])


def _show(rep: ex.ExtractReport) -> None:
    if rep.score is None:
        empty("No readable text", "; ".join(rep.issues) or "Nothing to score.")
        return
    k = st.columns(3)
    k[0].metric("Extractability", f"{rep.score:.0f} / 100")
    k[1].metric("Chunks", len(rep.chunks))
    k[2].metric("Words", f"{rep.word_count:,}")
    st.caption("Estimated · " + ", ".join(f"{n.replace('_', ' ')} {rep.components[n]:.0%}" for n in rep.components_used)
               + ("" if "schema" in rep.components_used else " · schema not measured for pasted text"))
    for i in rep.issues[:8]:
        st.warning(i)
    for sg in rep.suggestions[:6]:
        st.info(sg)
    weak = rep.weakest_chunks
    if weak:
        st.markdown("**Weakest passages**")
        table(["Heading", "Score", "Words", "Main issue"], [[e(c.heading or "(no heading)"), f"{c.score:.0f}", str(c.words), e(c.issues[0] if c.issues else "—")] for c in weak],
              raw_cols=(0, 1, 2, 3))
    if rep.answer_blocks:
        st.markdown("**Suggested FAQ / answer blocks** (copy and edit before publishing)")
        for i, b in enumerate(rep.answer_blocks[:10]):
            with st.expander(b.question):
                st.code(f"Q: {b.question}\nA: {b.answer}", language=None)
                st.caption(("From your page. " if b.origin == "page" else "From your ground-truth facts. ") + b.note)
        st.markdown("**FAQPage structured data (JSON-LD)**")
        st.code('<script type="application/ld+json">\n' + ex.faq_jsonld(rep.answer_blocks[:10]) + "\n</script>", language="html")
    st.caption(rep.note)


def _show_sim(sim: ex.PrepublishReport) -> None:
    st.markdown("**Does the draft answer your tracked prompts?**")
    if sim.matches:
        label = {"covered": "Covered", "partial": "Partly", "missing": "Missing"}
        table(["Prompt", "Match", "Best passage"], [[e(m.prompt[:90]), e(f"{label[m.verdict]} ({m.overlap:.0%})"), e((m.best_heading or m.best_excerpt)[:90] or "—")] for m in sim.matches[:40]],
              raw_cols=(0, 1, 2))
    else:
        st.caption("No prompts in this workspace yet.")
    if sim.fact_flags:
        st.markdown("**Conflicts with your facts**")
        for f in sim.fact_flags:
            st.warning(md(f"“{f['evidence']}” contains {f['matched']} for fact '{f['fact']}' ({f['status'].replace('_', ' ')})."))
    st.caption(sim.note)
