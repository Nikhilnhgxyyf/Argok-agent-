"""Competitor intelligence derived only from stored responses (deterministic, no AI calls).

Everything returned here is traceable to a stored response: prompts where a competitor appears and you do not,
the sentences in which competitors are mentioned/recommended, domains that providers cited, which of your
user-provided brand attributes the answers actually mention, and (heuristically) other brands that models list.
Nothing is inferred beyond that; entity discovery is explicitly a *candidate* list for the user to verify.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

from ..models import Metric
from ..security import source_host, strip_www
from .brand_detection import normalize_text
from .geo_scoring import MentionFact, ResponseRecord
from .statistics import rate_metric


@dataclass
class AnalysedResponse:
    record: ResponseRecord
    text: str
    prompt_text: str
    sources: list[dict] = field(default_factory=list)
    evidence: dict[int, str] = field(default_factory=dict)        # entity_id -> stored evidence sentence
    reasons: dict[int, str] = field(default_factory=dict)


def analysed_from_db(responses: Sequence[Mapping], mentions: Sequence[Mapping], records: Sequence[ResponseRecord]) -> list[AnalysedResponse]:
    by_id = {r["id"]: r for r in responses}
    ev: dict[int, dict[int, str]] = defaultdict(dict)
    for m in mentions:
        if m.get("evidence"):
            ev[m["response_id"]][m["brand_id"]] = m["evidence"]
    out = []
    for rec in records:
        r = by_id.get(rec.response_id)
        if r is None:
            continue
        out.append(AnalysedResponse(rec, r.get("text") or "", r.get("prompt_text") or "", list(r.get("sources") or []), ev.get(rec.response_id, {})))
    return out


# --------------------------------------------------------------------------- per-prompt visibility
@dataclass
class PromptVisibility:
    prompt: str
    n: int
    target_mentions: int
    target_recs: int
    competitor_mentions: dict[int, int]
    competitor_recs: dict[int, int]
    status: str            # gap | behind | shared | owned | absent

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def prompt_visibility(items: Sequence[AnalysedResponse], target_id: int, competitor_ids: Sequence[int]) -> list[PromptVisibility]:
    """One row per prompt text.

    gap     target never mentioned, at least one competitor mentioned
    behind  target mentioned, but a competitor is recommended more often than the target
    owned   target mentioned in every sample and no competitor recommended more
    shared  everything else where the target appears
    absent  nobody tracked was mentioned
    """
    groups: dict[str, list[AnalysedResponse]] = {}
    for it in items:
        if target_id in it.record.facts:
            groups.setdefault(it.prompt_text, []).append(it)
    rows = []
    for prompt, its in groups.items():
        tm = sum(i.record.facts[target_id].mentioned for i in its)
        tr = sum(i.record.facts[target_id].recommended for i in its)
        cm = {c: sum(i.record.facts[c].mentioned for i in its if c in i.record.facts) for c in competitor_ids}
        cr = {c: sum(i.record.facts[c].recommended for i in its if c in i.record.facts) for c in competitor_ids}
        n = len(its)
        any_comp = any(v > 0 for v in cm.values())
        if tm == 0:
            status = "gap" if any_comp else "absent"
        elif any(v > tr for v in cr.values()):
            status = "behind"
        elif tm == n:
            status = "owned"
        else:
            status = "shared"
        rows.append(PromptVisibility(prompt, n, tm, tr, cm, cr, status))
    order = {"gap": 0, "behind": 1, "shared": 2, "absent": 3, "owned": 4}
    return sorted(rows, key=lambda r: (order[r.status], -r.n, r.prompt))


def competitor_evidence(items: Sequence[AnalysedResponse], competitor_id: int, target_id: int, *, limit: int = 8) -> list[dict]:
    """Stored sentences where the competitor is mentioned in responses in which the target is not (most recommended first)."""
    rows = []
    for it in items:
        f = it.record.facts.get(competitor_id)
        t = it.record.facts.get(target_id)
        if not f or not f.mentioned or (t and t.mentioned) or competitor_id not in it.evidence:
            continue
        rows.append({"prompt": it.prompt_text, "sentence": it.evidence[competitor_id], "recommended": f.recommended,
                     "platform": it.record.platform_label, "response_id": it.record.response_id})
    rows.sort(key=lambda r: (not r["recommended"], r["prompt"]))
    seen, out = set(), []
    for r in rows:
        k = (r["prompt"], r["sentence"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out[:limit]


# --------------------------------------------------------------------------- sources
def source_domains(items: Sequence[AnalysedResponse]) -> list[dict]:
    """Domains cited by providers, counted once per response. Only providers that return sources contribute."""
    cap = [i for i in items if i.record.citation_capable]
    counts: Counter = Counter()
    for it in cap:
        hosts = {strip_www(h) for h in (source_host(s) for s in it.sources) if h}
        counts.update(hosts)
    n = len(cap)
    return [{"domain": d, "responses": c, "share": c / n} for d, c in counts.most_common()] if n else []


def source_gap(items: Sequence[AnalysedResponse], target_domain: str, competitor_domains: Mapping[int, str], *, limit: int = 15) -> list[dict]:
    """Domains cited in responses where the target's own domain was not cited, with a flag for competitor domains."""
    comp = {strip_www(d.lower()): cid for cid, d in competitor_domains.items() if d}
    tgt = strip_www((target_domain or "").lower())
    cap = [i for i in items if i.record.citation_capable]
    counts: Counter = Counter()
    for it in cap:
        hosts = {strip_www(h) for h in (source_host(s) for s in it.sources) if h}
        if tgt and any(h == tgt or h.endswith("." + tgt) for h in hosts):
            continue
        counts.update(hosts)
    rows = [{"domain": d, "responses": c, "competitor_id": comp.get(d)} for d, c in counts.most_common(limit)]
    return rows


