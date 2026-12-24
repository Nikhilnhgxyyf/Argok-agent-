"""Deterministic brand detection in AI responses (no AI calls, no randomness). Detector ``det-1``.

For every tracked entity (your brand or a competitor) and every stored response this module decides:

* ``mentioned``     name / alias / domain appears with word boundaries ("Acme" does not match "Acmeville").
                    Matching is case-insensitive unless the entity is case-sensitive, and (det-2) tolerant of the common
                    written forms of a multi-word name: "boAt Lifestyle" also matches "boat-lifestyle", "boat_lifestyle"
                    and "boatlifestyle" (joined form only when the name has >= 6 letters). A domain's bare label
                    ("boat-lifestyle" from boat-lifestyle.com) counts as a name form when it has >= 5 characters.
                    See ``match_forms(entity)`` for the exact list shown to users.
* ``recommended``   a recommendation cue applies to the entity (rules below). Recommended implies mentioned.
* ``cited``         a *source URL returned by the provider* has the entity's domain. ``None`` (not measurable) when the
                    provider cannot return sources or the entity has no domain. URLs written inside the answer text are
                    reported separately as ``url_in_text`` and are NOT counted as citations (models can invent URLs).
* ``first_pos``     character offset of the first mention; ``rank`` = order of first mention among tracked entities.
* ``sentiment``     mean VADER compound over sentences that mention the entity, with ``sentiment_n`` sentences. Callers
                    must apply ``MIN_SENTIMENT_EVIDENCE`` before displaying it (it stays an *estimate*).

Recommendation rules (documented limitations in docs/METHODOLOGY.md; accuracy is measurable against human labels):

1. Text is split into sentences, then clauses (on ';', 'but', 'while', 'whereas', 'however', 'although', dashes).
2. A clause recommends the entities it mentions when it contains a positive cue ("I recommend", "best choice",
   "go with", "top pick", ...), unless the cue is negated earlier in the same clause ("not", "wouldn't", "avoid", ...)
   or the sentence is a question.
3. If the clause contains a contrast marker ("over", "instead of", "than", "unlike", "vs"), only entities mentioned
   *before* the marker are recommended ("I recommend Acme over Rival" -> Acme only).
4. Items of a list that follows an intro line with a positive cue ("Top picks:", "## Best CRMs", "...the best options:")
   are recommended for the item's subject (the entity mentioned first in the item). Lists under negative headings
   ("Avoid:", "Not recommended") never recommend.
Known limitations: sarcasm, implicit endorsements without cue words, pronoun references ("It is the best"), and
ambiguous brand names (e.g. a brand called "Apple" or "Notion" matches the ordinary word unless case-sensitive).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence
from urllib.parse import urlsplit

from ..security import host_matches_domain, normalize_domain, source_host

DETECTOR_VERSION = "det-2"
MAX_TEXT_CHARS = 200_000
EVIDENCE_CHARS = 240


_SEP_SPLIT = re.compile(r"[\s\-_]+")
MIN_JOINED_CHARS = 6        # "Third Co" -> "ThirdCo" is allowed; "Go Pro" -> "GoPro" is not inferred (too short to be safe)
MIN_DOMAIN_LABEL = 8        # a hyphen-less domain label shorter than this ("third" of third.dev) is too ambiguous to be a name form


def domain_label(domain: str) -> str:
    """'www.boat-lifestyle.com' -> 'boat-lifestyle' (the first label after dropping www). Empty if not derivable."""
    d = normalize_domain(domain) if domain else ""
    if not d:
        return ""
    d = d[4:] if d.startswith("www.") else d
    return d.split(".", 1)[0]


@dataclass(frozen=True)
class Entity:
    id: int
    name: str
    aliases: tuple[str, ...] = ()
    domain: str = ""
    case_sensitive: bool = False
    role: str = "competitor"          # 'target' | 'competitor'

    @property
    def terms(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for t in (self.name, *self.aliases):
            t = (t or "").strip()
            if t:
                seen.setdefault(t, None)
        return tuple(seen)

    @property
    def match_terms(self) -> tuple[str, ...]:
        """Names + aliases + the domain's bare label (when long enough). All matched with word boundaries."""
        seen: dict[str, None] = {t.lower(): None for t in self.terms}
        out = list(self.terms)
        if self.domain:
            try:
                lab = domain_label(self.domain)
            except ValueError:
                lab = ""
            if lab and (len(lab) >= MIN_DOMAIN_LABEL or "-" in lab) and lab.lower() not in seen:
                out.append(lab)
        return tuple(out)


