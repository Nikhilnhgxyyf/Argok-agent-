"""Dashboard: KPI cards, visibility trend, share-of-voice donut, model comparison, competitor table, top issues, history."""
from __future__ import annotations

import streamlit as st

from .. import app_context as ac
from ..components import charts, icons
from ..components.ui import (avatar, card_title, e, empty, html_block, kpi_card, page_head, quality_pill, sev_pill, table)
from ..services import dashboard as dash
from .common import current_workspace, goto

WIDGET_LABELS = {"trend": "Visibility trend", "distribution": "Share of voice", "models": "AI model comparison",
                 "competitors": "Competitor intelligence", "issues": "Top GEO issues", "history": "Recent analysis history"}


def _pct(row, digits=1):
    from ..models import Metric, Quality
    if not row or row.get("value") is None:
        return "N/A"
    return Metric(row["metric_key"], "", row["value"], Quality(row["quality"]), row.get("unit", "rate"), row.get("n", 0)).display(digits)


def _getting_started(repo, pid: int, has_brand: bool) -> None:
    """What to do next, shown until the first measurement exists."""
    has_prompts = bool(repo.list_prompts(pid, active_only=True))
    steps = [("Add your brand", has_brand), ("Choose the questions buyers would ask AI", has_prompts), ("Run or import your first answers", False)]
    with st.container(key="card_start"):
        card_title("Getting started", f"{sum(done for _, done in steps)} of {len(steps)} done")
        items = "".join(f'<li class="{"done" if done else "todo"}"><i>{"✓" if done else n}</i><span>{e(text)}</span></li>'
                        for n, (text, done) in enumerate(steps, 1))
        html_block(f'<ol class="guide">{items}</ol>')
        if not has_brand:
            goto("Add your brand", "brands", key="start_brand")
        elif not has_prompts:
            goto("Add questions", "discovery", key="start_prompts")
        else:
            goto("Run or import answers", "ai_visibility", key="start_run")


def render() -> None:
    ws = current_workspace()
    ctx = ac.get_context()
    repo = ctx.repo

    # ---- header row: title, current view selector, + Add Widget
    h1, h2, h3 = st.columns([3.2, 2.6, 1.2], vertical_alignment="center")
    sources = dash.list_sources(repo, ws["id"])
    with h1:
        page_head("Dashboard", workspace=ws["name"])
    with h2:
        chosen_key = None
        if sources:
            opts = [s["key"] for s in sources]
            labels = {s["key"]: s["label"] for s in sources}
            chosen_key = st.selectbox("Source", opts, format_func=lambda k: labels[k], key="dash_source", label_visibility="collapsed",
                                      help="Each metric is shown for one genuinely tested provider/model; they are never merged.")
    with h3:
        with st.container(key="addwidget"):
            with st.popover("＋ Add Widget", width="stretch"):
                st.caption("Choose the widgets shown on your dashboard.")
                current = ac.dashboard_widgets()
                picked = [k for k in WIDGET_LABELS if st.toggle(WIDGET_LABELS[k], value=k in current, key=f"w_{k}")]
                if sorted(picked) != sorted(current):
                    ac.set_dashboard_widgets(picked)
                    st.rerun()

    vm = dash.build(repo, ws["id"], chosen_key)
    widgets = ac.dashboard_widgets()

    if not vm["has_brand"]:
        empty("No brand yet", "Open Brand Inventory and add the brand you want to track.")
    elif not sources:
        empty("No AI measurements yet", "Run an AI Visibility measurement (Ollama or Gemini), or import answers you copied from another AI platform. "
                                        "Until then, AI metrics show N/A rather than invented numbers.")

    if not vm["has_brand"] or not sources:
        _getting_started(repo, ws["id"], vm["has_brand"])

    # ---- KPI row
    k = vm["kpis"]
    c = st.columns(4)
    with c[0]:
        kpi_card(key="geo_score", icon="score", label="GEO Visibility Score", row=k["geo_score"]["row"], delta=k["geo_score"]["delta"])
    with c[1]:
        kpi_card(key="mention_rate", icon="mention", label="Brand Mention Rate", row=k["mention_rate"]["row"], delta=k["mention_rate"]["delta"], variant="2")
    with c[2]:
        kpi_card(key="citation_rate", icon="citation", label="Citation Rate", row=k["citation_rate"]["row"], delta=k["citation_rate"]["delta"])
    with c[3]:
        kpi_card(key="website_health", icon="health", label="Website Health", row=k["website_health"]["row"], delta=k["website_health"]["delta"], variant="2")
    if vm["source"]:
        st.caption(f"AI metrics: {vm['source']['label']} · measured {dash.fmt_when(vm['source']['measured_at'])}. "
                   "Website Health is a separate technical index and is not part of the GEO score.")

    # ---- middle row
    mids = [w for w in ("trend", "distribution", "models") if w in widgets]
    if mids:
        cols = st.columns([1.5 if w == "trend" else 1 for w in mids])
        for col, w in zip(cols, mids):
            with col, st.container(key=f"card_{w}"):
                if w == "trend":
                    _trend(vm)
                elif w == "distribution":
                    _distribution(vm)
                else:
                    _models(vm)

    # ---- bottom row
    if "competitors" in widgets:
        with st.container(key="card_competitors"):
            _competitors(vm)
    bots = [w for w in ("issues", "history") if w in widgets]
    if bots:
        cols = st.columns(len(bots))
        for col, w in zip(cols, bots):
            with col, st.container(key=f"card_{w}"):
                _issues(vm) if w == "issues" else _history(vm)


