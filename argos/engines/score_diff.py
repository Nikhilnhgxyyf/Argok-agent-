"""Score Drop Diff Engine ``diff-v1``: explain what changed between two AI-visibility runs. Deterministic, no AI calls.

The engine never changes any score; it reads two runs that were already scored (``geo-v1`` etc.) and lines up what is
different, so a drop can be traced to something concrete:

* metric deltas for the target (value, delta, and whether the two 95% intervals overlap -> "within noise");
* prompts the target gained or lost (per-prompt mention rate), and prompts that exist in only one run;
* competitors that appeared, disappeared or took over lost prompts;
* grounding-source domains that appeared or disappeared, and whether the target's own domain stopped being cited;
* run conditions that make the comparison weaker (different provider/model, different grounding setting, more failed requests).

"Drivers" are things that *co-occurred* with the change. They are evidence for investigation, not proof of cause, and the
wording says so. Runs from different providers/models are never silently compared: ``comparable`` is False and a warning is added.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

from ..security import normalize_domain, source_host

DIFF_VERSION = "diff-v1"
HEADLINE_ORDER = ("geo_score", "mention_rate", "recommendation_rate", "citation_rate", "prominence")
PROMPT_SET_OVERLAP_WARN = 0.8       # Jaccard of prompt texts below this = "the prompt set changed"
RATE_EPS = 1e-9
MAX_LIST = 25


@dataclass
class RunSnapshot:
    """Everything the engine needs from one run, as plain data (built by ``services.diagnostics``)."""
    run: dict
    responses: list[dict]                   # repository response dicts (status, text, sources, prompt_text, provider, model)
    mentions: list[dict]                    # repository mention rows for those responses
    scores: list[dict]                      # score rows, scope == "target", for the compared provider/model
    brands: dict[int, dict] = field(default_factory=dict)   # id -> {"name":..., "role": "target"|"competitor", "domain":...}


@dataclass
class MetricDelta:
    key: str
    old: Optional[float]
    new: Optional[float]
    delta: Optional[float]
    verdict: str            # "likely_change" | "within_noise" | "unknown_noise" | "unavailable"
    unit: str = "rate"


@dataclass
class PromptChange:
    prompt: str
    kind: str               # lost | gained | shifted_down | shifted_up
    old_rate: float
    new_rate: float
    competitors_now: list[str] = field(default_factory=list)


@dataclass
class Driver:
    kind: str
    text: str
    severity: str           # high | medium | info
    items: list[str] = field(default_factory=list)


@dataclass
class DiffReport:
    version: str = DIFF_VERSION
    old_run_id: Optional[int] = None
    new_run_id: Optional[int] = None
    comparable: bool = True
    warnings: list[str] = field(default_factory=list)
    direction: str = "unknown"          # drop | gain | flat | within_noise | unknown
    headline: Optional[MetricDelta] = None
    metrics: list[MetricDelta] = field(default_factory=list)
    prompt_changes: list[PromptChange] = field(default_factory=list)
    only_old_prompts: list[str] = field(default_factory=list)
    only_new_prompts: list[str] = field(default_factory=list)
    competitors_appeared: list[str] = field(default_factory=list)
    competitors_gone: list[str] = field(default_factory=list)
    new_source_domains: list[str] = field(default_factory=list)
    lost_source_domains: list[str] = field(default_factory=list)
    target_domain_cited: tuple = (None, None)    # (old, new) share of cited-capable responses citing the target domain
    errors: tuple = (0, 0)                       # failed responses (old, new)
    ok: tuple = (0, 0)
    drivers: list[Driver] = field(default_factory=list)
    note: str = ("Drivers are things that changed alongside the score, not proven causes. "
                 "Small samples and model randomness alone can move scores; check the interval verdict first.")


def _pkey(text: str) -> str:
    return " ".join((text or "").lower().split())


def _target_id(s: RunSnapshot) -> Optional[int]:
    for bid, b in s.brands.items():
        if b.get("role") == "target":
            return bid
    return None


def _domains(responses: Sequence[dict]) -> set[str]:
    out: set[str] = set()
    for r in responses:
        if r.get("status") != "ok":
            continue
        for src in r.get("sources") or []:
            h = source_host(src)
            if h:
                out.add(normalize_domain(h))
    return out


def _per_prompt(s: RunSnapshot, tid: int) -> tuple[dict[str, dict], dict[str, set[str]]]:
    """prompt key -> {"text","n","mentioned","recommended"} for the target, and prompt key -> competitor names mentioned."""
    by_resp = defaultdict(dict)
    for m in s.mentions:
        by_resp[m["response_id"]][m["brand_id"]] = m
    agg: dict[str, dict] = {}
    comps: dict[str, set[str]] = defaultdict(set)
    for r in s.responses:
        if r.get("status") != "ok":
            continue
        k = _pkey(r.get("prompt_text", ""))
        a = agg.setdefault(k, {"text": r.get("prompt_text", ""), "n": 0, "mentioned": 0, "recommended": 0})
        a["n"] += 1
        row = by_resp.get(r["id"], {})
        t = row.get(tid)
        if t and t.get("mentioned"):
            a["mentioned"] += 1
        if t and t.get("recommended"):
            a["recommended"] += 1
        for bid, m in row.items():
            if bid != tid and m.get("mentioned") and bid in s.brands:
                comps[k].add(s.brands[bid]["name"])
    return agg, comps


def _verdict(o: Mapping, n: Mapping) -> str:
    if o.get("value") is None or n.get("value") is None:
        return "unavailable"
    lo1, hi1, lo2, hi2 = o.get("ci_low"), o.get("ci_high"), n.get("ci_low"), n.get("ci_high")
    if None in (lo1, hi1, lo2, hi2):
        return "unknown_noise"
    return "within_noise" if (lo1 <= hi2 and lo2 <= hi1) else "likely_change"


def _mention_rate(agg: Mapping[str, dict]) -> dict[str, float]:
    return {k: (v["mentioned"] / v["n"]) for k, v in agg.items() if v["n"]}


def _cited_share(s: RunSnapshot, domain: str) -> Optional[float]:
    capable = [r for r in s.responses if r.get("status") == "ok" and r.get("citation_capable")]
    if not capable or not domain:
        return None
    from ..security import host_matches_domain
    hit = 0
    for r in capable:
        for src in r.get("sources") or []:
            h = source_host(src)
            if h and host_matches_domain(h, domain):
                hit += 1
                break
    return hit / len(capable)


def diff_runs(old: RunSnapshot, new: RunSnapshot, *, target_domain: str = "") -> DiffReport:
    rep = DiffReport(old_run_id=old.run.get("id"), new_run_id=new.run.get("id"))
    tid_old, tid_new = _target_id(old), _target_id(new)
    # brand ids are stable inside one workspace; fall back to the new snapshot's target
    tid = tid_new if tid_new is not None else tid_old
    if tid is None:
        rep.warnings.append("No target brand found; only run conditions were compared.")

    # --- comparability
    for key, label in (("provider", "provider"), ("model", "model")):
        if (old.run.get(key) or "") != (new.run.get(key) or ""):
            rep.comparable = False
            rep.warnings.append(f"Different {label} ({old.run.get(key) or '?'} vs {new.run.get(key) or '?'}): scores are not directly comparable.")
    og, ng = (old.run.get("params") or {}).get("grounding"), (new.run.get("params") or {}).get("grounding")
    if og is not None and ng is not None and bool(og) != bool(ng):
        rep.warnings.append(f"Search grounding was {'on' if og else 'off'} before and {'on' if ng else 'off'} now; citation and mention rates shift with it.")
    ov, nv = old.run.get("methodology_version"), new.run.get("methodology_version")
    if ov and nv and ov != nv:
        rep.comparable = False
        rep.warnings.append(f"Different scoring methodology ({ov} vs {nv}).")

    # --- run health
    rep.ok = (sum(r.get("status") == "ok" for r in old.responses), sum(r.get("status") == "ok" for r in new.responses))
    rep.errors = (sum(r.get("status") != "ok" for r in old.responses), sum(r.get("status") != "ok" for r in new.responses))

    # --- metrics
    o_by = {s["metric_key"]: s for s in old.scores}
    n_by = {s["metric_key"]: s for s in new.scores}
    keys = [k for k in HEADLINE_ORDER if k in o_by or k in n_by] + sorted((set(o_by) | set(n_by)) - set(HEADLINE_ORDER))
    for k in keys:
        o, n = o_by.get(k, {}), n_by.get(k, {})
        ov_, nv_ = o.get("value"), n.get("value")
        rep.metrics.append(MetricDelta(k, ov_, nv_, (nv_ - ov_) if ov_ is not None and nv_ is not None else None,
                                       _verdict(o, n), (n or o).get("unit", "rate")))
    rep.headline = next((m for k in HEADLINE_ORDER for m in rep.metrics if m.key == k and m.delta is not None), None)
    if rep.headline is None:
        rep.direction = "unknown"
    elif rep.headline.verdict == "within_noise":
        rep.direction = "within_noise"
    elif abs(rep.headline.delta) < RATE_EPS:
        rep.direction = "flat"
    else:
        rep.direction = "gain" if rep.headline.delta > 0 else "drop"

    # --- prompts and competitors (target-based)
    if tid is not None:
        oa, oc = _per_prompt(old, tid)
        na, nc = _per_prompt(new, tid)
        shared = sorted(set(oa) & set(na))
        rep.only_old_prompts = [oa[k]["text"] for k in sorted(set(oa) - set(na))][:MAX_LIST]
        rep.only_new_prompts = [na[k]["text"] for k in sorted(set(na) - set(oa))][:MAX_LIST]
        orate, nrate = _mention_rate(oa), _mention_rate(na)
        for k in shared:
            a, b = orate[k], nrate[k]
            if abs(a - b) < RATE_EPS:
                continue
            kind = ("lost" if b == 0 else "shifted_down") if b < a else ("gained" if a == 0 else "shifted_up")
            rep.prompt_changes.append(PromptChange(na[k]["text"], kind, a, b, sorted(nc.get(k, set()))[:6] if b < a else []))
        order = {"lost": 0, "shifted_down": 1, "gained": 2, "shifted_up": 3}
        rep.prompt_changes.sort(key=lambda c: (order[c.kind], -abs(c.new_rate - c.old_rate), c.prompt))
        # competitors: mention rate over *shared* prompts only, so a changed prompt set is not mistaken for a competitor surge
        def comp_rate(s: RunSnapshot, keys: Sequence[str]) -> dict[str, int]:
            kk = set(keys)
            by_resp = defaultdict(dict)
            for m in s.mentions:
                by_resp[m["response_id"]][m["brand_id"]] = m
            out: dict[str, int] = defaultdict(int)
            for r in s.responses:
                if r.get("status") != "ok" or _pkey(r.get("prompt_text", "")) not in kk:
                    continue
                for bid, m in by_resp.get(r["id"], {}).items():
                    if bid != tid and m.get("mentioned") and bid in s.brands:
                        out[s.brands[bid]["name"]] += 1
            return out
        oco, nco = comp_rate(old, shared), comp_rate(new, shared)
        rep.competitors_appeared = sorted(n for n in nco if nco[n] and not oco.get(n))[:MAX_LIST]
        rep.competitors_gone = sorted(n for n in oco if oco[n] and not nco.get(n))[:MAX_LIST]

    # --- grounding sources
    od, nd = _domains(old.responses), _domains(new.responses)
    rep.new_source_domains = sorted(nd - od)[:MAX_LIST]
    rep.lost_source_domains = sorted(od - nd)[:MAX_LIST]
    dom = normalize_domain(target_domain) if target_domain else ""
    rep.target_domain_cited = (_cited_share(old, dom), _cited_share(new, dom))

    _explain(rep)
    return rep


def _explain(rep: DiffReport) -> None:
    d = rep.drivers
    if rep.direction == "within_noise":
        d.append(Driver("noise", "The headline change is inside the 95% intervals of both runs, so it may be sampling noise rather than a real shift.", "info"))
    if rep.errors[1] > rep.errors[0]:
        d.append(Driver("errors", f"More requests failed in the newer run ({rep.errors[1]} vs {rep.errors[0]}); fewer answers means a less reliable score.", "high"))
    u = len(set(rep.only_old_prompts)) + len(set(rep.only_new_prompts))
    if u:
        d.append(Driver("prompt_set", f"The prompt set changed: {len(rep.only_old_prompts)} prompt(s) only in the older run, {len(rep.only_new_prompts)} only in the newer run.",
                        "medium", (rep.only_old_prompts + rep.only_new_prompts)[:8]))
    lost = [c for c in rep.prompt_changes if c.kind in ("lost", "shifted_down")]
    if lost:
        d.append(Driver("prompts_lost", f"The target dropped out of, or fell in, {len(lost)} shared prompt(s).", "high", [c.prompt for c in lost[:8]]))
    gained = [c for c in rep.prompt_changes if c.kind in ("gained", "shifted_up")]
    if gained:
        d.append(Driver("prompts_gained", f"The target appeared in, or rose in, {len(gained)} shared prompt(s).", "info", [c.prompt for c in gained[:8]]))
    taking = sorted({n for c in lost for n in c.competitors_now})
    if taking:
        d.append(Driver("competitors_on_lost_prompts", "Competitors were mentioned in the prompts the target lost: " + ", ".join(taking[:8]) + ".", "medium", taking[:8]))
    if rep.competitors_appeared:
        d.append(Driver("competitors_appeared", "Competitors that were not mentioned on the shared prompts before but are now: " + ", ".join(rep.competitors_appeared[:8]) + ".", "medium", rep.competitors_appeared[:8]))
    o, n = rep.target_domain_cited
    if o is not None and n is not None and n < o - RATE_EPS:
        d.append(Driver("target_source_lost", f"The target's own domain was cited in {n:.0%} of source-capable answers, down from {o:.0%}.", "high"))
    if rep.lost_source_domains:
        d.append(Driver("sources_lost", f"{len(rep.lost_source_domains)} source domain(s) that grounded the older answers no longer appear.", "info", rep.lost_source_domains[:8]))
    if rep.new_source_domains:
        d.append(Driver("sources_new", f"{len(rep.new_source_domains)} new source domain(s) now ground the answers.", "info", rep.new_source_domains[:8]))
    sev = {"high": 0, "medium": 1, "info": 2}
    d.sort(key=lambda x: sev[x.severity])


# ---------------------------------------------------------------------------------------------------- plain English
METRIC_LABELS = {"geo_score": "GEO Score", "mention_rate": "Mention Rate", "recommendation_rate": "Recommendation Rate",
                 "citation_rate": "Citation Rate", "prominence": "Prominence"}


def _fmt(v: Optional[float], unit: str) -> str:
    if v is None:
        return "N/A"
    return f"{v * 100:.0f}%" if unit == "rate" else (f"{v:.1f}" if unit == "index" else f"{v:.2f}")


def explain(rep: DiffReport) -> list[str]:
    """Short plain-English sentences: what moved, whether it is probably real, then the co-occurring drivers."""
    out: list[str] = []
    for w in rep.warnings:
        out.append("Heads-up: " + w)
    for m in rep.metrics:
        label = METRIC_LABELS.get(m.key, m.key.replace("_", " ").title())
        if m.delta is None:
            out.append(f"{label}: not available in both runs, so no comparison.")
            continue
        move = "was unchanged" if abs(m.delta) < RATE_EPS else ("rose" if m.delta > 0 else "fell")
        span = f" from {_fmt(m.old, m.unit)} to {_fmt(m.new, m.unit)}" if move != "was unchanged" else f" at {_fmt(m.new, m.unit)}"
        verdict = {"likely_change": " The 95% ranges do not overlap, so this is likely a real change.",
                   "within_noise": " The 95% ranges overlap, so this could be normal variation.",
                   "unknown_noise": " No confidence range is available, so noise cannot be ruled out."}.get(m.verdict, "")
        out.append(f"{label} {move}{span}.{verdict}")
    if rep.drivers:
        out.append("What changed alongside it:")
        out.extend("• " + d.text for d in rep.drivers)
    elif rep.headline is not None:
        out.append("Nothing else in the stored data stands out between these two runs.")
    return out