def match_forms(e: Entity) -> list[str]:
    """Human-readable list of the written forms that will be recognised (transparency for the Brand Inventory page)."""
    forms: list[str] = []
    for t in e.match_terms:
        toks = [x for x in _SEP_SPLIT.split(t) if x]
        forms.append(t)
        if len(toks) > 1:
            for sep in (" ", "-", "_"):
                forms.append(sep.join(toks))
            if len("".join(toks)) >= MIN_JOINED_CHARS:
                forms.append("".join(toks))
    if e.domain:
        forms.append(e.domain)
    seen, out = set(), []
    for f in forms:
        k = f.lower()
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


@dataclass
class Detection:
    entity_id: int
    mentioned: bool = False
    recommended: bool = False
    cited: Optional[bool] = None
    url_in_text: bool = False
    first_pos: Optional[int] = None
    rank: Optional[int] = None
    evidence: str = ""
    sentiment: Optional[float] = None
    sentiment_n: int = 0
    detector_version: str = DETECTOR_VERSION
    recommend_reason: str = ""          # human-readable rule that fired (shown in the evidence viewer)

    def to_row(self, brand_id: Optional[int] = None) -> dict:
        return {
            "brand_id": brand_id if brand_id is not None else self.entity_id,
            "mentioned": int(self.mentioned), "recommended": int(self.recommended),
            "cited": None if self.cited is None else int(self.cited), "url_in_text": int(self.url_in_text),
            "first_pos": self.first_pos, "rank": self.rank, "evidence": self.evidence,
            "sentiment": self.sentiment, "sentiment_n": self.sentiment_n, "detector_version": self.detector_version,
        }


# --------------------------------------------------------------------------------------------- normalisation
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})


