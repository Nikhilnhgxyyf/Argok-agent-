"""Chunk Extractability & Pre-Publish Draft Scorer ``extract-v1``. Deterministic, no AI calls.

AI answer engines lift short passages ("chunks") out of a page. A chunk is easy to lift when it makes sense on its own.
This module splits a page or draft into heading-led chunks and scores how self-contained each one is, plus the document's
structure, entity presence and schema. It is a *readability proxy*: it measures properties that make a passage easy to
quote, NOT whether any AI will cite it. Quality is always ``estimated``.

Chunk score (0-100) = weighted sum of: length fit 0.25, answer-first opening 0.25 (no dangling "This/It/They"),
entity named 0.20, concrete detail (number/date/price) 0.15, descriptive heading 0.15.
Document score = chunk clarity 0.35, structure 0.25, entity presence 0.15, schema 0.15 (HTML only), answer blocks 0.10,
renormalised over the components that could be measured (plain-text drafts have no schema -> excluded, never scored 0).

Suggested FAQ/answer blocks are built only from the page's own sentences and from facts the user supplied; nothing is invented.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from .fact_drift import check_fact_against_text, STATUS_STALE, STATUS_CONFLICT, STATUS_OK, _tokens

EXTRACT_VERSION = "extract-v1"
WEIGHTS = {"chunk_clarity": 0.35, "structure": 0.25, "entity_presence": 0.15, "schema": 0.15, "answer_blocks": 0.10}
CHUNK_WEIGHTS = {"length": 0.25, "opening": 0.25, "entity": 0.20, "specifics": 0.15, "heading": 0.15}
MAX_CHARS = 400_000
IDEAL_WORDS = (40, 150)
MAX_CHUNK_WORDS = 180
ANSWER_MAX_WORDS = 80
_DANGLING = re.compile(r"^\s*(this|that|these|those|it|its|they|them|he|she|such|however|also|but|and|therefore|thus|as mentioned|as noted|the above|the following)\b", re.I)
_QUESTION_START = re.compile(r"^(what|why|how|when|where|who|which|can|does|do|is|are|should|will)\b", re.I)
_SPECIFIC = re.compile(r"(\d|[$₹€£]|%|\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\b)", re.I)
_SCHEMA_GOOD = {"organization", "localbusiness", "article", "blogposting", "newsarticle", "product", "softwareapplication", "faqpage", "howto",
                "person", "website", "webpage", "service", "breadcrumblist", "qapage", "corporation"}


@dataclass
class Chunk:
    heading: str
    level: int
    text: str
    words: int
    score: float
    parts: dict[str, float]
    issues: list[str] = field(default_factory=list)


@dataclass
class AnswerBlock:
    question: str
    answer: str
    origin: str          # "page" (own sentences) | "fact" (user-provided ground truth)
    note: str = "Draft: edit before publishing."


@dataclass
class ExtractReport:
    version: str = EXTRACT_VERSION
    score: Optional[float] = None
    quality: str = "estimated"
    components: dict[str, Optional[float]] = field(default_factory=dict)
    components_used: list[str] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    answer_blocks: list[AnswerBlock] = field(default_factory=list)
    schema_types: list[str] = field(default_factory=list)
    word_count: int = 0
    note: str = ("Readability proxy for quotable passages. It does not predict whether any AI engine will cite the page.")

    @property
    def weakest_chunks(self) -> list[Chunk]:
        return sorted(self.chunks, key=lambda c: c.score)[:5]


# ---------------------------------------------------------------------------------------------------- parsing
@dataclass
class _Doc:
    title: str
    blocks: list[tuple[int, str, str]]        # (heading_level, heading_text, body_text) in order; level 0 = before any heading
    headings: list[tuple[int, str]]
    list_blocks: int
    schema_types: Optional[list[str]]         # None = not measurable (plain text)
    has_faq_schema: bool


def _words(s: str) -> int:
    return len(re.findall(r"\w+", s))


def _jsonld_types(node, out: list[str]) -> None:
    if isinstance(node, dict):
        t = node.get("@type")
        for x in (t if isinstance(t, list) else [t]):
            if isinstance(x, str):
                out.append(x)
        for v in node.values():
            _jsonld_types(v, out)
    elif isinstance(node, list):
        for v in node:
            _jsonld_types(v, out)


def _parse_html(html: str) -> _Doc:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    types: list[str] = []
    for sc in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            _jsonld_types(json.loads(sc.string or sc.get_text() or ""), types)
        except (ValueError, TypeError):
            continue
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg"]):
        t.decompose()
    title = (soup.title.get_text(" ", strip=True) if soup.title else "")
    root = soup.body or soup
    blocks: list[tuple[int, str, str]] = []
    headings: list[tuple[int, str]] = []
    cur_level, cur_head, buf = 0, "", []
    lists = 0

    def flush():
        nonlocal buf
        body = " ".join(x for x in buf if x).strip()
        if body or cur_head:
            blocks.append((cur_level, cur_head, body))
        buf = []
    # Text is taken once, from the outermost block. A <p> inside a <li> used to be counted twice, and a page with thousands of
    # unclosed tags (each nested in the last) took minutes to read.
    in_block: set[int] = set()
    seen_lists: set[int] = set()
    for el in root.find_all(re.compile(r"^(h[1-6]|p|li|table|blockquote|dd|dt)$")):
        name = el.name
        heading = len(name) == 2 and name[0] == "h"
        nested = False
        for parent in el.parents:
            if id(parent) in in_block:
                nested = True
                break
        if nested:
            in_block.add(id(el))
            continue
        in_block.add(id(el))
        txt = el.get_text(" ", strip=True)
        if not txt:
            continue
        if name[0] == "h" and len(name) == 2:
            flush()
            cur_level, cur_head = int(name[1]), txt
            headings.append((cur_level, txt))
        else:
            if name == "li":
                lists += 1 if id(el.parent) not in seen_lists else 0      # one list per parent, however many items
                seen_lists.add(id(el.parent))
            if name == "table":
                lists += 1
            buf.append(txt)
    flush()
    if not title and headings:
        title = headings[0][1]
    return _Doc(title, blocks, headings, lists, types, any(t.lower() == "faqpage" for t in types))


def _parse_text(text: str) -> _Doc:
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)       # front matter
    blocks: list[tuple[int, str, str]] = []
    headings: list[tuple[int, str]] = []
    cur_level, cur_head, buf, lists, in_list = 0, "", [], 0, False

    def flush():
        nonlocal buf
        body = " ".join(buf).strip()
        if body or cur_head:
            blocks.append((cur_level, cur_head, body))
        buf = []
    for line in text.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*\S)\s*$", line)
        if m:
            flush()
            cur_level, cur_head = len(m.group(1)), m.group(2).strip("# ").strip()
            headings.append((cur_level, cur_head))
            in_list = False
            continue
        if re.match(r"^\s*([-*+]|\d+[.)])\s+", line):
            if not in_list:
                lists += 1
            in_list = True
            buf.append(re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", line).strip())
        else:
            in_list = False
            if line.strip():
                buf.append(line.strip())
            else:
                buf.append("")
    flush()
    title = headings[0][1] if headings else ""
    return _Doc(title, blocks, headings, lists, None, False)


def parse_document(content: str, kind: str = "auto") -> _Doc:
    content = (content or "")[:MAX_CHARS]
    if kind == "auto":
        kind = "html" if re.search(r"<\s*(html|body|h[1-6]|p|div|article|section)\b", content, re.I) else "text"
    return _parse_html(content) if kind == "html" else _parse_text(content)


# ---------------------------------------------------------------------------------------------------- chunks
def _sentences(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", s.strip()) if x.strip()]


def _split_long(body: str) -> list[str]:
    if _words(body) <= MAX_CHUNK_WORDS:
        return [body]
    parts, cur, n = [], [], 0
    for s in _sentences(body):
        w = _words(s)
        if cur and n + w > MAX_CHUNK_WORDS:
            parts.append(" ".join(cur))
            cur, n = [], 0
        cur.append(s)
        n += w
    if cur:
        parts.append(" ".join(cur))
    return parts


def _length_fit(w: int) -> float:
    lo, hi = IDEAL_WORDS
    if lo <= w <= hi:
        return 1.0
    if w < lo:
        return max(0.0, w / lo) if w >= 10 else 0.0
    return max(0.2, 1.0 - (w - hi) / 200.0)


def score_chunk(heading: str, level: int, text: str, entities: Sequence[str]) -> Chunk:
    w = _words(text)
    issues: list[str] = []
    first = (_sentences(text) or [""])[0]
    fw = _words(first)
    opening = 1.0
    if _DANGLING.match(first):
        opening -= 0.6
        issues.append("Starts with a reference to something outside the chunk (This/It/They…); an AI quoting it alone loses the subject.")
    if fw < 6:
        opening -= 0.3
    elif fw > 40:
        opening -= 0.3
        issues.append("The opening sentence is very long; lead with a short direct answer.")
    opening = max(0.0, opening)
    low = text.lower()
    if entities:
        entity = 1.0 if any(e.lower() in low for e in entities if e) else 0.0
        if not entity:
            issues.append("Never names the brand/entity, so the passage cannot stand alone.")
    else:
        entity = 1.0 if re.search(r"\b[A-Z][a-zA-Z0-9]{2,}\b", text[len(first.split(" ")[0]):]) else 0.4
    specifics = 1.0 if _SPECIFIC.search(text) else 0.0
    if not specifics:
        issues.append("No concrete detail (figure, date, price).")
    head = 0.0
    if heading:
        hw = _words(heading)
        head = 1.0 if (_QUESTION_START.match(heading) or heading.endswith("?") or hw >= 2) else 0.5
    else:
        issues.append("No heading above this passage.")
    length = _length_fit(w)
    if w < IDEAL_WORDS[0]:
        issues.append(f"Short ({w} words); may lack context.")
    elif w > IDEAL_WORDS[1]:
        issues.append(f"Long ({w} words); split it or lead with a short answer.")
    parts = {"length": length, "opening": opening, "entity": entity, "specifics": specifics, "heading": head}
    score = 100.0 * sum(CHUNK_WEIGHTS[k] * v for k, v in parts.items())
    return Chunk(heading, level, text, w, round(score, 1), {k: round(v, 3) for k, v in parts.items()}, issues)


# ---------------------------------------------------------------------------------------------------- document
def _faq_pairs(blocks) -> int:
    n = 0
    for lvl, head, body in blocks:
        if head and (head.endswith("?") or _QUESTION_START.match(head)) and 0 < _words(body) <= ANSWER_MAX_WORDS:
            n += 1
    return n


def _structure(doc: _Doc, words: int, report: ExtractReport) -> float:
    pts, total = 0.0, 0.0
    h1 = sum(1 for lv, _ in doc.headings if lv == 1)
    total += 0.25
    if h1 == 1:
        pts += 0.25
    else:
        report.issues.append("Use exactly one H1 (found %d)." % h1)
    total += 0.25
    if sum(1 for lv, _ in doc.headings if lv == 2) >= 2:
        pts += 0.25
    else:
        report.issues.append("Add at least two H2 sections so passages are separable.")
    total += 0.2
    skipped = any(b[0] - a[0] > 1 for a, b in zip(doc.headings, doc.headings[1:]))
    if not skipped:
        pts += 0.2
    else:
        report.issues.append("Heading levels skip (e.g. H2 to H4).")
    total += 0.15
    if doc.headings and words / max(1, len(doc.headings)) <= 300:
        pts += 0.15
    else:
        report.issues.append("Long stretches without a heading (aim for one per ~300 words).")
    total += 0.15
    if doc.list_blocks:
        pts += 0.15
    else:
        report.suggestions.append("A list or table for comparable items is easier to extract than prose.")
    return pts / total


def _entity_presence(doc: _Doc, entities: Sequence[str], full_text: str, report: ExtractReport) -> Optional[float]:
    ents = [e for e in entities if e]
    if not ents:
        return None
    low_title = (doc.title or "").lower() + " " + " ".join(h.lower() for lv, h in doc.headings if lv == 1)
    first100 = " ".join(full_text.split()[:100]).lower()
    count = sum(full_text.lower().count(e.lower()) for e in ents)
    in_title = any(e.lower() in low_title for e in ents)
    in_intro = any(e.lower() in first100 for e in ents)
    if not in_title:
        report.issues.append("The brand is not in the title/H1.")
    if not in_intro:
        report.issues.append("The brand is not named in the first 100 words.")
    return (0.4 * in_title) + (0.4 * in_intro) + (0.2 * min(1.0, count / 3.0))


def _schema(doc: _Doc, report: ExtractReport, faq_pairs: int) -> Optional[float]:
    if doc.schema_types is None:
        return None
    report.schema_types = sorted(set(doc.schema_types))
    good = [t for t in doc.schema_types if t.lower() in _SCHEMA_GOOD]
    if not doc.schema_types:
        report.issues.append("No JSON-LD structured data found.")
        return 0.0
    s = 0.6 if good else 0.2
    if doc.has_faq_schema:
        s += 0.4
    elif faq_pairs >= 2:
        report.suggestions.append("The page has Q&A sections; mark them up with FAQPage JSON-LD (a ready block is under 'Suggested answer blocks').")
        s += 0.2
    else:
        s += 0.4 if good else 0.0
    return min(1.0, s)


def score_document(content: str, *, kind: str = "auto", entities: Sequence[str] = (), facts: Sequence[dict] = ()) -> ExtractReport:
    doc = parse_document(content, kind)
    rep = ExtractReport()
    chunks: list[Chunk] = []
    full = []
    for lvl, head, body in doc.blocks:
        if not body.strip():
            continue
        full.append(body)
        for part in _split_long(body):
            if _words(part) >= 3:
                chunks.append(score_chunk(head, lvl, part, entities))
    full_text = " ".join(full)
    rep.word_count = _words(full_text)
    rep.chunks = chunks
    if not chunks:
        rep.issues.append("No readable body text found.")
        return rep
    faq = _faq_pairs(doc.blocks)
    comp: dict[str, Optional[float]] = {
        "chunk_clarity": sum(c.score for c in chunks) / len(chunks) / 100.0,
        "structure": _structure(doc, rep.word_count, rep),
        "entity_presence": _entity_presence(doc, entities, full_text, rep),
        "schema": _schema(doc, rep, faq),
        "answer_blocks": min(1.0, faq / 3.0),
    }
    if faq < 3:
        rep.suggestions.append("Add question-style headings with a 1-3 sentence direct answer (aim for 3 or more).")
    used = [k for k, v in comp.items() if v is not None]
    wsum = sum(WEIGHTS[k] for k in used)
    rep.components = {k: (round(v, 4) if v is not None else None) for k, v in comp.items()}
    rep.components_used = used
    rep.score = round(100.0 * sum(WEIGHTS[k] * comp[k] for k in used) / wsum, 1)
    weak = [c for c in rep.weakest_chunks if c.score < 60]
    for c in weak[:3]:
        rep.suggestions.append(f"Rework \"{(c.heading or c.text)[:60]}\" (chunk score {c.score:.0f}): " + (c.issues[0] if c.issues else "tighten the opening."))
    rep.answer_blocks = suggest_answer_blocks(doc, entities=entities, facts=facts)
    return rep


# ---------------------------------------------------------------------------------------------------- suggestions
def _question_from_heading(head: str) -> str:
    h = head.strip().rstrip(":")
    if h.endswith("?") or _QUESTION_START.match(h):
        return h if h.endswith("?") else h + "?"
    return f"What should I know about {h}?"


def _trim_answer(body: str, entity: str, limit: int = 60) -> str:
    out, n = [], 0
    for s in _sentences(body):
        w = _words(s)
        if out and n + w > limit:
            break
        out.append(s)
        n += w
        if n >= 25:
            break
    ans = " ".join(out)
    if entity and entity.lower() not in ans.lower():
        ans = f"{entity}: {ans}"
    return ans


def suggest_answer_blocks(doc: _Doc, *, entities: Sequence[str] = (), facts: Sequence[dict] = (), limit: int = 8) -> list[AnswerBlock]:
    ent = next((e for e in entities if e), "")
    out: list[AnswerBlock] = []
    seen: set[str] = set()
    for lvl, head, body in doc.blocks:
        if lvl < 2 or not head or _words(body) < 15:
            continue
        q = _question_from_heading(head)
        if q.lower() in seen:
            continue
        seen.add(q.lower())
        out.append(AnswerBlock(q, _trim_answer(body, ent), "page"))
        if len(out) >= limit:
            break
    page_text = " ".join(b[2] for b in doc.blocks)
    for f in facts:
        if not f.get("active", True) or len(out) >= limit + 4:
            continue
        status, _, _ = check_fact_against_text(f, page_text)
        if status == STATUS_OK:
            continue
        q = _question_from_heading(f["key"].replace("_", " ").replace("-", " "))
        out.append(AnswerBlock(q, f["claim"].strip(), "fact", "From your ground-truth facts; the page does not state it clearly yet."))
    return out


def faq_jsonld(blocks: Iterable[AnswerBlock]) -> str:
    """FAQPage JSON-LD for the given blocks, safe to paste into a <script type="application/ld+json"> element."""
    data = {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": b.question, "acceptedAnswer": {"@type": "Answer", "text": b.answer}} for b in blocks]}
    return json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/")


# ---------------------------------------------------------------------------------------------------- pre-publish simulation
@dataclass
class PromptMatch:
    prompt: str
    best_heading: str
    best_excerpt: str
    overlap: float          # 0-1 share of the prompt's content words found in the best chunk
    verdict: str            # covered | partial | missing


@dataclass
class PrepublishReport:
    extract: ExtractReport
    matches: list[PromptMatch]
    fact_flags: list[dict]
    note: str = ("Retrieval proxy: shows which passage of the draft best matches each prompt by shared words. "
                 "It does not simulate any AI engine and cannot predict whether the draft will be cited.")


def simulate_prepublish(draft: str, prompts: Sequence[str], *, kind: str = "auto", entities: Sequence[str] = (),
                        facts: Sequence[dict] = ()) -> PrepublishReport:
    """Score a draft, check which tracked prompts it can answer, and flag stale/conflicting values against your facts."""
    rep = score_document(draft, kind=kind, entities=entities, facts=facts)
    matches: list[PromptMatch] = []
    for p in prompts:
        pt = _tokens(p) - {t.lower() for e in entities for t in re.findall(r"\w+", e)}
        best, best_ov = None, 0.0
        for c in rep.chunks:
            ct = _tokens(c.heading + " " + c.text)
            ov = len(pt & ct) / len(pt) if pt else 0.0
            if ov > best_ov:
                best, best_ov = c, ov
        verdict = "covered" if best_ov >= 0.6 else "partial" if best_ov >= 0.3 else "missing"
        matches.append(PromptMatch(p, best.heading if best else "", (best.text[:220] if best else ""), round(best_ov, 3), verdict))
    flags: list[dict] = []
    plain = " ".join(b[2] for b in parse_document(draft, kind).blocks)
    for f in facts:
        if not f.get("active", True):
            continue
        status, matched, sent = check_fact_against_text(f, plain)
        if status in (STATUS_STALE, STATUS_CONFLICT):
            flags.append({"fact": f["key"], "status": status, "matched": matched, "evidence": sent[:300]})
    return PrepublishReport(rep, matches, flags)
