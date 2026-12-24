"""Dashboard view-model. Reads only stored scores/runs; computes nothing new and invents nothing.

Every value is paired with its quality tag, sample size and measurement time so the UI can show them honestly.
No stored measurement -> ``None`` (rendered as N/A / an empty state), never a placeholder number.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from ..database.repository import Repository
from . import history

AI_HEADLINES = ("geo_score", "mention_rate", "citation_rate")


def fmt_when(ts: Optional[str]) -> str:
    """'2026-12-12T10:05:00+00:00' -> '12 Dec 2026, 10:05 UTC' (the stored value is already UTC)."""
    if not ts:
        return "never"
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return d.strftime("%d %b %Y, %H:%M") + " UTC"
    except ValueError:
        return str(ts)


def source_key(provider: Optional[str], model: Optional[str]) -> str:
    return f"{provider or ''}|{model or ''}"


def list_sources(repo: Repository, pid: int) -> list[dict]:
    """Every genuinely tested provider/model that has a finished run, newest first (never merged or renamed)."""
    seen: dict[str, dict] = {}
    for run in repo.list_runs(pid, "ai", limit=500):
        if run["status"] not in ("completed", "partial") or run["params"].get("quick_test"):
            continue
        k = source_key(run["provider"], run["model"])
        if k in seen:
            continue
        label = f"{run['provider']} · {run['model']}"
        if run["provider"] == "manual":
            label = f"{run['params'].get('platform') or run['model']} (user-provided)"
        seen[k] = {"key": k, "provider": run["provider"], "model": run["model"], "label": label, "run_id": run["id"],
                   "measured_at": run.get("finished_at") or run["started_at"]}
    return list(seen.values())


def _delta(cmp: dict, unit: str) -> dict:
    """Describe a comparison honestly: a direction is only shown when the statistics support it."""
    d = cmp.get("direction")
    if d in ("up", "down"):
        v = cmp["delta"]
        txt = f"{v * 100:+.1f} pts" if unit == "rate" else f"{v:+.1f}"
        return {"kind": d, "text": txt, "title": f"Significant change vs previous comparable run ({cmp.get('method', '')})"}
    if d in ("flat", "no_clear_change"):
        v = cmp.get("delta")
        txt = "no clear change"
        return {"kind": "flat", "text": txt, "title": "The difference is within sampling noise" + (f" ({v * 100:+.1f} pts)" if v is not None and unit == "rate" else "")}
    if d == "no_baseline":
        return {"kind": "flat", "text": "first run", "title": cmp.get("reason", "")}
    if d == "insufficient_data":
        return {"kind": "flat", "text": "trend n/a", "title": cmp.get("reason", "")}
    return {"kind": "none", "text": "", "title": ""}


def _kpi(repo: Repository, pid: int, key: str, label: str, *, scope: str, provider: Optional[str], model: Optional[str]) -> dict:
    cmp = history.compare_latest(repo, pid, key, scope=scope, provider=provider, model=model)
    rows = repo.list_scores(pid, metric_key=key, scope=scope, provider=provider, model=model, limit=5000)
    latest = rows[-1] if rows else None
    out: dict[str, Any] = {"key": key, "label": label, "row": latest, "delta": _delta(cmp, (latest or {}).get("unit", "rate"))}
    return out


def build(repo: Repository, pid: int, source: Optional[str] = None) -> dict:
    project = repo.get_project(pid)
    brands = repo.list_brands(pid)
    names = {b["id"]: b["name"] for b in brands}
    target = next((b for b in brands if b["role"] == "target"), None)
    sources = list_sources(repo, pid)
    chosen = next((s for s in sources if s["key"] == source), sources[0] if sources else None)

    vm: dict[str, Any] = {"workspace": project["name"] if project else "", "has_brand": target is not None, "brand": target["name"] if target else None,
                          "sources": sources, "source": chosen, "kpis": {}, "trend": None, "distribution": None, "model_comparison": [],
                          "competitors": [], "issues": [], "history": []}
    p, m = (chosen["provider"], chosen["model"]) if chosen else (None, None)

    # --- KPIs
    for key, label in (("geo_score", "GEO Visibility Score"), ("mention_rate", "Brand Mention Rate"), ("citation_rate", "Citation Rate")):
        vm["kpis"][key] = _kpi(repo, pid, key, label, scope="target", provider=p, model=m) if chosen else {"key": key, "label": label, "row": None,
                                                                                                           "delta": {"kind": "none", "text": "", "title": ""}}
    health_cmp = history.compare_latest(repo, pid, "website_health", scope="site")
    h_rows = repo.list_scores(pid, metric_key="website_health", scope="site", limit=5000)
    vm["kpis"]["website_health"] = {"key": "website_health", "label": "Website Health", "row": h_rows[-1] if h_rows else None,
                                    "delta": _delta(health_cmp, "index")}

    # --- trend (stored runs only; same provider/model)
    if chosen:
        vm["trend"] = history.series(repo, pid, "geo_score", scope="target", provider=p, model=m)

    # --- share of voice distribution (latest run of the chosen source)
    if chosen:
        rows = repo.list_scores(pid, metric_key="sov", run_id=chosen["run_id"])
        parts = []
        for r in rows:
            if r["value"] is None or not r["scope"].startswith("entity:"):
                continue
            cid = int(r["scope"].split(":")[1])
            parts.append({"id": cid, "name": names.get(cid, f"#{cid}"), "value": r["value"], "n": r["n"], "is_target": bool(target and cid == target["id"]),
                          "quality": r["quality"]})
        parts.sort(key=lambda x: (-x["value"], x["name"]))
        vm["distribution"] = {"parts": parts, "run_id": chosen["run_id"], "measured_at": chosen["measured_at"]}

    # --- model comparison: latest geo_score per genuinely tested source
    for s in sources:
        rows = repo.list_scores(pid, metric_key="geo_score", scope="target", run_id=s["run_id"])
        r = rows[-1] if rows else None
        vm["model_comparison"].append({"label": s["label"], "provider": s["provider"], "model": s["model"], "row": r, "measured_at": s["measured_at"]})

    # --- competitor table (latest run of the chosen source)
    if chosen and target:
        sc = {(r["scope"], r["metric_key"]): r for r in repo.list_scores(pid, run_id=chosen["run_id"], limit=5000)}
        for b in [target] + [x for x in brands if x["role"] == "competitor"]:
            scope = "target" if b["id"] == target["id"] else f"competitor:{b['id']}"
            vm["competitors"].append({
                "id": b["id"], "name": b["name"], "domain": b["domain"], "is_target": b["id"] == target["id"],
                "mention": sc.get((scope, "mention_rate")), "recommendation": sc.get((scope, "recommendation_rate")),
                "sov": sc.get((f"entity:{b['id']}", "sov")), "prominence": sc.get((scope, "prominence"))})

    # --- issues + history
    vm["issues"] = repo.list_recommendations(pid)[:6]
    vm["history"] = _history(repo, pid, limit=6)
    return vm


def _history(repo: Repository, pid: int, limit: int = 6) -> list[dict]:
    out = []
    for r in repo.list_runs(pid, None, limit=limit):
        if r["kind"] == "site":
            what = "Website audit"
            detail = r["params"].get("start_url", "")
        else:
            what = "AI visibility"
            detail = (f"{r['provider']} · {r['model']}" if r["provider"] != "manual" else f"{r['params'].get('platform', 'manual')} (user-provided)")
        out.append({"run_id": r["id"], "what": what, "detail": detail, "status": r["status"], "when": r.get("finished_at") or r["started_at"],
                    "note": r.get("note", "")})
    return out
