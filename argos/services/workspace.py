"""Workspace (project) management with strict input validation."""
from __future__ import annotations

import re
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


# Plain category words that are not brand names. Used only to WARN; nothing is removed automatically.
GENERIC_ALIAS_WORDS = frozenset("""app apps audio best brand brands buy cheap computer computers crm device devices earbuds earphones electronics fashion
food gadget gadgets headphones health home life lifestyle mobile music online phone phones platform platforms product products
shoes shop shopping smart software speaker speakers store stores tech technology tool tools watch watches wear wearable wearables
wireless service services solution solutions system systems""".split())


def alias_warnings(aliases: Sequence[str], topics: Sequence[str] = ()) -> list[str]:
    """Human-readable warnings for aliases likely to cause noisy matches (generic category words, topic words, very short).

    Deterministic and advisory: the alias is still saved. An alias that is also one of your topics is the clearest mistake:
    topics describe the *category*, aliases must identify the *brand*.
    """
    topic_words = {w for t in topics for w in re.split(r"[\s\-_/]+", (t or "").lower()) if len(w) >= 3}
    topic_phrases = {(t or "").strip().lower() for t in topics}
    out: list[str] = []
    for a in aliases:
        al = (a or "").strip()
        low = al.lower()
        words = [w for w in re.split(r"[\s\-_]+", low) if w]
        if not al:
            continue
        if low in topic_phrases:
            out.append(f"'{al}' is also one of your topics. Topics describe the category; keep brand names only in aliases.")
        elif len(words) == 1 and (low in GENERIC_ALIAS_WORDS or low in topic_words):
            out.append(f"'{al}' is a generic word and will match many answers that are not about your brand.")
        elif len(al) <= 3:
            out.append(f"'{al}' is very short and may match unrelated text.")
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


class LimitReached(ValidationError):
    """A plan limit was hit. The message is friendly and safe to show; callers that catch ``ValidationError`` need no change."""

    def __init__(self, what: str, limit: int, plan_title: str):
        self.what, self.limit, self.plan_title = what, limit, plan_title
        super().__init__(f"{plan_title} includes up to {limit} {what}. Switch plan in Settings → Plan to add more. Nothing was lost.")


class WorkspaceService:
    """``plan`` is optional: without it only the hard maximums apply (tests, scripts). With it, plan limits are enforced on
    additions only; existing data is never removed because a plan is lowered."""

    def __init__(self, repo: Repository, plan=None):
        self.repo = repo
        self.plan = plan

    def _cap(self, hard: int, attr: str) -> tuple[int, bool]:
        """(effective cap, True if the plan - not the hard maximum - is what limits it)."""
        if self.plan is None:
            return hard, False
        lim = int(getattr(self.plan, attr))
        return (lim, True) if lim < hard else (hard, False)

    # ------------------------------------------------------------------ workspaces
    def create_workspace(self, name: str) -> int:
        cap, by_plan = self._cap(10_000, "max_workspaces")
        if by_plan and len(self.repo.list_projects()) >= cap:
            raise LimitReached("workspace" + ("" if cap == 1 else "s"), cap, self.plan.title)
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
        cap, by_plan = self._cap(MAX_COMPETITORS, "max_competitors")
        if len(self.repo.list_brands(pid, role="competitor")) >= cap:
            if by_plan:
                raise LimitReached("competitors", cap, self.plan.title)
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
            cap, by_plan = self._cap(MAX_PROMPTS, "max_prompts")
            if len(existing) >= cap:
                if by_plan:
                    raise LimitReached("prompts", cap, self.plan.title)
                raise ValidationError(f"At most {MAX_PROMPTS} prompts per workspace")
            self.repo.add_prompt(pid, t, category)
            existing.add(t.lower())
            added += 1
        return added, skipped

    def seed_starter_prompts(self, pid: int, n: int = 5, *, force: bool = False) -> int:
        """Add up to ``n`` unbranded buyer-intent starter prompts (category 'starter') from the brand, domain and topics.

        Does nothing (returns 0) when the workspace already has active prompts, unless ``force``. Starter prompts are
        ordinary prompts: they can be edited, deactivated or deleted. Returns the number added.
        """
        from .discovery import STARTER_CATEGORY, starter_prompts
        if not force and self.repo.list_prompts(pid, active_only=True):
            return 0
        target = next(iter(self.repo.list_brands(pid, role="target")), None)
        if target is None:
            return 0
        texts = starter_prompts(target["name"], target["domain"], self.repo.list_keywords(pid), aliases=target["aliases"], n=n)
        before = len(self.repo.list_prompts(pid))
        try:
            if texts:
                self.add_prompts(pid, texts, STARTER_CATEGORY)
        except LimitReached:
            pass                           # starter prompts are a convenience: never fail workspace setup because of a plan limit
        added = len(self.repo.list_prompts(pid)) - before
        self.repo.set_setting(f"starter_seeded_{pid}", "1")
        return added

    def starter_already_offered(self, pid: int) -> bool:
        return self.repo.get_setting(f"starter_seeded_{pid}") == "1"

    def setup_workspace(self, name: str, brand: str = "", domain: str = "", topics: Sequence[str] = ()) -> tuple[int, int]:
        """Create a workspace, set the target brand and topics, seed starter prompts. Returns (workspace id, starter prompts added)."""
        pid = self.create_workspace(name)
        seeded = 0
        try:
            if (brand or "").strip():
                self.set_target(pid, brand, domain)
                if any((t or "").strip() for t in topics):
                    self.set_keywords(pid, list(topics))
                    seeded = self.seed_starter_prompts(pid)
        except ValidationError:
            self.repo.delete_project(pid)          # no half-created workspace when the brand/domain is invalid
            raise
        return pid, seeded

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
