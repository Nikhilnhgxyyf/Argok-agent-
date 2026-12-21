"""Fact Drift Engine ``drift-v1``: compare stored AI answers with facts *you* provided. Deterministic, no AI calls.

A "fact" is a user-provided truth ("Starter plan costs $29/month") with optional ``expected`` values a correct answer
should contain and ``outdated`` values that are known to be stale. For every (fact, response) pair the engine returns one
of four statuses. It never decides that an answer is *wrong*; it reports what text matched and how strong the match is.

* ``stale_value``       a value you marked outdated appears (whole-token match) in a sentence that also talks about the
                        topic. Strength ``text_match``: the text is there; whether the sentence is really about this fact is
                        for a human to confirm.
* ``possible_conflict`` the sentence talks about the topic and states a *currency, percentage or year* that differs from
                        every expected value of the same kind. Strength ``heuristic``: review before acting.
* ``consistent``        an expected value appears in a sentence about the topic.
* ``not_addressed``     no sentence about the topic (or nothing to compare). Not a problem by itself.

"About the topic" = the sentence shares >= 2 content words with the fact's key + claim (or the only one it has). Limits
(also in docs/METHODOLOGY.md): paraphrases without the figure are invisible; negations ("no longer $29") still match;
non-numeric expected values can be found (consistent) but never produce a conflict.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from .brand_detection import normalize_text, split_sentences

DRIFT_VERSION = "drift-v1"

STATUS_STALE = "stale_value"
STATUS_CONFLICT = "possible_conflict"
STATUS_OK = "consistent"
STATUS_NONE = "not_addressed"
SEVERITY = {STATUS_STALE: "high", STATUS_CONFLICT: "medium", STATUS_OK: "none", STATUS_NONE: "none"}
STRENGTH = {STATUS_STALE: "text_match", STATUS_CONFLICT: "heuristic", STATUS_OK: "text_match", STATUS_NONE: "none"}
MAX_EVIDENCE_CHARS = 320

_STOP = frozenset("""a an and are as at be by for from has have in is it its of on or per that the their this to was were will with
you your we our us not no can may more most than then so if but about into over under up out all any each also been being""".split())
_CUR = r"(?:US\$|USD|INR|EUR|GBP|Rs\.?|[$₹€£])"
_MONEY_RE = re.compile(rf"(?<![\w$₹€£])({_CUR})\s?(\d[\d,]*(?:\.\d+)?)(?:\s?(k|m|million|thousand)\b)?", re.I)
_PCT_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s?(?:%|percent\b)", re.I)
_YEAR_RE = re.compile(r"(?<![\d$₹€£.,])((?:19|20)\d{2})(?![\d%])")
_CUR_NORM = {"$": "USD", "us$": "USD", "usd": "USD", "₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "€": "EUR", "eur": "EUR",
             "£": "GBP", "gbp": "GBP"}
_MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}


def _ascii_fold(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").casefold()


def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9\-]{2,}", _ascii_fold(s)) if w not in _STOP}


def _money(text: str) -> list[tuple[str, float]]:
    out = []
    for m in _MONEY_RE.finditer(_ascii_fold(text)):
        cur = _CUR_NORM.get(m.group(1).lower().rstrip("."), None) or _CUR_NORM.get(m.group(1).lower())
        if not cur:
            continue
        try:
            val = float(m.group(2).replace(",", ""))
        except ValueError:
            continue
        out.append((cur, val * _MULT.get((m.group(3) or "").lower(), 1.0)))
    return out


def _percents(text: str) -> list[float]:
    return [float(m.group(1)) for m in _PCT_RE.finditer(_ascii_fold(text))]


def _years(text: str) -> list[int]:
    return [int(m.group(1)) for m in _YEAR_RE.finditer(_ascii_fold(text))]


def _value_kind(value: str) -> str:
    v = _ascii_fold(value).strip()
    if _MONEY_RE.fullmatch(v):
        return "currency"
    if _PCT_RE.fullmatch(v):
        return "percent"
    if re.fullmatch(r"(?:19|20)\d{2}", v):
        return "year"
    return "text"


def find_value(value: str, text: str) -> bool:
    """Whole-token, case/format-insensitive search ("$19" does not match "$19.99" or "$190")."""
    v, t = _ascii_fold(value).strip(), _ascii_fold(text)
    if not v:
        return False
    pat = (r"(?<!\w)" if re.match(r"\w", v[0]) else r"(?<![\w])") + re.escape(v) + (r"(?!\w|[.,]\d)" if re.search(r"\w$", v) else r"(?![\w.,]\d)")
    # tolerate thousands separators the other way round: "$1,000" vs "$1000"
    if re.search(pat, t):
        return True
    if _value_kind(value) == "currency":
        mv = _money(value)
        return bool(mv) and any(abs(c - mv[0][1]) < 0.005 and cur == mv[0][0] for cur, c in _money(text))
    return False


@dataclass(frozen=True)
class DriftFinding:
    fact_id: int
    fact_key: str
    response_id: Optional[int]
    prompt_text: str
    platform_label: str
    provider: str
    model: str
    status: str
    severity: str
    strength: str
    matched: str            # the value that triggered the finding ("" for not_addressed)
    evidence: str           # the exact sentence from the response
    expected: tuple
    message: str


@dataclass
class DriftReport:
    version: str = DRIFT_VERSION
    findings: list[DriftFinding] = field(default_factory=list)
    checked_responses: int = 0
    checked_facts: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    per_fact: dict[str, dict[str, int]] = field(default_factory=dict)
    note: str = ("Text-match evidence only: ARGOS reports what the answer says, not whether it is wrong. "
                 "Facts are user-provided; confirm each flagged sentence before acting.")

    @property
    def flagged(self) -> list[DriftFinding]:
        return [f for f in self.findings if f.status in (STATUS_STALE, STATUS_CONFLICT)]


def _applies(fact: dict, region: str, language: str) -> bool:
    fr, fl = (fact.get("region") or "").strip().lower(), (fact.get("language") or "").strip().lower()
    if fr and region and fr != region.strip().lower():
        return False
    if fl and language and fl != language.strip().lower():
        return False
    return True


def _topic_tokens(fact: dict) -> set[str]:
    return _tokens(fact["key"].replace("_", " ").replace("-", " ")) | _tokens(fact.get("claim", ""))


def _clip(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= MAX_EVIDENCE_CHARS else s[:MAX_EVIDENCE_CHARS - 1] + "…"


def check_fact_against_text(fact: dict, text: str) -> tuple[str, str, str]:
    """(status, matched_value, evidence_sentence) for one fact and one response text."""
    text = normalize_text(text)
    topic = _topic_tokens(fact)
    need = 2 if len(topic) >= 2 else 1
    expected = [str(x) for x in fact.get("expected", []) if str(x).strip()]
    outdated = [str(x) for x in fact.get("outdated", []) if str(x).strip()]
    kinds = {_value_kind(x) for x in expected}
    best_ok: Optional[tuple[str, str]] = None
    conflict: Optional[tuple[str, str]] = None
    for _, sent in split_sentences(text):
        if len(_tokens(sent) & topic) < need:
            continue
        for o in outdated:                       # outdated wins immediately: it is the strongest evidence we can have
            if find_value(o, sent) and not any(find_value(e, sent) for e in expected):
                return STATUS_STALE, o, sent
        hit = next((e for e in expected if find_value(e, sent)), None)
        if hit:
            best_ok = best_ok or (hit, sent)
            continue
        if conflict is None:
            odd: Optional[str] = None
            if "currency" in kinds:
                exp_cur = {c for e in expected if _value_kind(e) == "currency" for c, _ in _money(e)}
                found = [(c, v) for c, v in _money(sent) if c in exp_cur]
                if found:
                    odd = f"{found[0][1]:g} {found[0][0]}"
            if odd is None and "percent" in kinds and _percents(sent):
                odd = f"{_percents(sent)[0]:g}%"
            if odd is None and "year" in kinds and _years(sent):
                odd = str(_years(sent)[0])
            if odd is not None:
                conflict = (odd, sent)
    if conflict:
        return STATUS_CONFLICT, conflict[0], conflict[1]
    if best_ok:
        return STATUS_OK, best_ok[0], best_ok[1]
    return STATUS_NONE, "", ""


def _message(status: str, fact: dict, matched: str) -> str:
    if status == STATUS_STALE:
        return f"Contains \"{matched}\", which you marked as outdated for '{fact['key']}'. Confirm the sentence is about this fact."
    if status == STATUS_CONFLICT:
        return (f"States {matched} where '{fact['key']}' expects {', '.join(map(str, fact.get('expected', []))) or 'a different value'}. "
                "Possible conflict; may be a different product, plan or date.")
    if status == STATUS_OK:
        return f"Matches your expected value \"{matched}\" for '{fact['key']}'."
    return f"No sentence in this answer addresses '{fact['key']}'."


def check_facts(facts: Sequence[dict], responses: Iterable[dict], *, region: str = "", language: str = "") -> DriftReport:
    """Check every active fact against every OK response. ``responses`` are repository response dicts."""
    rep = DriftReport()
    active = [f for f in facts if f.get("active", True) and _applies(f, region, language)]
    rep.checked_facts = len(active)
    counts = {STATUS_STALE: 0, STATUS_CONFLICT: 0, STATUS_OK: 0, STATUS_NONE: 0}
    for f in active:
        rep.per_fact[f["key"]] = dict(counts)
    for r in responses:
        if r.get("status", "ok") != "ok" or not (r.get("text") or "").strip():
            continue
        rep.checked_responses += 1
        for f in active:
            status, matched, sent = check_fact_against_text(f, r["text"])
            counts[status] += 1
            rep.per_fact[f["key"]][status] += 1
            if status == STATUS_NONE:
                continue                           # not stored as a finding; counted only
            rep.findings.append(DriftFinding(
                fact_id=int(f.get("id") or 0), fact_key=f["key"], response_id=r.get("id"), prompt_text=r.get("prompt_text", ""),
                platform_label=r.get("platform_label", ""), provider=r.get("provider", ""), model=r.get("model", ""), status=status,
                severity=SEVERITY[status], strength=STRENGTH[status], matched=matched, evidence=_clip(sent),
                expected=tuple(map(str, f.get("expected", []))), message=_message(status, f, matched)))
    rep.counts = counts
    order = {STATUS_STALE: 0, STATUS_CONFLICT: 1, STATUS_OK: 2}
    rep.findings.sort(key=lambda x: (order.get(x.status, 9), x.fact_key, x.response_id or 0))
    return rep
