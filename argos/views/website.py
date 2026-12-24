"""Website Intelligence: safe, polite crawl (robots.txt, rate limits, SSRF-guarded) and a technical-health audit.
Kept separate from AI visibility."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components import charts
from ..components.ui import md, card_title, e, empty, html_block, kpi_card, page_head, quality_pill, sev_pill, table
from ..services import dashboard as dash
from ..services.site_audit import SiteAuditService
from ..services.workspace import ValidationError
from . import extract_panel, funnel_panel
from .common import current_workspace, require_brand


def render() -> None:
    ws = current_workspace()
    brand = require_brand(ws)
    page_head("Website Intelligence", workspace=ws["name"], sub="Technical readiness for search and AI crawlers. Separate from AI visibility.")
    t_audit, t_ex, t_fun = st.tabs(["Site audit", "Chunk scorer & draft simulator", "Crawl-to-Citation"])
    with t_audit:
        _audit_tab(ws, brand)
    with t_ex:
        extract_panel.render(ws)
    with t_fun:
        funnel_panel.render(ws, key_prefix="web")


def _audit_tab(ws, brand) -> None:
    ctx = ac.get_context()
    repo, s, pid = ctx.repo, ctx.settings, ws["id"]

    with st.container(key="card_audit_run"):
        card_title("Run a website audit", "Respects robots.txt and rate limits")
        default_url = f"https://{brand['domain']}/" if brand["domain"] else ""
        url = st.text_input("Start URL", value=default_url, placeholder="https://example.com/", max_chars=300, key=ac.wkey("aud_url"))
        c1, c2, c3, c4 = st.columns(4)
        pages = c1.number_input("Max pages", 1, 500, s.crawl_max_pages, key="aud_pages")
        depth = c2.number_input("Max depth", 0, 10, s.crawl_max_depth, key="aud_depth")
        sitemap = c3.checkbox("Seed from sitemap", value=True, key="aud_sm")
        ext = c4.checkbox("Check external links", value=False, key="aud_ext", help="Sends HEAD/GET requests to other sites; off by default.")
        st.caption(f"Delay {s.crawl_delay_s:g}s · user-agent `{s.crawl_user_agent}` · only audit sites you may crawl.")
        if st.button("Run audit", type="primary", key="aud_go", disabled=not url.strip()):
            bar = st.progress(0.0, text="Starting…")

            def prog(done: int, total: int, u: str) -> None:
                bar.progress(min(done / max(total, 1), 1.0), text=f"{done}/{total}: {u[:80]}")
            try:
                with st.spinner("Crawling politely…"):
                    res = SiteAuditService(repo, s).run(pid, url.strip(), max_pages=int(pages), max_depth=int(depth), check_external=ext,
                                                        use_sitemap=sitemap, on_progress=prog)
                bar.empty()
                if res.status == "failed":
                    st.error("No pages could be audited.")
                    st.warning(md(res.message or "; ".join(res.notes[:2]) or "The site did not return readable pages."))
                else:
                    st.success(f"Audit #{res.run_id} {res.status}: {res.pages} page(s), {res.issues} issue(s)." + (f" Stopped: {res.stopped_reason}." if res.stopped_reason not in ("", "complete") else ""))
                    if res.message:
                        st.warning(md(res.message))
            except ValidationError as ex:
                bar.empty()
                st.error(md(ex))

    run = repo.latest_run(pid, "site", status=("completed", "partial", "failed"))
    audit = repo.get_site_audit(run["id"]) if run else None
    if not audit:
        empty("No website audit yet", "Run an audit above. Until then Website Health is N/A.")
        return
    health = audit["health"]
    bm = (audit.get("stats") or {}).get("block_message")
    if bm:
        st.warning(md(bm))
    st.caption(f"Latest audit #{run['id']} ({run['status']}) · {md(audit['start_url'])} · {dash.fmt_when(run.get('finished_at') or run['started_at'])} · {audit['pages_crawled']} page(s)"
               + (" · stopped at limits" if audit["truncated"] else ""))
    stats_rows = repo.list_scores(pid, run_id=run["id"], metric_key="website_health", scope="site")
    k1, k2, k3 = st.columns(3)
    with k1:
        kpi_card(key="site_health", icon="health", label="Website Health", row=stats_rows[-1] if stats_rows else None, digits=1)
    with k2:
        html_block(f'<div class="kpi" style="padding:.4rem .2rem"><div class="lbl">robots.txt</div><div class="val"><span class="num" style="font-size:1.2rem">{e(audit["robots"].get("status", "unknown"))}</span></div>'
                   f'<div class="sub">{e(audit["robots"].get("note", ""))}</div></div>')
    with k3:
        sm = audit["sitemap"]
        html_block(f'<div class="kpi" style="padding:.4rem .2rem"><div class="lbl">Sitemap</div><div class="val"><span class="num" style="font-size:1.2rem">{"found" if sm.get("found") else "not found"}</span></div>'
                   f'<div class="sub">{e(health.get("note", "")[:120])}</div></div>')

    t1, t2, t3, t4 = st.tabs(["Health checks", "Issues", "Pages", "AI crawler access"])
    with t1:
        rows = []
        for c in health.get("checks", []):
            if not c["applicable"]:
                rows.append([e(c["label"]), '<span class="na">N/A</span>', "0", "—", e(f"weight {c['weight']}")])
                continue
            rows.append([e(c["label"]), f"{c['rate'] * 100:.0f}%", f"{c['passed']}/{c['applicable']}", quality_pill("measured"), e(f"weight {c['weight']}")])
        table(["Check", "Pass rate", "Passed", "Quality", "Weight"], rows, raw_cols=(0, 1, 2, 3, 4))
        st.caption("Pass rates are counted over the crawled sample. The weighted composite is Estimated: weights are conventions, not validated.")
    with t2:
        issues = [{**i, "url": i.get("url", "site")} for i in audit["site_issues"]]
        pages = repo.list_pages(run["id"])
        for p in pages:
            for i in p.get("issues") or []:
                if isinstance(i, dict):
                    issues.append({**i, "url": p["url"]})
        order = {"error": 0, "warning": 1, "info": 2}
        issues.sort(key=lambda i: (order.get(i.get("severity"), 3), i.get("message", "")))
        if not issues:
            empty("No issues found", "In the crawled sample.")
        else:
            sev = st.multiselect("Severity", ["error", "warning", "info"], default=["error", "warning"], key="iss_sev")
            shown = [i for i in issues if i.get("severity") in sev][:300]
            table(["Severity", "Issue", "URL"], [[sev_pill(i.get("severity", "info")), e(i.get("message", i.get("code", ""))), e(i["url"][:90])] for i in shown], raw_cols=(0, 1, 2))
            st.caption(f"Showing {len(shown)} of {len(issues)}.")
    with t3:
        pages = repo.list_pages(run["id"])
        table(["URL", "Status", "Title", "Words", "Indexable", "Depth"],
              [[e(p["url"][:70]), str(p["status_code"] or ""), e((p["title"] or "—")[:60]), str(p["word_count"]), "yes" if p["indexable"] else "no", str(p["depth"] if p["depth"] is not None else "")] for p in pages[:300]],
              raw_cols=(0, 1, 2, 3, 4, 5))
    with t4:
        ai = audit["ai_access"]
        if not ai:
            empty("No data", "")
        else:
            rows = []
            for a in ai:
                state = "unknown" if a["allowed"] is None else ("allowed" if a["allowed"] else "disallowed")
                rows.append([e(a["token"]), e(a["vendor"]), e(a["purpose"]), e(state), e(a["basis"].replace("_", " "))])
            table(["Crawler token", "Vendor", "Purpose", "robots.txt policy", "Basis"], rows, raw_cols=(0, 1, 2, 3, 4))
        st.caption("This is what robots.txt asks for, not proof of what any crawler did.")