# --------------------------------------------------------------------------- brand attribute coverage ("brand genome")
def keyword_coverage(items: Sequence[AnalysedResponse], target_id: int, keywords: Sequence[str]) -> list[Metric]:
    """Of the responses that mention your brand, how many also contain each user-provided attribute/topic term?

    A term that never appears is *missing brand information in the model's answers*. N/A if the brand was never mentioned.
    """
    about = [i for i in items if i.record.facts.get(target_id, MentionFact(False)).mentioned]
    out = []
    for kw in keywords:
        rx = re.compile(r"(?<!\w)" + r"\s+".join(re.escape(p) for p in kw.split()) + r"(?!\w)", re.IGNORECASE)
        hits = sum(bool(rx.search(normalize_text(i.text))) for i in about)
        out.append(rate_metric(f"keyword:{kw}", kw, hits, len(about),
                               note="Share of responses mentioning your brand that also mention this term." if about
                               else "Your brand was not mentioned in any response, so coverage cannot be computed."))
    return out


# --------------------------------------------------------------------------- entity discovery (heuristic)
_ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,3}[.)])\s+(?:\*\*|__)?([A-Z][\w&.+'-]*(?:\s+[A-Z0-9][\w&.+'-]*){0,3})(?:\*\*|__)?")
_BOLD = re.compile(r"\*\*([A-Z][\w&.+'-]*(?:\s+[A-Z0-9][\w&.+'-]*){0,3})\*\*")
_STOP = {"The", "A", "An", "This", "That", "These", "Those", "It", "Its", "If", "For", "In", "On", "With", "You", "Your", "Key", "Pros", "Cons",
         "Best", "Top", "Pricing", "Price", "Features", "Note", "Summary", "Conclusion", "Overview", "Pro", "Con", "Tip", "Tips", "Why",
         "How", "What", "When", "Where", "Choose", "Consider", "Free", "Paid", "Cost", "Ideal", "Great", "Good", "Option", "Options"}


def discover_entities(items: Sequence[AnalysedResponse], tracked_names: Sequence[str], *, min_responses: int = 2, limit: int = 15) -> list[dict]:
    """Candidate brands that models list but you do not track yet. A heuristic over list items and **bold** names:
    results are *candidates to verify*, never facts."""
    tracked = {n.lower() for n in tracked_names}
    seen: dict[str, set[int]] = defaultdict(set)
    display: dict[str, str] = {}
    for it in items:
        text = normalize_text(it.text)
        found = []
        for line in text.split("\n"):
            m = _ITEM.match(line)
            if m:
                found.append(m.group(1))
        found += _BOLD.findall(text)
        for name in found:
            name = name.strip(" .:-")
            first = name.split()[0] if name else ""
            if not name or first in _STOP or len(name) < 3 or name.lower() in tracked:
                continue
            if any(name.lower() == t or name.lower().startswith(t + " ") for t in tracked):
                continue
            key = name.lower()
            display.setdefault(key, name)
            seen[key].add(it.record.response_id)
    rows = [{"name": display[k], "responses": len(v), "note": "Heuristic candidate extracted from lists in model answers; verify manually."}
            for k, v in seen.items() if len(v) >= min_responses]
    rows.sort(key=lambda r: (-r["responses"], r["name"].lower()))
    return rows[:limit]