def normalize_text(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")[:MAX_TEXT_CHARS].translate(_QUOTES)
    return t.replace("\r\n", "\n").replace("\r", "\n")


# --------------------------------------------------------------------------------------------- matching
def _term_regex(term: str) -> str:
    """Word-bounded pattern for a name. Words separated by space/hyphen/underscore are interchangeable; the separator may
    be absent ("ThirdCo") only when the joined name is long enough to be unambiguous."""
    parts = [re.escape(p) for p in _SEP_SPLIT.split(term.strip()) if p]
    if not parts:
        return r"(?!)"                      # a term made only of separators never matches
    if len(parts) > 1 and len("".join(_SEP_SPLIT.split(term))) >= MIN_JOINED_CHARS:
        sep = r"[\s\-_]*"
    else:
        sep = r"[\s\-_]+"
    return r"(?<!\w)" + sep.join(parts) + r"(?!\w)"


def _domain_regex(domain: str) -> str:
    # sub.acme.com and www.acme.com match; notacme.com, acme.com.evil.net and evil-acme.com do not
    # The second lookbehind only lets a match start at the beginning of a dotted chain. Without it every "a." inside a long
    # "a.a.a.a..." string restarts the scan, and one odd page or pasted answer could keep the app busy for minutes.
    return r"(?<![\w-])(?<![\w-]\.)(?:[\w-]+\.)*" + re.escape(domain) + r"(?![\w-]|\.\w)"


_URL_RX = re.compile(r"(?:https?://|www\.)[^\s<>\")\]]+", re.IGNORECASE)


def mask_urls(text: str) -> str:
    """Replace URLs with spaces of equal length so brand *names* are not matched inside URLs
    (e.g. 'acme' in https://acme.com.evil.net). Offsets are preserved. Domain matching uses the original text."""
    return _URL_RX.sub(lambda m: " " * len(m.group()), text)


@dataclass
class _Matcher:
    entity: Entity
    name_rx: Optional[re.Pattern]
    domain_rx: Optional[re.Pattern]
    domain: str

    @classmethod
    def build(cls, e: Entity) -> "_Matcher":
        flags = 0 if e.case_sensitive else re.IGNORECASE
        terms = sorted(e.match_terms, key=len, reverse=True)
        name_rx = re.compile("|".join(_term_regex(t) for t in terms), flags) if terms else None
        dom = normalize_domain(e.domain) if e.domain else ""
        dom_rx = re.compile(_domain_regex(dom), re.IGNORECASE) if dom else None
        return cls(e, name_rx, dom_rx, dom)

    def first(self, text: str) -> Optional[tuple[int, int]]:
        best: Optional[tuple[int, int]] = None
        masked = mask_urls(text)
        for rx, src in ((self.name_rx, masked), (self.domain_rx, text)):
            if rx is not None:
                m = rx.search(src)
                if m and (best is None or m.start() < best[0]):
                    best = (m.start(), m.end())
        return best

    def all(self, text: str) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        masked = mask_urls(text)
        for rx, src in ((self.name_rx, masked), (self.domain_rx, text)):
            if rx is not None:
                out.extend((m.start(), m.end()) for m in rx.finditer(src))
        return sorted(out)

    def url_in_text(self, text: str) -> bool:
        return bool(self.domain_rx and self.domain_rx.search(text))


# --------------------------------------------------------------------------------------------- segmentation
_ABBREV = {"e.g", "i.e", "vs", "etc", "inc", "ltd", "co", "corp", "mr", "mrs", "ms", "dr", "st", "no", "approx", "fig", "u.s", "u.k"}
_END = re.compile(r"[.!?]+(?=\s|$)|\n")


def split_sentences(text: str) -> list[tuple[int, str]]:
    """(start_offset, sentence) pairs. Splits on newlines and sentence enders; protects common abbreviations."""
    out: list[tuple[int, str]] = []
    start = 0
    for m in _END.finditer(text):
        end = m.end()
        if m.group() != "\n":
            before = text[start:m.start()]
            last = re.split(r"\s", before.strip())[-1].lower().strip("()[]\"'*_") if before.strip() else ""
            nxt = text[end:end + 2].lstrip()
            if last in _ABBREV or re.fullmatch(r"[a-z]", last) or (nxt[:1].islower() and m.group().startswith(".")):
                continue
        seg = text[start:end]
        if seg.strip():
            out.append((start + (len(seg) - len(seg.lstrip())), seg.strip()))
        start = end
    tail = text[start:]
    if tail.strip():
        out.append((start + (len(tail) - len(tail.lstrip())), tail.strip()))
    return out


_CLAUSE_SPLIT = re.compile(r"\s*(?:;|\bbut\b|\bwhile\b|\bwhereas\b|\bhowever\b|\balthough\b|\bthough\b|\byet\b| - |--)\s*", re.IGNORECASE)


def split_clauses(sentence: str) -> list[tuple[int, str]]:
    out, pos = [], 0
    for m in _CLAUSE_SPLIT.finditer(sentence):
        if m.start() > pos:
            out.append((pos, sentence[pos:m.start()]))
        pos = m.end()
    if pos < len(sentence):
        out.append((pos, sentence[pos:]))
    return [(o, c) for o, c in out if c.strip()]


# --------------------------------------------------------------------------------------------- cue vocabulary
_POS_CUES = [
    r"\brecommend(?:s|ed|ing)?\b", r"\bi(?:'d| would| will) (?:suggest|go with|choose|pick|pick)\b", r"\bgo with\b",
    r"\bbest (?:choice|option|pick|overall|for|bet|fit|solution|tool|platform|crm)\b", r"\btop (?:pick|choice|option|recommendation|contender)\b",
    r"\bmy (?:top )?(?:pick|choice|favou?rite)\b", r"\byou should (?:use|choose|try|consider|pick|go|start)\b",
    r"\bideal (?:for|choice|option)\b", r"\b(?:great|good|solid|excellent|strong|smart|safe|easy) (?:choice|option|pick|fit|bet)\b",
    r"\bworth (?:considering|a look|trying|checking)\b", r"\bstands? out\b", r"\bhighly (?:rated|regarded|recommended)\b",
    r"\bperfect for\b", r"\bgo-to\b", r"\bis (?:the )?(?:best|top|leading|number one|#1)\b", r"\bour (?:top )?pick\b",
]
POS_CUE_RX = re.compile("|".join(_POS_CUES), re.IGNORECASE)
_NEGATORS = re.compile(
    r"\b(?:not|never|no longer|nobody|none|nothing|without|cannot|avoid|hardly|unlikely)\b|n't\b|\bno\b", re.IGNORECASE)
_NEG_ANYWHERE = re.compile(r"\bnot recommended\b|\bunrecommended\b|\bavoid\b|\bsteer clear\b|\bwouldn'?t recommend\b", re.IGNORECASE)
_CONTRAST = re.compile(r"\b(?:over|instead of|rather than|than|unlike|versus|vs\.?|compared (?:to|with)|ahead of|beats?|beating)\b", re.IGNORECASE)

_HEAD_POS = re.compile(
    r"\b(?:top|best|recommended|recommendations?|my picks?|our picks?|picks?|go-to|winners?|suggested|leading|favou?rites?)\b", re.IGNORECASE)
_HEAD_NEG = re.compile(r"\b(?:avoid|not recommended|worst|skip|steer clear|don'?t)\b", re.IGNORECASE)
_LIST_ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,3}[.)])\s+")
_HEADING_LINE = re.compile(r"^\s*(?:#{1,6}\s|\*\*.+\*\*\s*:?\s*$)")


