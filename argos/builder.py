"""Report generation.

``collect`` gathers *stored* results only (nothing is recomputed or invented); the renderers turn that dict into files.
Security: all text (brand names, prompts, model-written evidence sentences, URLs) is untrusted. HTML output escapes every
dynamic value and ships with a restrictive Content-Security-Policy and no scripts; Markdown output escapes markup
characters; CSV output neutralises spreadsheet formulas (cells beginning with = + - @ are prefixed with a quote).
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
from collections import Counter
from typing import Any, Mapping, Optional, Sequence

from .. import __version__
from ..database.repository import Repository, iso
from ..methodology import DEFAULT_WEIGHTS, MIN_SENTIMENT_EVIDENCE

QUALITY_LEGEND = {
    "measured": "Counted directly from stored responses or crawled pages. Rates carry a Wilson 95% confidence interval.",
    "estimated": "A composite or model-based figure built from measured parts with convention weights; not independently validated.",
    "user_provided": "Based on responses the user pasted from another platform; ARGOS did not generate them.",
    "unavailable": "Could not be computed from the available evidence. Shown as N/A, never as zero.",
}
LIMITATIONS = [
    "AI-visibility figures describe the sample of prompts, responses and the exact provider/model listed; they do not describe other AI platforms.",
    "AI answers vary between runs. Intervals reflect sampling variation only, not changes in the model or its sources over time.",
    "Brand detection is rule-based (detector det-2). Its accuracy is only known if human labels have been recorded (see Settings).",
    "Website Health is a technical-readiness index computed over the crawled sample with convention weights; it is separate from AI visibility.",
    "AI-crawler results show what robots.txt asks for. They do not prove that any crawler did or did not access the site.",
    "ARGOS has no source for domain authority, backlinks, referring domains or search volume; those values are unavailable and are not estimated.",
]

METRIC_ORDER = ["mention_rate", "recommendation_rate", "citation_rate", "prominence", "sentiment"]
METRIC_LABEL = {"mention_rate": "Brand mention rate", "recommendation_rate": "Recommendation rate", "citation_rate": "Citation rate",
                "prominence": "Prominence (when mentioned)", "sentiment": "Sentiment (-1..+1)", "geo_score": "GEO Visibility Score",
                "sov": "Share of voice", "rec_share": "Recommendation share"}


# ------------------------------------------------------------------------------------------------ formatting
def fmt_value(row: Optional[Mapping]) -> str:
    if not row or row.get("value") is None:
        return "N/A"
    v, unit = row["value"], row.get("unit", "rate")
    return f"{v:.1%}" if unit == "rate" else f"{v:.1f}" if unit == "index" else f"{v:+.2f}" if row.get("metric_key") == "sentiment" else f"{v:.2f}"


def fmt_ci(row: Optional[Mapping]) -> str:
    if not row or row.get("value") is None or row.get("ci_low") is None or row.get("ci_high") is None:
        return ""
    lo, hi, unit = row["ci_low"], row["ci_high"], row.get("unit", "rate")
    return f"{lo:.0%}-{hi:.0%}" if unit == "rate" else f"{lo:.0f}-{hi:.0f}" if unit == "index" else f"{lo:.2f}-{hi:.2f}"


def fmt_basis(row: Optional[Mapping]) -> str:
    if not row:
        return ""
    if row.get("successes") is not None:
        return f"{row['successes']}/{row['n']}"
    return f"n={row['n']}" if row.get("n") else ""


# ------------------------------------------------------------------------------------------------ collection
def _slim(r: Mapping) -> dict:
    keys = ("metric_key", "scope", "provider", "model", "value", "quality", "unit", "n", "successes", "failures", "ci_low", "ci_high",
            "ci_method", "methodology_version", "measured_at", "note")
    d = {k: r.get(k) for k in keys}
    d["components"] = r.get("components") or {}
    return d


def collect(repo: Repository, pid: int, *, now: Optional[str] = None) -> dict[str, Any]:
    project = repo.get_project(pid)
    if project is None:
        raise ValueError("Unknown workspace")
    brands = repo.list_brands(pid)
    names = {b["id"]: b["name"] for b in brands}
    target = next((b for b in brands if b["role"] == "target"), None)
    data: dict[str, Any] = {
        "app": {"name": "ARGOS", "version": __version__}, "generated_at": now or iso(), "workspace": project["name"],
        "brand": {"name": target["name"], "domain": target["domain"], "aliases": target["aliases"]} if target else None,
        "competitors": [{"id": b["id"], "name": b["name"], "domain": b["domain"]} for b in brands if b["role"] == "competitor"],
        "ai": {"sources": []}, "site": None, "recommendations": [], "usage": [],
        "methodology": {"geo": {"id": "geo-v1", "default_weights": DEFAULT_WEIGHTS, "min_sentiment_sentences": MIN_SENTIMENT_EVIDENCE},
                        "health": "health-v1"},
        "quality_legend": QUALITY_LEGEND, "limitations": LIMITATIONS}

    seen: set[tuple] = set()
    for run in repo.list_runs(pid, "ai", limit=200):                       # newest first
        key = (run["provider"], run["model"])
        if key in seen or run["status"] not in ("completed", "partial"):
            continue
        rows = repo.list_scores(pid, run_id=run["id"])
        if not rows:
            continue
        seen.add(key)
        tgt = {r["metric_key"]: _slim(r) for r in rows if r["scope"] == "target"}
        comps: dict[int, dict] = {}
        for r in rows:
            if r["scope"].startswith("competitor:"):
                comps.setdefault(int(r["scope"].split(":")[1]), {})[r["metric_key"]] = _slim(r)
        sov = {int(r["scope"].split(":")[1]): _slim(r) for r in rows if r["metric_key"] == "sov" and r["scope"].startswith("entity:")}
        resp = repo.list_responses(run["id"])
        label = next((r["platform_label"] for r in resp), f"{run['provider']} ({run['model']})")
        data["ai"]["sources"].append({
            "provider": run["provider"], "model": run["model"], "label": label, "run_id": run["id"], "run_status": run["status"],
            "started_at": run["started_at"], "note": run.get("note", ""), "responses_ok": sum(1 for r in resp if r["status"] == "ok"),
            "responses_error": sum(1 for r in resp if r["status"] == "error"), "geo": tgt.get("geo_score"), "target": tgt,
            "competitors": [{"name": names.get(cid, f"#{cid}"), "metrics": m, "sov": sov.get(cid)} for cid, m in comps.items()],
            "target_sov": sov.get(target["id"]) if target else None,
            "params": {k: run["params"].get(k) for k in ("samples_per_prompt", "temperature", "grounding", "prompts", "detector")}})

    srun = repo.latest_run(pid, "site")
    if srun:
        audit = repo.get_site_audit(srun["id"])
        if audit:
            pages = repo.list_pages(srun["id"])
            sev = Counter(i["severity"] for p in pages for i in (p.get("issues") or []) if isinstance(i, dict))
            sev.update(i["severity"] for i in audit["site_issues"])
            data["site"] = {"run_id": srun["id"], "status": srun["status"], "domain": audit["domain"], "start_url": audit["start_url"],
                            "pages_crawled": audit["pages_crawled"], "truncated": audit["truncated"], "health": audit["health"],
                            "robots": {k: audit["robots"].get(k) for k in ("status", "note")}, "sitemap_found": audit["sitemap"].get("found"),
                            "ai_access": audit["ai_access"], "issue_counts": dict(sev), "site_issues": audit["site_issues"][:50],
                            "measured_at": srun.get("finished_at") or srun.get("started_at")}
    data["recommendations"] = [{k: r[k] for k in ("area", "severity", "title", "detail")} for r in
                               sorted(repo.list_recommendations(pid), key=lambda r: ({"error": 0, "warning": 1, "info": 2}.get(r["severity"], 3), r["title"]))]
    data["usage"] = repo.usage_summary()
    return data


# ------------------------------------------------------------------------------------------------ escaping helpers
def esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


_MD = re.compile(r"([\\`*_{}\[\]()#+!|<>~])")


def md(v: Any) -> str:
    s = re.sub(r"\s+", " ", "" if v is None else str(v)).strip()
    return _MD.sub(r"\\\1", s)


def csv_safe(v: Any) -> Any:
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        return "'" + v
    return v


# ------------------------------------------------------------------------------------------------ Markdown
def to_markdown(d: Mapping) -> str:
    L: list[str] = [f"# ARGOS report: {md(d['workspace'])}", "", f"Generated {md(d['generated_at'])} by ARGOS {md(d['app']['version'])}.", ""]
    b = d.get("brand")
    if b:
        L += [f"**Brand:** {md(b['name'])}" + (f" ({md(b['domain'])})" if b["domain"] else ""), ""]
    L += ["## AI visibility", ""]
    if not d["ai"]["sources"]:
        L += ["_No AI visibility measurement has been run yet._", ""]
    for s in d["ai"]["sources"]:
        L += [f"### {md(s['label'])}", "",
              f"Run {s['run_id']} ({md(s['run_status'])}), {s['responses_ok']} analysed response(s), {s['responses_error']} error(s).", ""]
        if s["note"]:
            L += [f"> {md(s['note'])}", ""]
        L += ["| Metric | Value | 95% interval | Basis | Data quality |", "|---|---|---|---|---|"]
        for k in ["geo_score", *METRIC_ORDER]:
            r = s["target"].get(k)
            if r is not None:
                L.append(f"| {md(METRIC_LABEL[k])} | {md(fmt_value(r))} | {md(fmt_ci(r))} | {md(fmt_basis(r))} | {md(r['quality'])} |")
        L.append("")
        if s["competitors"]:
            L += ["| Competitor | Mention rate | Recommendation rate | Share of voice |", "|---|---|---|---|"]
            for c in s["competitors"]:
                m = c["metrics"]
                L.append(f"| {md(c['name'])} | {md(fmt_value(m.get('mention_rate')))} | {md(fmt_value(m.get('recommendation_rate')))} | {md(fmt_value(c['sov']))} |")
            L.append("")
    L += ["## Website intelligence", ""]
    site = d.get("site")
    if not site:
        L += ["_No website audit has been run yet._", ""]
    else:
        h = site["health"]
        score = "N/A" if h.get("score") is None else "%.1f" % h["score"]
        L += [f"Audited {md(site['start_url'])}: {site['pages_crawled']} page(s) crawled" + (" (stopped at limits)" if site["truncated"] else "") + ".",
              f"**Website Health:** {md(score)} ({md(h.get('quality', ''))}, {md(h.get('version', ''))}). {md(h.get('note', ''))}", ""]
        if site["issue_counts"]:
            L += ["Issues: " + ", ".join(f"{md(k)}: {v}" for k, v in sorted(site["issue_counts"].items())), ""]
        known = [a for a in site["ai_access"] if a.get("allowed") is not None]
        if known:
            L += ["| AI crawler | Vendor | Purpose | robots.txt policy |", "|---|---|---|---|"]
            L += [f"| {md(a['token'])} | {md(a['vendor'])} | {md(a['purpose'])} | {'allowed' if a['allowed'] else 'disallowed'} |" for a in known]
            L += ["", "_Policy only: robots.txt does not prove whether a crawler accessed the site._", ""]
    L += ["## Recommendations", ""]
    L += [f"- **{md(r['severity'])}** ({md(r['area'])}): {md(r['title'])}. {md(r['detail'])}" for r in d["recommendations"]] or ["_None._"]
    L += ["", "## How to read this report", ""] + [f"- **{md(k)}**: {md(v)}" for k, v in d["quality_legend"].items()]
    L += ["", "## Limitations", ""] + [f"- {md(x)}" for x in d["limitations"]]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------ HTML
_CSS = ("body{font:15px/1.5 system-ui,Segoe UI,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#111;background:#F8F7F4}"
        "h1,h2,h3{color:#111;letter-spacing:-.02em}table{border-collapse:collapse;width:100%;margin:.5rem 0 1rem}th,td{border:1px solid #e0ded8;padding:.35rem .6rem;text-align:left}"
        "th{background:#efede7}.na{color:#777}.note{color:#555;font-size:.9em}code{background:#efede7;padding:0 .25rem}")


def _table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    return ("<table><thead><tr>" + "".join(f"<th>{esc(h)}</th>" for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")


def to_html(d: Mapping) -> str:
    P: list[str] = [f"<h1>ARGOS report: {esc(d['workspace'])}</h1>", f"<p class='note'>Generated {esc(d['generated_at'])} by ARGOS {esc(d['app']['version'])}.</p>"]
    b = d.get("brand")
    if b:
        P.append(f"<p><strong>Brand:</strong> {esc(b['name'])}" + (f" ({esc(b['domain'])})" if b["domain"] else "") + "</p>")
    P.append("<h2>AI visibility</h2>")
    if not d["ai"]["sources"]:
        P.append("<p class='na'>No AI visibility measurement has been run yet.</p>")
    for s in d["ai"]["sources"]:
        P.append(f"<h3>{esc(s['label'])}</h3><p class='note'>Run {s['run_id']} ({esc(s['run_status'])}); {s['responses_ok']} analysed response(s), {s['responses_error']} error(s).</p>")
        if s["note"]:
            P.append(f"<p class='note'>{esc(s['note'])}</p>")
        rows = []
        for k in ["geo_score", *METRIC_ORDER]:
            r = s["target"].get(k)
            if r is not None:
                v = fmt_value(r)
                rows.append([esc(METRIC_LABEL[k]), f"<span class='{'na' if v == 'N/A' else ''}'>{esc(v)}</span>", esc(fmt_ci(r)), esc(fmt_basis(r)), esc(r["quality"])])
        P.append(_table(["Metric", "Value", "95% interval", "Basis", "Data quality"], rows))
        if s["competitors"]:
            P.append(_table(["Competitor", "Mention rate", "Recommendation rate", "Share of voice"],
                            [[esc(c["name"]), esc(fmt_value(c["metrics"].get("mention_rate"))), esc(fmt_value(c["metrics"].get("recommendation_rate"))),
                              esc(fmt_value(c["sov"]))] for c in s["competitors"]]))
    P.append("<h2>Website intelligence</h2>")
    site = d.get("site")
    if not site:
        P.append("<p class='na'>No website audit has been run yet.</p>")
    else:
        h = site["health"]
        score = "N/A" if h.get("score") is None else f"{h['score']:.1f}"
        P.append(f"<p>Audited {esc(site['start_url'])}: {site['pages_crawled']} page(s) crawled{' (stopped at limits)' if site['truncated'] else ''}.</p>"
                 f"<p><strong>Website Health:</strong> {esc(score)} <span class='note'>({esc(h.get('quality', ''))}, {esc(h.get('version', ''))}). {esc(h.get('note', ''))}</span></p>")
        if site["issue_counts"]:
            P.append("<p>Issues: " + ", ".join(f"{esc(k)}: {v}" for k, v in sorted(site["issue_counts"].items())) + "</p>")
        known = [a for a in site["ai_access"] if a.get("allowed") is not None]
        if known:
            P.append(_table(["AI crawler", "Vendor", "Purpose", "robots.txt policy"],
                            [[esc(a["token"]), esc(a["vendor"]), esc(a["purpose"]), "allowed" if a["allowed"] else "disallowed"] for a in known]))
            P.append("<p class='note'>Policy only: robots.txt does not prove whether a crawler accessed the site.</p>")
    P.append("<h2>Recommendations</h2>")
    P.append("<ul>" + "".join(f"<li><strong>{esc(r['severity'])}</strong> ({esc(r['area'])}): {esc(r['title'])}. {esc(r['detail'])}</li>" for r in d["recommendations"]) + "</ul>"
             if d["recommendations"] else "<p class='na'>None.</p>")
    P.append("<h2>How to read this report</h2><ul>" + "".join(f"<li><strong>{esc(k)}</strong>: {esc(v)}</li>" for k, v in d["quality_legend"].items()) + "</ul>")
    P.append("<h2>Limitations</h2><ul>" + "".join(f"<li>{esc(x)}</li>" for x in d["limitations"]) + "</ul>")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:\">"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{esc('ARGOS report: ' + d['workspace'])}</title>"
            f"<style>{_CSS}</style></head><body>{''.join(P)}</body></html>")


# ------------------------------------------------------------------------------------------------ CSV / JSON
CSV_COLUMNS = ["workspace", "source", "scope", "metric", "value", "unit", "data_quality", "successes", "failures", "n", "ci_low", "ci_high",
               "ci_method", "methodology_version", "measured_at", "provider", "model", "note"]


def scores_csv(d: Mapping) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_COLUMNS)

    def row(source, scope, r):
        w.writerow([csv_safe(x) for x in (d["workspace"], source, scope, r["metric_key"], "" if r["value"] is None else r["value"], r["unit"], r["quality"],
                                           r["successes"], r["failures"], r["n"], r["ci_low"], r["ci_high"], r["ci_method"], r["methodology_version"],
                                           r["measured_at"], r["provider"], r["model"], r["note"])])
    for s in d["ai"]["sources"]:
        for r in s["target"].values():
            row(s["label"], "target", r)
        for c in s["competitors"]:
            for r in c["metrics"].values():
                row(s["label"], f"competitor: {c['name']}", r)
    return out.getvalue()


def to_json(d: Mapping) -> str:
    return json.dumps(d, indent=2, ensure_ascii=False, default=str)
