"""Prompt discovery: deterministic templates turned into *unbranded* buyer-style questions from the user's own keywords.
No AI is needed; nothing here claims search volume or popularity (those numbers are unavailable without a paid data source)."""
from __future__ import annotations

from typing import Sequence

TEMPLATES = [
    "What are the best {kw} tools?",
    "Which {kw} would you recommend for a small business?",
    "How do I choose a {kw}?",
    "What are good alternatives in the {kw} space?",
    "Compare the top {kw} options.",
    "What is the best {kw} for a startup?",
    "Is there a free {kw} worth using?",
    "What should I look for when buying {kw}?",
    "Which {kw} is easiest to set up?",
    "Top {kw} platforms in {year}",
]


def generate_prompts(keywords: Sequence[str], *, year: int, per_keyword: int = 5, brand_terms: Sequence[str] = ()) -> list[str]:
    """Templated prompts per keyword (first ``per_keyword`` templates). Prompts containing any ``brand_terms`` are dropped so
    discovery prompts stay unbranded."""
    banned = [b.lower() for b in brand_terms if b]
    out: list[str] = []
    for kw in keywords:
        kw = kw.strip()
        if not kw:
            continue
        for t in TEMPLATES[:max(1, min(per_keyword, len(TEMPLATES)))]:
            p = t.format(kw=kw, year=year)
            if any(b in p.lower() for b in banned) or p in out:
                continue
            out.append(p)
    return out
