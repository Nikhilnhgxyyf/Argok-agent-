"""Settings: provider status, limits and usage, score weights, detector validation, data, about."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import streamlit as st

from .. import __version__
from .. import app_context as ac
from ..components.ui import card_title, e, empty, html_block, page_head, table
from ..methodology import DEFAULT_WEIGHTS, WEIGHT_KEYS, WeightError, methodology_version, normalize_weights
from ..services.validation import detector_validation
from .common import current_workspace

CREDITS = [("Nikhil Sonar", "CS Student, SIEM"), ("Devashish Swami", "AI Student, SIEM"), ("Tushar Ahire", "IT Student, SIEM")]


def render() -> None:
    ws = current_workspace()
    ctx = ac.get_context()
    repo, s = ctx.repo, ctx.settings
    page_head("Settings", workspace=ws["name"])
    t1, t2, t3, t4, t5 = st.tabs(["Providers & limits", "Scoring", "Detector validation", "Data", "About"])

    with t1:
        with st.container(key="card_providers"):
            card_title("AI providers", "Configured through environment variables (.env). Keys are never shown or stored in the database.")
            for name, p in ac.get_providers().items():
                html_block(f'<div style="margin:.3rem 0"><span class="dot {"on" if p.available else "off"}"></span><b>{e(p.label)}</b> '
                           f'<span style="color:#8d89a8">· model {e(p.model)} · {"ready" if p.available else e(p.reason)}</span></div>')
            if st.button("Re-check providers", key="set_recheck"):
                ac.refresh_providers()
                st.rerun()
            st.caption("Ollama availability is probed locally (no quota). Gemini is never probed — that would spend quota; it is reported ready when a key is set.")
        with st.container(key="card_limits"):
            card_title("Request limits & usage", "Caps protect your free quota")
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            rows = []
            for name in ac.get_providers():
                used = int(repo.get_setting(f"ai_calls:{day}:{name}", "0") or 0)
                rows.append([e(name), f"{used} / {s.max_requests_per_day}", str(s.max_requests_per_run), str(s.gemini_rpm) if name == "gemini" else "local"])
            table(["Provider", "Calls today (UTC)", "Per-run cap", "Requests/min"], rows, raw_cols=(0, 1, 2, 3))
            usage = repo.usage_summary()
            if usage:
                st.markdown("**Stored live usage (all time)**")
                table(["Provider", "Model", "Requests", "Errors", "Tokens in", "Tokens out", "Cost (USD)"],
                      [[e(u["provider"]), e(u["model"]), str(u["requests"]), str(u["errors"] or 0), str(u["tokens_in"] or "n/a"), str(u["tokens_out"] or "n/a"),
                        f"{u['cost_usd']:.4f}" if u["cost_usd"] else "n/a (no prices configured)"] for u in usage], raw_cols=(0, 1, 2, 3, 4, 5, 6))
            st.caption("Change caps with ARGOS_MAX_REQUESTS_PER_RUN / ARGOS_MAX_REQUESTS_PER_DAY / GEMINI_RPM in .env. Cost is shown only if GEMINI_PRICE_IN_PER_M / GEMINI_PRICE_OUT_PER_M are set.")

    with t2:
        with st.container(key="card_weights"):
            card_title("GEO score weights", "Convention weights — not scientifically validated")
            cur = ac.geo_weights() or DEFAULT_WEIGHTS
            st.caption("Weights are normalised to sum to 1. Components with no data are dropped and the rest renormalised. Changing weights creates a new methodology "
                       "version; trends are only compared within one version.")
            vals = {}
            cols = st.columns(len(WEIGHT_KEYS))
            for col, k in zip(cols, WEIGHT_KEYS):
                vals[k] = col.number_input(k.capitalize(), 0.0, 10.0, float(cur.get(k, DEFAULT_WEIGHTS[k])), 0.05, key=f"wt_{k}")
            try:
                norm = normalize_weights(vals)
                st.caption("Effective: " + ", ".join(f"{k} {v:.2f}" for k, v in norm.items()) + f" → methodology `{methodology_version(vals)}`")
                a, b = st.columns(2)
                if a.button("Save weights", key="wt_save"):
                    ac.set_geo_weights(None if methodology_version(vals) == "geo-v1" else vals)
                    st.success("Saved. New runs (and re-analysis) use these weights.")
                if b.button("Reset to defaults", key="wt_reset"):
                    ac.set_geo_weights(None)
                    st.rerun()
            except WeightError as ex:
                st.error(str(ex))

    with t3:
        with st.container(key="card_validation"):
            card_title("Detector validation", "How well rule-based detection agrees with your own labels")
            v = detector_validation(repo, ws["id"])
            st.caption("Label responses in AI Visibility → Review responses. Until enough labels exist, detector accuracy is unknown.")
            for w in v["warnings"]:
                st.warning(w)
            if v["n"]:
                rows = []
                for fld, m in v["fields"].items():
                    f = lambda x: "N/A" if x is None else f"{x:.2f}"  # noqa: E731
                    rows.append([e(fld), str(m.get("n", v["n"])), f(m.get("precision")), f(m.get("recall")), f(m.get("f1")), f(m.get("kappa"))])
                table(["Field", "Labels", "Precision", "Recall", "F1", "Cohen's κ"], rows, raw_cols=(0, 1, 2, 3, 4, 5))

    with t4:
        with st.container(key="card_data"):
            card_title("Data", "Stored locally")
            db = s.database_url
            st.code(db.split("///")[-1] if db.startswith("sqlite") else "external database (URL hidden)", language=None)
            st.caption(f"Response cache entries: {repo.cache_size()} (TTL {s.cache_ttl_hours}h).")
            if st.button("Purge expired cache", key="cache_purge"):
                st.success(f"Removed {repo.cache_purge()} entr(ies).")
            st.caption("Use the Reports page to export. To back up, copy the SQLite file while ARGOS is stopped.")
            with st.expander("Delete this workspace"):
                st.warning("Deletes the workspace and all its stored runs, responses and scores. This cannot be undone.")
                if st.text_input(f'Type the workspace name ("{ws["name"]}") to confirm', key="del_confirm") == ws["name"]:
                    if st.button("Delete workspace permanently", key="del_go"):
                        repo.delete_project(ws["id"])
                        st.session_state.pop(ac.ACTIVE_KEY, None)
                        st.rerun()

    with t5:
        with st.container(key="card_about"):
            card_title("About ARGOS", f"Version {__version__}")
            st.markdown("ARGOS is an open-source, local-first AI Search & GEO intelligence tool. It measures how AI answers treat a brand, audits website technical health, "
                        "and never fabricates authority metrics.")
            st.markdown("**Team — Flamingo Group**")
            html_block("".join(f'<div style="margin:.2rem 0"><b>{e(n)}</b> <span style="color:#8d89a8">· {e(r)}</span></div>' for n, r in CREDITS))
            st.caption("Website crawling reuses MIT-licensed modules from Open SEO Crawler (see argos/vendor/open_seo_crawler/UPSTREAM.md for the pinned commit).")
