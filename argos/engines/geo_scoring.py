"""GEO metrics and the GEO Visibility Score (methodology ``geo-v1``). Pure functions over stored detections.

Unit of observation: one successful response of one provider/model to one prompt.

Per-entity rates (each with a Wilson 95% CI, MEASURED):
    mention_rate         = #responses mentioning E            / #responses analysed for E
    recommendation_rate  = #responses recommending E          / #responses analysed for E
    citation_rate        = #responses whose sources cite E's domain / #citation-capable responses with a domain
                           (N/A if the provider cannot return sources, or E has no domain)
Responses that were never analysed for E (e.g. E was added after the run) are *excluded from E's denominator*;
they are not silently counted as "not mentioned".

Prominence (ESTIMATED): per mentioned response 1/rank, rank = order of first mention among tracked entities.
It needs at least one tracked competitor (a lone brand would always rank 1) and is otherwise N/A.

GEO Visibility Score (ESTIMATED, weights are conventions, see methodology.py):
    x_mention = 1[mentioned]; x_rec = 1[recommended]; x_cite = 1[cited] (capable responses only);
    x_prom = 1/rank if mentioned else 0 (needs competitors)
    Score = 100 · Σ_{k available} w_k · mean(x_k) / Σ_{k available} w_k
A component with no eligible responses is dropped and the remaining weights are renormalised; ``components_used``
is stored so scores are only compared over the same components. The CI is a *cluster* bootstrap over prompts
(repeated samples of one prompt are not independent).

Share of voice = responses mentioning E / Σ_e responses mentioning e, over complete cases and tracked entities
only. It is NOT market share. Sentiment = sentence-weighted mean VADER compound of sentences that mention E,
shown only with ≥ MIN_SENTIMENT_EVIDENCE sentences, and always ESTIMATED.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

from ..methodology import (MIN_RESPONSES_FOR_CONFIDENCE, MIN_SENTIMENT_EVIDENCE, WEIGHT_KEYS, methodology_version,
                           normalize_weights, DEFAULT_WEIGHTS)
from ..models import Metric, Quality, unavailable
from .statistics import bootstrap_interval, rate_metric


# --------------------------------------------------------------------------- data
@dataclass(frozen=True)
class MentionFact:
    mentioned: bool
    recommended: bool = False
    cited: Optional[bool] = None
    rank: Optional[int] = None
    sentiment: Optional[float] = None
    sentiment_n: int = 0


@dataclass
class ResponseRecord:
    response_id: int
    prompt_key: str                       # cluster key: same prompt -> same key
    provider: str
    model: str
    platform_label: str
    citation_capable: bool
    facts: dict[int, MentionFact] = field(default_factory=dict)       # entity_id -> fact (only analysed entities)

    @property
    def source(self) -> tuple[str, str]:
        return (self.provider, self.model)


def fact_from_row(row: Mapping) -> MentionFact:
    """Build a fact from a repository ``mentions`` row."""
    cited = row.get("cited")
    return MentionFact(bool(row["mentioned"]), bool(row["recommended"]), None if cited is None else bool(cited),
                       row.get("rank"), row.get("sentiment"), int(row.get("sentiment_n") or 0))


def records_from_db(responses: Sequence[Mapping], mentions: Sequence[Mapping]) -> list[ResponseRecord]:
    by_resp: dict[int, dict[int, MentionFact]] = {}
    for m in mentions:
        by_resp.setdefault(m["response_id"], {})[m["brand_id"]] = fact_from_row(m)
    out = []
    for r in responses:
        if r.get("status") != "ok":
            continue
        out.append(ResponseRecord(
            response_id=r["id"], prompt_key=str(r.get("prompt_id") or r["prompt_text"]), provider=r["provider"], model=r["model"],
            platform_label=r["platform_label"], citation_capable=bool(r.get("citation_capable")), facts=by_resp.get(r["id"], {})))
    return out


def group_by_source(records: Sequence[ResponseRecord]) -> dict[tuple[str, str], list[ResponseRecord]]:
    out: dict[tuple[str, str], list[ResponseRecord]] = {}
    for r in records:
        out.setdefault(r.source, []).append(r)
    return out


# --------------------------------------------------------------------------- per-entity rates
def _eligible(records: Sequence[ResponseRecord], eid: int) -> list[ResponseRecord]:
    return [r for r in records if eid in r.facts]


def entity_rates(records: Sequence[ResponseRecord], eid: int, *, measured_at: Optional[str] = None,
                 provider: Optional[str] = None, model: Optional[str] = None, has_domain: bool = True) -> dict[str, Metric]:
    elig = _eligible(records, eid)
    kw = dict(measured_at=measured_at, provider=provider, model=model)
    out = {
        "mention_rate": rate_metric("mention_rate", "Mention rate", sum(r.facts[eid].mentioned for r in elig), len(elig), **kw),
        "recommendation_rate": rate_metric("recommendation_rate", "Recommendation rate", sum(r.facts[eid].recommended for r in elig), len(elig), **kw),
    }
    cap = [r for r in elig if r.citation_capable and r.facts[eid].cited is not None]
    if not has_domain:
        out["citation_rate"] = unavailable("citation_rate", "Citation rate", "No domain is set for this brand, so citations cannot be matched.", **kw)
    elif not cap:
        out["citation_rate"] = unavailable("citation_rate", "Citation rate",
                                           "No tested provider returned source links, so citation rate cannot be measured.", **kw)
    else:
        out["citation_rate"] = rate_metric("citation_rate", "Citation rate", sum(bool(r.facts[eid].cited) for r in cap), len(cap), **kw,
                                           note=f"Over {len(cap)} responses from providers that return source links.")
    out["prominence"] = prominence_metric(elig, eid, **kw)
    return out


def prominence_metric(elig: Sequence[ResponseRecord], eid: int, **kw) -> Metric:
    """Mean 1/rank over responses that mention the entity (conditional prominence)."""
    ranked = [r for r in elig if r.facts[eid].mentioned and r.facts[eid].rank]
    if not ranked:
        return unavailable("prominence", "Prominence", "Entity was never mentioned, so prominence is undefined.", unit="ratio", **kw)
    vals = [1.0 / r.facts[eid].rank for r in ranked]                      # type: ignore[operator]
    v = sum(vals) / len(vals)
    ci = bootstrap_interval(ranked, lambda rs: sum(1.0 / x.facts[eid].rank for x in rs) / len(rs),   # type: ignore[operator]
                            cluster_of=lambda x: x.prompt_key)
    return Metric("prominence", "Prominence (when mentioned)", v, Quality.ESTIMATED, "ratio", len(ranked),
                  ci_low=ci[0] if ci else None, ci_high=ci[1] if ci else None, ci_method="cluster-bootstrap-95" if ci else "",
                  note="Mean of 1/rank of first mention among tracked entities; 1.0 = always mentioned first.", **kw)


# --------------------------------------------------------------------------- GEO score
@dataclass
class GeoScore:
    metric: Metric
    components: dict[str, dict]
    components_used: list[str]
    version: str
    weights: dict[str, float]

    def to_row(self, scope: str = "target") -> dict:
        m = self.metric
        return {"metric_key": "geo_score", "scope": scope, "provider": m.provider, "model": m.model, "value": m.value,
                "quality": m.quality.value, "unit": "index", "n": m.n, "successes": None, "failures": None,
                "ci_low": m.ci_low, "ci_high": m.ci_high, "ci_method": m.ci_method,
                "components": {"used": self.components_used, "detail": self.components}, "methodology_version": self.version,
                "measured_at": m.measured_at, "note": m.note}


def _rows(records: Sequence[ResponseRecord], eid: int, use_prominence: bool) -> list[tuple]:
    """(prompt_key, mention, recommendation, citation|None, prominence|None) per eligible response."""
    rows = []
    for r in _eligible(records, eid):
        f = r.facts[eid]
        cite = (1.0 if f.cited else 0.0) if (r.citation_capable and f.cited is not None) else None
        prom = None
        if use_prominence:
            prom = (1.0 / f.rank) if (f.mentioned and f.rank) else 0.0
        rows.append((r.prompt_key, 1.0 if f.mentioned else 0.0, 1.0 if f.recommended else 0.0, cite, prom))
    return rows


_IDX = {"mention": 1, "recommendation": 2, "citation": 3, "prominence": 4}


def score_from_rows(rows: Sequence[tuple], weights: Mapping[str, float], components: Sequence[str]) -> Optional[float]:
    """Σ w_k · mean(x_k) / Σ w_k over ``components``; None if a required component has no eligible rows."""
    num = den = 0.0
    for k in components:
        vals = [r[_IDX[k]] for r in rows if r[_IDX[k]] is not None]
        if not vals:
            return None
        w = weights[k]
        num += w * (sum(vals) / len(vals))
        den += w
    return None if den == 0 else 100.0 * num / den


def geo_score(records: Sequence[ResponseRecord], target_id: int, tracked_ids: Sequence[int], *,
              weights: Optional[Mapping[str, float]] = None, measured_at: Optional[str] = None,
              provider: Optional[str] = None, model: Optional[str] = None, label: str = "GEO Visibility Score") -> GeoScore:
    norm = normalize_weights(weights or DEFAULT_WEIGHTS)
    version = methodology_version(weights)
    use_prom = len([i for i in set(tracked_ids) if i != target_id]) >= 1
    rows = _rows(records, target_id, use_prom)
    if not rows:
        m = Metric("geo_score", label, None, Quality.UNAVAILABLE, "index", 0, measured_at=measured_at, provider=provider, model=model,
                   note="No analysed responses yet.")
        return GeoScore(m, {}, [], version, norm)

    comps, detail = [], {}
    for k in WEIGHT_KEYS:
        vals = [r[_IDX[k]] for r in rows if r[_IDX[k]] is not None]
        if norm[k] <= 0:
            detail[k] = {"available": False, "reason": "weight is 0", "weight": 0.0}
        elif not vals:
            reason = {"citation": "no provider returned source links", "prominence": "no tracked competitor"}.get(k, "no data")
            detail[k] = {"available": False, "reason": reason, "weight": norm[k]}
        else:
            comps.append(k)
            detail[k] = {"available": True, "mean": sum(vals) / len(vals), "n": len(vals), "weight": norm[k]}
    if not comps:
        m = Metric("geo_score", label, None, Quality.UNAVAILABLE, "index", len(rows), measured_at=measured_at, provider=provider,
                   model=model, note="No component with a positive weight has data.")
        return GeoScore(m, detail, [], version, norm)

    wsum = sum(norm[k] for k in comps)
    for k in comps:
        detail[k]["effective_weight"] = norm[k] / wsum
        detail[k]["contribution"] = 100.0 * detail[k]["effective_weight"] * detail[k]["mean"]
    value = score_from_rows(rows, norm, comps)
    ci = bootstrap_interval(rows, lambda rs: score_from_rows(rs, norm, comps), cluster_of=lambda r: r[0])
    note = "Composite index with convention weights (not a validated model). Components: " + ", ".join(comps) + "."
    dropped = [k for k in WEIGHT_KEYS if k not in comps and norm[k] > 0]
    if dropped:
        note += " Unavailable and excluded: " + ", ".join(dropped) + "."
    if len(rows) < MIN_RESPONSES_FOR_CONFIDENCE:
        note += f" Low sample (n={len(rows)} < {MIN_RESPONSES_FOR_CONFIDENCE})."
    if ci is None:
        note += " Interval unavailable (need at least 2 distinct prompts)."
    m = Metric("geo_score", label, value, Quality.ESTIMATED, "index", len(rows),
               ci_low=ci[0] if ci else None, ci_high=ci[1] if ci else None, ci_method="cluster-bootstrap-95" if ci else "",
               measured_at=measured_at, provider=provider, model=model, note=note)
    return GeoScore(m, detail, comps, version, norm)


# --------------------------------------------------------------------------- share of voice
def share_of_voice(records: Sequence[ResponseRecord], entity_ids: Sequence[int], *, basis: str = "mentioned",
                   measured_at: Optional[str] = None, provider: Optional[str] = None, model: Optional[str] = None) -> dict[int, Metric]:
    """Share among tracked entities of responses that mention (or recommend) each. Complete cases only."""
    if basis not in ("mentioned", "recommended"):
        raise ValueError("basis must be 'mentioned' or 'recommended'")
    ids = list(dict.fromkeys(entity_ids))
    complete = [r for r in records if all(i in r.facts for i in ids)]
    key = "sov" if basis == "mentioned" else "rec_share"
    label = "Share of voice" if basis == "mentioned" else "Recommendation share"
    counts = {i: sum(getattr(r.facts[i], basis) for r in complete) for i in ids}
    total = sum(counts.values())
    out: dict[int, Metric] = {}
    for i in ids:
        if total == 0:
            out[i] = unavailable(key, label, "None of the tracked entities was " + basis + " in any complete response.", n=len(complete),
                                 measured_at=measured_at, provider=provider, model=model)
            continue

        def stat(rs, i=i):
            c = {j: sum(getattr(x.facts[j], basis) for x in rs) for j in ids}
            t = sum(c.values())
            return None if t == 0 else c[i] / t
        ci = bootstrap_interval(complete, stat, cluster_of=lambda r: r.prompt_key)
        out[i] = Metric(key, label, counts[i] / total, Quality.MEASURED, "rate", total, successes=counts[i], failures=total - counts[i],
                        ci_low=ci[0] if ci else None, ci_high=ci[1] if ci else None, ci_method="cluster-bootstrap-95" if ci else "",
                        measured_at=measured_at, provider=provider, model=model,
                        note=f"Share among the {len(ids)} tracked entities over {len(complete)} complete responses; not market share.")
    return out


# --------------------------------------------------------------------------- sentiment
def sentiment_metric(records: Sequence[ResponseRecord], eid: int, *, measured_at: Optional[str] = None,
                     provider: Optional[str] = None, model: Optional[str] = None) -> Metric:
    elig = [r.facts[eid] for r in _eligible(records, eid) if r.facts[eid].mentioned and r.facts[eid].sentiment is not None and r.facts[eid].sentiment_n > 0]
    n = sum(f.sentiment_n for f in elig)
    if n < MIN_SENTIMENT_EVIDENCE:
        return unavailable("sentiment", "Sentiment", f"Only {n} sentence(s) mention this brand; at least {MIN_SENTIMENT_EVIDENCE} are required.",
                           unit="ratio", n=n, measured_at=measured_at, provider=provider, model=model)
    v = sum(f.sentiment * f.sentiment_n for f in elig) / n               # type: ignore[operator]
    return Metric("sentiment", "Sentiment (VADER, -1..+1)", v, Quality.ESTIMATED, "ratio", n, measured_at=measured_at, provider=provider,
                  model=model, note="Lexicon-based estimate over sentences that mention the brand; not a measurement of opinion.")


# --------------------------------------------------------------------------- one scope
@dataclass
class ScopeResult:
    provider: str
    model: str
    label: str
    n_responses: int
    pooled_from: list[str] = field(default_factory=list)
    target: dict[str, Metric] = field(default_factory=dict)
    competitors: dict[int, dict[str, Metric]] = field(default_factory=dict)
    geo: Optional[GeoScore] = None
    sov: dict[int, Metric] = field(default_factory=dict)
    rec_share: dict[int, Metric] = field(default_factory=dict)


def compute_scope(records: Sequence[ResponseRecord], *, target_id: int, competitor_ids: Sequence[int],
                  domains: Mapping[int, str], weights: Optional[Mapping[str, float]] = None, measured_at: Optional[str] = None,
                  provider: str, model: str, label: str, pooled_from: Sequence[str] = ()) -> ScopeResult:
    tracked = [target_id, *[c for c in competitor_ids if c != target_id]]
    kw = dict(measured_at=measured_at, provider=provider, model=model)
    res = ScopeResult(provider, model, label, len(records), list(pooled_from))
    res.target = entity_rates(records, target_id, has_domain=bool(domains.get(target_id)), **kw)
    res.target["sentiment"] = sentiment_metric(records, target_id, **kw)
    for c in tracked[1:]:
        res.competitors[c] = entity_rates(records, c, has_domain=bool(domains.get(c)), **kw)
        res.competitors[c]["sentiment"] = sentiment_metric(records, c, **kw)
    res.geo = geo_score(records, target_id, tracked, weights=weights, **kw)
    res.sov = share_of_voice(records, tracked, basis="mentioned", **kw)
    res.rec_share = share_of_voice(records, tracked, basis="recommended", **kw)
    return res


def score_all_scopes(records: Sequence[ResponseRecord], *, target_id: int, competitor_ids: Sequence[int], domains: Mapping[int, str],
                     weights: Optional[Mapping[str, float]] = None, measured_at: Optional[str] = None) -> list[ScopeResult]:
    """One result per genuinely tested provider/model, plus a clearly-labelled pooled result when several were tested.

    A response is never attributed to a platform other than the one that produced it.
    """
    groups = group_by_source(records)
    results = [
        compute_scope(rs, target_id=target_id, competitor_ids=competitor_ids, domains=domains, weights=weights, measured_at=measured_at,
                      provider=p, model=m, label=rs[0].platform_label)
        for (p, m), rs in sorted(groups.items())
    ]
    if len(groups) > 1:
        names = sorted({rs[0].platform_label for rs in groups.values()})
        results.append(compute_scope(list(records), target_id=target_id, competitor_ids=competitor_ids, domains=domains, weights=weights,
                                     measured_at=measured_at, provider="pooled", model="+".join(sorted(f"{p}:{m}" for p, m in groups))[:120],
                                     label="Pooled: " + ", ".join(names), pooled_from=names))
    return results


def scope_rows(res: ScopeResult, *, target_name: str = "target") -> list[dict]:
    """Flatten a ScopeResult into repository ``scores`` rows."""
    rows = []

    def add(m: Metric, scope: str):
        rows.append({"metric_key": m.key, "scope": scope, "provider": res.provider, "model": res.model, "value": m.value,
                     "quality": m.quality.value, "unit": m.unit, "n": m.n, "successes": m.successes, "failures": m.failures,
                     "ci_low": m.ci_low, "ci_high": m.ci_high, "ci_method": m.ci_method, "components": {},
                     "methodology_version": res.geo.version if res.geo else None, "measured_at": m.measured_at, "note": m.note})
    for m in res.target.values():
        add(m, "target")
    for cid, ms in res.competitors.items():
        for m in ms.values():
            add(m, f"competitor:{cid}")
    if res.geo:
        rows.append(res.geo.to_row("target"))
    for cid, m in res.sov.items():
        add(m, f"entity:{cid}")
    for cid, m in res.rec_share.items():
        add(m, f"entity:{cid}")
    return rows
