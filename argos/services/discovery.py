"""Prompt discovery: deterministic templates turned into *unbranded* buyer-style questions from the user's own keywords.
No AI is needed; nothing here claims search volume or popularity (those numbers are unavailable without a paid data source)."""
from __future__ import annotations

import re
from typing import Optional, Sequence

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


# ------------------------------------------------------------------------------------------ starter prompts
STARTER_CATEGORY = "starter"
STARTER_COUNT = 5

# Five buyer-intent shapes, deterministic and brand-free: category question, "best for", "vs", comparison, how-to-choose.
_STARTER_SHAPES = [
    "What are the best {kw} options{where}?",
    "What {kw} should I buy if I'm on a tight budget{where}?",
    "Premium vs budget {kw}: which is worth it{where}?",
    "Compare the top {kw} options on price, quality and reliability{where}.",
    "How do I choose between different {kw} options{where}?",
]
# A country-code domain is a (weak, transparent) hint about the market the user sells in. Generic TLDs add nothing.
_CCTLD_PLACE = {"in": "India", "uk": "the UK", "au": "Australia", "ca": "Canada", "de": "Germany", "fr": "France", "sg": "Singapore",
                "nz": "New Zealand", "ae": "the UAE", "za": "South Africa", "ie": "Ireland", "es": "Spain", "it": "Italy", "br": "Brazil",
                "jp": "Japan", "mx": "Mexico", "nl": "the Netherlands", "se": "Sweden"}


def _place_from_domain(domain: str) -> str:
    parts = (domain or "").lower().strip().split(".")
    return _CCTLD_PLACE.get(parts[-1], "") if len(parts) >= 2 else ""


def _terms_for_filter(brand: str, aliases: Sequence[str], domain: str) -> list[str]:
    from ..engines.brand_detection import MIN_DOMAIN_LABEL, domain_label       # local: keeps this module import-light
    terms = [brand, *aliases]
    try:
        lab = domain_label(domain) if domain else ""
    except ValueError:
        lab = ""
    if lab and (len(lab) >= MIN_DOMAIN_LABEL or "-" in lab or len(lab) >= 4):
        terms.append(lab)
    return [t.strip().lower() for t in terms if t and len(t.strip()) >= 2]


def _squash(text: str) -> str:
    return re.sub(r"[\s\-_.]+", "", text.lower())


def starter_prompts(brand: str, domain: str = "", topics: Sequence[str] = (), *, aliases: Sequence[str] = (), n: int = STARTER_COUNT) -> list[str]:
    """``n`` realistic *unbranded* buyer-intent prompts for a new workspace.

    * Tailored to the user's topics (the category words); topics that contain the brand's own name, alias or domain label
      are skipped so the prompts never name the brand (branded prompts are excluded from headline metrics).
    * A country-code domain (e.g. .in) adds the market to the wording; nothing else is inferred from the domain.
    * Fully deterministic: same inputs, same output. No AI call, and no claim about search volume.
    * With no usable topic the category is unknown, so an empty list is returned rather than inventing one.
    """
    banned = _terms_for_filter(brand, aliases, domain)
    banned_sq = [_squash(b) for b in banned]
    kws: list[str] = []
    for t in topics:
        t = re.sub(r"\s+", " ", (t or "").strip())
        if not t or t.lower() in (k.lower() for k in kws):
            continue
        sq = _squash(t)
        if any(b and b in sq for b in banned_sq):
            continue
        kws.append(t)
    if not kws or n <= 0:
        return []
    place = _place_from_domain(domain)
    where = f" in {place}" if place else ""
    out: list[str] = []
    i = 0
    while len(out) < n and i < n * len(_STARTER_SHAPES):
        kw = kws[i % len(kws)]
        shape = _STARTER_SHAPES[i % len(_STARTER_SHAPES)]
        p = shape.format(kw=kw, where=where)
        if p not in out and not any(b and b in _squash(p) for b in banned_sq):
            out.append(p)
        i += 1
    return out[:n]
