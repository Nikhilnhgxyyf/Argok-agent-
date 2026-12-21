"""Settings: provider status, limits and usage, score weights, detector validation, data, about."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import streamlit as st

from .. import __version__
from .. import app_context as ac
from ..components.ui import card_title, e, empty, html_block, page_head, table
from ..config import (ALL_FEATURES, FEATURE_LABELS, TIER_PLANS, describe_database, is_local_sqlite, minimum_tier_for,
                      resolve_plan)
from ..methodology import DEFAULT_WEIGHTS, WEIGHT_KEYS, WeightError, methodology_version, normalize_weights
from ..services import backup as backup_svc
from ..services.validation import detector_validation
from . import plan_panels
from .common import current_workspace

CREDITS = [("Nikhil Sonar", "CS Student, SIEM"), ("Devashish Swami", "AI Student, SIEM"), ("Tushar Ahire", "IT Student, SIEM")]


def render() -> None:
    ws = current_workspace()
    ctx = ac.get_context()
    repo, s = ctx.repo, ctx.settings
    page_head("Settings", workspace=ws["name"])
    t1, tp, t2, t3, tb, t4, t5 = st.tabs(["Providers & limits", "Plan", "Scoring", "Detector validation", "Backup", "Data", "About"])

    with t1:
        with st.container(key="card_providers"):
            card_title("AI providers", "Configured through environment variables (.env). Keys are never shown or stored in the database.")
            for name, p in ac.get_providers().items():
                html_block(f'<div style="margin:.3rem 0"><span class="dot {"on" if p.available else "off"}"></span><b>{e(p.label)}</b> '
                           f'<span style="color:var(--muted)">· model {e(p.model)} · {"ready" if p.available else e(p.reason)}</span></div>')
            if st.button("Re-check providers", key="set_recheck"):
                ac.refresh_providers()
                st.rerun()
            st.caption("Gemini is never probed (it would spend quota); it shows ready when a key is set.")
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
            st.caption("Caps are set in .env or secrets (ARGOS_MAX_REQUESTS_PER_RUN, ARGOS_MAX_REQUESTS_PER_DAY, GEMINI_RPM).")

    with tp:
        _plan_tab(ctx, ws)

    with tb:
        _backup_card(ctx, ws)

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
            card_title("Storage", "Where your workspaces live")
            db = s.database_url
            st.code(describe_database(db), language=None)
            if is_local_sqlite(db):
                st.warning("This is a local file. On free hosts such as Streamlit Community Cloud the disk is wiped when the app reboots or is redeployed, "
                           "so download a backup regularly (below) or set `DATABASE_URL` to a hosted PostgreSQL database (see docs/DEPLOY.md).")
            else:
                st.success("A hosted database is configured, so workspaces survive restarts of this app.")
            st.caption(f"Response cache entries: {repo.cache_size()} (TTL {s.cache_ttl_hours}h).")
            if st.button("Purge expired cache", key="cache_purge"):
                st.success(f"Removed {repo.cache_purge()} entr(ies).")
        with st.container(key="card_danger"):
            with st.expander("Delete this workspace"):
                st.warning("Deletes the workspace and all its stored runs, responses and scores. This cannot be undone. Download a backup first.")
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
            html_block("".join(f'<div style="margin:.2rem 0"><b>{e(n)}</b> <span style="color:var(--muted)">· {e(r)}</span></div>' for n, r in CREDITS))
            st.caption("Crawler checks reuse MIT-licensed Open SEO Crawler modules.")


TIER_ORDER = ["starter", "growth", "scale"]


def _tier_label(k: str) -> str:
    p = TIER_PLANS[k]
    return f"{p.label} · Tier {p.number}" if k != "scale" else f"Scale · {p.label}"


def _on_tier_change() -> None:
    ac.set_tier(st.session_state["tier_pick"])


def _plan_tab(ctx, ws) -> None:
    repo = ctx.repo
    plan = ac.plan()
    with st.container(key="card_plan"):
        card_title("Subscription tier", "Demo selector until billing is connected")
        locked = ac.tier_locked()
        if st.session_state.get("tier_pick") != plan.key:
            st.session_state["tier_pick"] = plan.key
        st.radio("Tier", TIER_ORDER, format_func=_tier_label, horizontal=True, key="tier_pick", on_change=_on_tier_change,
                 disabled=locked, label_visibility="collapsed")
        if locked:
            st.info("The tier is fixed by this deployment (ARGOS_LOCK_TIER), so the selector is off.")
        st.caption("A tier unlocks features and sets limits. It never changes how scores are calculated, and lowering it never deletes data.")
        pill = lambda on: ('<span class="pill q-measured">Included</span>' if on else '<span class="pill q-unavailable">🔒 Locked</span>')  # noqa: E731
        rows = []
        for f in ALL_FEATURES:
            need = minimum_tier_for(f)
            rows.append([e(FEATURE_LABELS[f]), pill(plan.has(f)), e(need.label if need else "")])
        table(["Feature", f"On {plan.label}", "From"], rows, raw_cols=(0, 1, 2))
    with st.container(key="card_limits_plan"):
        card_title("Plan limits", "Limits apply when you add things; existing items are never removed")
        n_ws = len(repo.list_projects())
        n_comp = len(repo.list_brands(ws["id"], role="competitor"))
        n_pr = len(repo.list_prompts(ws["id"]))
        table(["Limit", "Used", "Allowed"], [["Workspaces", str(n_ws), str(plan.max_workspaces)], ["Competitors (this workspace)", str(n_comp), str(plan.max_competitors)],
                                            ["Prompts (this workspace)", str(n_pr), str(plan.max_prompts)], ["Autopilot agents per workspace", "–", str(plan.max_agents)]])
        st.caption("Restoring a backup is never blocked by plan limits, so you can always recover your own data.")
    plan_panels.caps_card("set")


def _backup_card(ctx, ws) -> None:
    repo = ctx.repo
    with st.container(key="card_backup"):
        card_title("Backup & restore", "Keep your workspaces, prompts, responses and history safe")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
        safe = "".join(ch if ch.isalnum() else "-" for ch in ws["name"]).strip("-").lower() or "workspace"
        c1, c2, c3 = st.columns(3)
        c1.download_button("Export this workspace (.json)", lambda: backup_svc.export_json(repo, [ws["id"]]), file_name=f"argos-backup-{safe}-{stamp}.json",
                           mime="application/json", key="bk_json_one", width="stretch")
        c2.download_button("Export all workspaces (.json)", lambda: backup_svc.export_json(repo), file_name=f"argos-backup-all-{stamp}.json",
                           mime="application/json", key="bk_json_all", width="stretch")
        if is_local_sqlite(ctx.settings.database_url):
            c3.download_button("Download database (.db)", lambda: backup_svc.export_sqlite_bytes(repo), file_name=f"argos-{stamp}.db",
                               mime="application/octet-stream", key="bk_db", width="stretch")
        else:
            c3.caption("A .db snapshot exists only for local SQLite; use JSON or your database provider's backups.")
        st.caption("Backups contain your workspace data only. API keys and passwords are never stored in the database or in backups.")
        st.markdown("**Restore a backup**")
        up = st.file_uploader("Choose a backup (.json) or database file (.db)", type=["json", "db", "sqlite", "sqlite3"], key="bk_upload")
        if up is not None:
            data = up.getvalue()
            try:
                prev = backup_svc.preview(data, up.name)
            except backup_svc.BackupError as ex:
                st.error(str(ex))
                return
            for w in prev:
                c = w["counts"]
                st.caption(f"**{w['name']}** — {c['prompts']} prompts, {c['runs']} runs, {c['responses']} responses, {c['scores']} scores, {c['crawl_pages']} crawled pages"
                           + (f", {c.get('ground_truth_facts', 0)} facts, {c.get('agent_schedules', 0)} agents" if c.get('ground_truth_facts') or c.get('agent_schedules') else ""))
            st.info("Restoring adds each workspace as a NEW workspace (a name clash gets “(restored)”). Nothing existing is changed or overwritten.")
            if st.button("Restore as new workspace(s)", type="primary", key="bk_restore"):
                try:
                    res = backup_svc.restore(repo, data, up.name)
                except backup_svc.BackupError as ex:
                    st.error(str(ex))
                    return
                ac.set_active_workspace(res[0].project_id)
                st.session_state["_restored_msg"] = "Restored: " + ", ".join(r.new_name for r in res)
                st.rerun()
        if st.session_state.get("_restored_msg"):
            st.success(st.session_state.pop("_restored_msg"))