def _trend(vm) -> None:
    card_title("Visibility trend", "GEO Visibility Score per stored run (same provider & model)")
    tr = vm["trend"]
    pts = tr["points"] if tr else []
    if not pts:
        empty("No score history", "Scores appear here after you run a measurement.")
        return
    x = [f"#{p['run_id']} · " + dash.fmt_when(p["measured_at"]).replace(" UTC", "") for p in pts]
    fig = charts.area(x, [p["value"] for p in pts], y_title="GEO score (0-100)", ci_low=[p["ci_low"] for p in pts], ci_high=[p["ci_high"] for p in pts])
    st.plotly_chart(fig, width="stretch", theme=None, config={"displayModeBar": False}, key="chart_trend")
    if len(pts) < 2:
        st.caption("Only one measurement so far; a trend needs at least two runs. Nothing is interpolated.")
    else:
        st.caption("Shaded band = 95% cluster-bootstrap interval where available.")


def _distribution(vm) -> None:
    card_title("Share of voice", "Among tracked brands, not market share")
    d = vm["distribution"]
    parts = d["parts"] if d else []
    if not parts:
        empty("Not available", "Needs a run where at least one tracked brand was mentioned.")
        return
    fig = charts.donut([p["name"] for p in parts], [p["value"] for p in parts], center_text=f"{parts[0]['value'] * 100:.0f}%", height=190)
    st.plotly_chart(fig, width="stretch", theme=None, config={"displayModeBar": False}, key="chart_sov")
    rows = ""
    for i, p in enumerate(parts[:6]):
        rows += (f'<div class="r"><span><span class="sw" style="background:{charts.PALETTE[i % len(charts.PALETTE)]}"></span>{e(p["name"])}'
                 f'{" (you)" if p["is_target"] else ""}</span><span class="n">{p["value"] * 100:.1f}%</span></div>')
    html_block(f'<div class="legend">{rows}</div>')


def _models(vm) -> None:
    card_title("AI model comparison", "GEO score by the platform actually tested")
    items = [m for m in vm["model_comparison"] if m["row"] and m["row"]["value"] is not None]
    if not items:
        empty("No comparison yet", "Run measurements on one or more providers to compare them side by side.")
        return
    fig = charts.bars([m["label"] for m in items], [m["row"]["value"] for m in items], height=215)
    st.plotly_chart(fig, width="stretch", theme=None, config={"displayModeBar": False}, key="chart_models")
    st.caption("Different providers answer differently; each bar is that provider only. No result is relabelled as ChatGPT, Perplexity, etc.")


def _competitors(vm) -> None:
    card_title("Competitor intelligence", "Latest run · mention, recommendation, share of voice")
    rows = vm["competitors"]
    if not rows:
        empty("No tracked brands", "Add competitors in Brand Inventory.")
        return
    out = []
    for r in rows:
        name = f'{avatar(r["name"])}<b>{e(r["name"])}</b>{" <span class=pill flat>you</span>" if r["is_target"] else ""}<span class="sm">{e(r["domain"] or "domain not set")}</span>'
        out.append([name, _pct(r["mention"]), _pct(r["recommendation"]), _pct(r["sov"]), _pct(r["prominence"], 2)])
    table(["Brand", "Mention rate", "Recommendation rate", "Share of voice", "Prominence"], out, raw_cols=(0,))
    st.caption("Authority metrics (DR, backlinks, referring domains) are intentionally not shown: ARGOS has no free source for them, so they would be N/A.")


def _issues(vm) -> None:
    card_title("Top GEO issues", "Open recommendations, highest severity first")
    if not vm["issues"]:
        empty("No open issues", "Run an AI visibility measurement or a website audit to generate evidence-based recommendations.")
        return
    rows = [[f'{sev_pill(i["severity"])}', f'<b>{e(i["title"])}</b><span class="sm">{e(i["area"].replace("_", " "))}</span>'] for i in vm["issues"]]
    table(["Severity", "Issue"], rows, raw_cols=(0, 1))


def _history(vm) -> None:
    card_title("Recent analysis history", "Stored runs")
    if not vm["history"]:
        empty("No runs yet", "History only contains runs that actually happened.")
        return
    rows = [[e(h["what"]) + f'<span class="sm">{e(h["detail"])}</span>', e(h["status"]), e(dash.fmt_when(h["when"]))] for h in vm["history"]]
    table(["Analysis", "Status", "When"], rows, raw_cols=(0, 1, 2))