def _cue_in_clause(clause: str) -> Optional[re.Match]:
    """First positive cue not negated within the clause."""
    for m in POS_CUE_RX.finditer(clause):
        before = clause[:m.start()]
        if _NEGATORS.search(before[-60:]):
            continue
        if _NEG_ANYWHERE.search(clause):
            continue
        return m
    return None


# --------------------------------------------------------------------------------------------- sentiment
_VADER = None


def _vader():
    global _VADER
    if _VADER is None:
        try:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
            _VADER = SentimentIntensityAnalyzer()
        except Exception:      # optional dependency: sentiment simply becomes unavailable
            _VADER = False
    return _VADER or None


def sentence_sentiment(sentence: str) -> Optional[float]:
    a = _vader()
    return None if a is None else float(a.polarity_scores(sentence)["compound"])


# --------------------------------------------------------------------------------------------- main analysis
def _list_recommendations(text: str, matchers: Sequence[_Matcher]) -> dict[int, str]:
    """Entities recommended through the 'intro line with positive cue -> list items' pattern."""
    lines = text.split("\n")
    result: dict[int, str] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        is_intro = bool(stripped) and not _LIST_ITEM.match(line) and (
            stripped.endswith(":") or stripped.startswith("#") or bool(_HEADING_LINE.match(line)))
        if is_intro and not stripped.endswith("?"):
            if _HEAD_NEG.search(stripped):
                polarity = False
            elif _HEAD_POS.search(stripped):
                polarity = True
            else:
                i += 1
                continue
            j = i + 1
            while j < len(lines):
                item = lines[j]
                if not item.strip():
                    j += 1
                    continue
                if _LIST_ITEM.match(item) or (item.startswith((" ", "\t")) and j > i + 1):
                    if polarity and _LIST_ITEM.match(item):
                        body = _LIST_ITEM.sub("", item, count=1)
                        firsts = [(mt.first(body), mt.entity.id) for mt in matchers]
                        firsts = [(f[0], eid) for f, eid in firsts if f]
                        if firsts:
                            eid = min(firsts)[1]
                            result.setdefault(eid, f"listed under \"{stripped[:60]}\"")
                    j += 1
                    continue
                break
            i = j
            continue
        i += 1
    return result


