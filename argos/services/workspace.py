"""Workspace (project) management with strict input validation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from ..database.repository import DuplicateError, Repository
from ..engines.brand_detection import Entity, analyze_response
from ..security import clean_text, normalize_domain

MAX_COMPETITORS = 15
MAX_ALIASES = 10
MAX_KEYWORDS = 50
MAX_PROMPTS = 100
NAME_MAX, ALIAS_MAX, KEYWORD_MAX, PROMPT_MAX = 80, 60, 60, 500


class ValidationError(ValueError):
    """User-facing input error (message is safe to display)."""


def clean(value, **kw) -> str:
    """clean_text, but failures are ValidationError (message safe to show to the user)."""
    try:
        return clean_text(value, **kw)
    except ValueError as e:
        raise ValidationError(str(e)) from e


def _clean_aliases(name: str, aliases: Sequence[str]) -> list[str]:
    out: list[str] = []
    for a in aliases or []:
        a = clean(a, max_len=ALIAS_MAX, field="Alias", allow_empty=True)
        if len(a) < 2 or a.lower() == name.lower() or a.lower() in (x.lower() for x in out):
            continue
        out.append(a)
    if len(out) > MAX_ALIASES:
        raise ValidationError(f"At most {MAX_ALIASES} aliases per brand")
    return out


def _clean_domain(domain: str) -> str:
    if not (domain or "").strip():
        return ""
    try:
        return normalize_domain(domain)
    except ValueError as e:
        raise ValidationError(str(e)) from e


@dataclass
class EntitySet:
    entities: list[Entity]                  # target first, then competitors
    target: Optional[Entity]
    competitor_ids: list[int]
    domains: dict[int, str]
    names: dict[int, str]


class WorkspaceService:
    def __init__(self, repo: Repository):
        self.repo = repo

    # ------------------------------------------------------------------ workspaces
    def create_workspace(self, name: str) -> int:
        try:
            name = clean(name, max_len=NAME_MAX, field="Workspace name")
            return self.repo.create_project(name)
        except (ValueError, DuplicateError) as e:
            raise ValidationError(str(e)) from e

    # ------------------------------------------------------------------ brands
    def _check_name_free(self, pid: int, name: str, *, except_id: Optional[int] = None) -> None:
        for b in self.repo.list_brands(pid):
            if b["id"] != except_id and b["name"].lower() == name.lower():
                raise ValidationError(f"'{name}' is already tracked in this workspace")

    def set_target(self, pid: int, name: str, domain: str = "", aliases: Sequence[str] = (), case_sensitive: bool = False) -> int:
        name = clean(name, max_len=NAME_MAX, field="Brand name")
        dom, al = _clean_domain(domain), _clean_aliases(name, aliases)
        existing = next(iter(self.repo.list_brands(pid, role="target")), None)
        self._check_name_free(pid, name, except_id=existing["id"] if existing else None)
        if existing:
            self.repo.update_brand(existing["id"], name=name, domain=dom, aliases=al, case_sensitive=case_sensitive)
            return existing["id"]
        return self.repo.add_brand(pid, name, dom, al, "target", case_sensitive)

    def add_competitor(self, pid: int, name: str, domain: str = "", aliases: Sequence[str] = (), case_sensitive: bool = False) -> int:
        name = clean(name, max_len=NAME_MAX, field="Competitor name")
        if len(self.repo.list_brands(pid, role="competitor")) >= MAX_COMPETITORS:
            raise ValidationError(f"At most {MAX_COMPETITORS} competitors per workspace")
        self._check_name_free(pid, name)
        return self.repo.add_brand(pid, name, _clean_domain(domain), _clean_aliases(name, aliases), "competitor", case_sensitive)

    def update_competitor(self, pid: int, brand_id: int, name: str, domain: str = "", aliases: Sequence[str] = (), case_sensitive: bool = False) -> None:
        name = clean(name, max_len=NAME_MAX, field="Competitor name")
        self._check_name_free(pid, name, except_id=brand_id)
        self.repo.update_brand(brand_id, name=name, domain=_clean_domain(domain), aliases=_clean_aliases(name, aliases), case_sensitive=case_sensitive)

    def remove_brand(self, brand_id: int) -> None:
        self.repo.delete_brand(brand_id)

    # ------------------------------------------------------------------ keywords & prompts
    def set_keywords(self, pid: int, terms: Sequence[str]) -> list[str]:
        out: list[str] = []
        for t in terms:
            t = clean(t, max_len=KEYWORD_MAX, field="Keyword", allow_empty=True)
            if t and t.lower() not in (x.lower() for x in out):
                out.append(t)
        if len(out) > MAX_KEYWORDS:
            raise ValidationError(f"At most {MAX_KEYWORDS} keywords")
        self.repo.set_keywords(pid, out)
        return out

    def add_prompts(self, pid: int, texts: Sequence[str], category: str = "custom") -> tuple[int, int]:
        """Returns (added, skipped_duplicates). Prompts are stored exactly as the user wrote them."""
        existing = {p["text"].lower() for p in self.repo.list_prompts(pid)}
        added = skipped = 0
        for raw in texts:
            t = clean(raw, max_len=PROMPT_MAX, field="Prompt", allow_empty=True)
            if not t:
                continue
            if t.lower() in existing:
                skipped += 1
                continue
            if len(existing) >= MAX_PROMPTS:
                raise ValidationError(f"At most {MAX_PROMPTS} prompts per workspace")
            self.repo.add_prompt(pid, t, category)
            existing.add(t.lower())
            added += 1
        return added, skipped

    # ------------------------------------------------------------------ entity set for the engines
    def entity_set(self, pid: int) -> EntitySet:
        brands = self.repo.list_brands(pid)
        ents = [Entity(b["id"], b["name"], tuple(b["aliases"]), b["domain"], b["case_sensitive"], b["role"]) for b in brands]
        ents.sort(key=lambda e: (e.role != "target", e.name.lower()))
        target = next((e for e in ents if e.role == "target"), None)
        return EntitySet(ents, target, [e.id for e in ents if e.role == "competitor"], {e.id: e.domain for e in ents}, {e.id: e.name for e in ents})


def prompt_names_brand(prompt: str, target: Entity) -> bool:
    """True if the prompt itself contains the target brand (such prompts measure brand awareness, not discovery visibility)."""
    return analyze_response(prompt, [target])[0].mentioned