def _contrast_exclusion(clause: str, cue: re.Match, contrast: Optional[re.Match]) -> Optional[tuple[int, int]]:
    """Character range of the clause whose entities are the *comparand*, not the recommended option.

    * marker after the cue  ("I recommend Acme over Rival"): everything from the marker on is excluded.
    * marker before the cue ("Compared to Rival, Acme is the best choice"): the comparand, from the marker up to the
      next comma (or the cue), is excluded.
    """
    if contrast is None:
        return None
    if contrast.start() >= cue.start():
        return contrast.start(), len(clause)
    comma = clause.find(",", contrast.end())
    end = min(x for x in (comma if comma != -1 else len(clause), cue.start()))
    return contrast.end(), end


def analyze_response(text: str, entities: Sequence[Entity], sources: Iterable[dict] = (), citation_capable: bool = False) -> list[Detection]:
    """Analyse one response for every tracked entity. Returns one Detection per entity, in the input order."""
    text = normalize_text(text)
    matchers = [_Matcher.build(e) for e in entities]
    src_hosts: list[str] = []
    for s in sources or ():
        h = source_host(s)          # None for redirect/tracking hosts and unparseable URLs: unknown, never a match
        if h:
            src_hosts.append(h)

    dets: dict[int, Detection] = {e.id: Detection(entity_id=e.id) for e in entities}
    sentences = split_sentences(text)

    for mt in matchers:
        d = dets[mt.entity.id]
        spans = mt.all(text)
        if spans:
            d.mentioned = True
            d.first_pos = spans[0][0]
        d.url_in_text = mt.url_in_text(text)
        # citation: only provider-returned sources count; None = not measurable
        if mt.domain and citation_capable:
            d.cited = any(host_matches_domain(h, mt.domain) for h in src_hosts)
        else:
            d.cited = None

    # sentences mentioning each entity -> evidence + sentiment
    for mt in matchers:
        d = dets[mt.entity.id]
        if not d.mentioned:
            continue
        sents = [s for _, s in sentences if mt.first(s)]
        if sents:
            d.evidence = sents[0][:EVIDENCE_CHARS]
            scores = [v for v in (sentence_sentiment(s) for s in sents) if v is not None]
            d.sentiment_n = len(scores)
            d.sentiment = sum(scores) / len(scores) if scores else None

    # recommendation: clause rules
    for _, sent in sentences:
        if sent.rstrip().endswith("?"):
            continue
        for _, clause in split_clauses(sent):
            cue = _cue_in_clause(clause)
            if not cue:
                continue
            contrast = _CONTRAST.search(clause)
            excluded = _contrast_exclusion(clause, cue, contrast)
            for mt in matchers:
                m = mt.first(clause)
                if not m or (excluded and excluded[0] <= m[0] < excluded[1]):
                    continue
                d = dets[mt.entity.id]
                if not d.recommended:
                    d.recommended = True
                    d.recommend_reason = f"cue \"{cue.group(0)}\""
                    if not d.evidence:
                        d.evidence = sent[:EVIDENCE_CHARS]

    # recommendation: list-under-heading rule
    for eid, why in _list_recommendations(text, matchers).items():
        d = dets[eid]
        if d.mentioned and not d.recommended:
            d.recommended = True
            d.recommend_reason = why

    for d in dets.values():                         # invariant: recommended implies mentioned
        if d.recommended and not d.mentioned:
            d.recommended = False

    # prominence rank = order of first mention among tracked entities (ties -> input order)
    ordered = sorted((d for d in dets.values() if d.mentioned), key=lambda d: (d.first_pos, [e.id for e in entities].index(d.entity_id)))
    for r, d in enumerate(ordered, 1):
        d.rank = r
    return [dets[e.id] for e in entities]


def ambiguity_warning(e: Entity) -> Optional[str]:
    """Names likely to match ordinary words. Shown in the UI so users can set case-sensitive matching."""
    n = e.name.strip()
    if len(n) <= 3:
        return f"'{n}' is very short and may match unrelated text."
    if n.islower() and n.isalpha() and not e.case_sensitive and len(n.split()) == 1:
        return f"'{n}' looks like an ordinary word; consider case-sensitive matching or an alias such as '{n} Inc'."
    return None
