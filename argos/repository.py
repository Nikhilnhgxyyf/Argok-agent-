"""Data access layer. All writes happen inside a transaction (``engine.begin()``): either every
row of an operation is stored or none is. SQL is built with SQLAlchemy Core, so every value is
a bound parameter (no string-built SQL anywhere).
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional, Sequence

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from . import schema as S


class DuplicateError(ValueError):
    """Raised when a uniqueness constraint is violated (e.g. project name already exists)."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: Optional[datetime] = None) -> str:
    return (dt or utcnow()).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _j(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _uj(text: Optional[str], default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _is_unique_violation(e: IntegrityError) -> bool:
    """True only for UNIQUE/primary-key violations (SQLite message, PostgreSQL SQLSTATE 23505).
    CHECK / NOT NULL / FOREIGN KEY failures are real errors and must not be reported as duplicates."""
    orig = getattr(e, "orig", None)
    if getattr(orig, "pgcode", None) == "23505" or getattr(orig, "sqlstate", None) == "23505":
        return True
    return "unique constraint failed" in str(orig).lower()


def _row(r: Any) -> dict[str, Any]:
    return dict(r._mapping)


class Repository:
    SCORE_CACHE_TTL = 8.0          # seconds; reruns within this window reuse score reads (each rerun re-queries many times)

    def __init__(self, engine: Engine):
        self.engine = engine
        self._score_cache: dict[tuple, tuple[float, list[dict]]] = {}

    def invalidate_cache(self) -> None:
        """Forget cached score reads. Called on every write that can change them (and after a backup restore)."""
        self._score_cache.clear()

    # ------------------------------------------------------------------ settings
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.settings.c.value).where(S.settings.c.key == key)).first()
        return r[0] if r else default

    def set_setting(self, key: str, value: str) -> None:
        try:
            self._write_setting(key, value)
        except IntegrityError as e:
            if not _is_unique_violation(e):
                raise
            self._write_setting(key, value)      # another session inserted it first: now it exists, so this is an update

    def _write_setting(self, key: str, value: str) -> None:
        with self.engine.begin() as c:
            exists = c.execute(sa.select(S.settings.c.key).where(S.settings.c.key == key)).first()
            if exists:
                c.execute(sa.update(S.settings).where(S.settings.c.key == key).values(value=value, updated_at=iso()))
            else:
                c.execute(sa.insert(S.settings).values(key=key, value=value, updated_at=iso()))

    def get_json_setting(self, key: str, default: Any = None) -> Any:
        return _uj(self.get_setting(key), default)

    def set_json_setting(self, key: str, value: Any) -> None:
        self.set_setting(key, _j(value))

    # ------------------------------------------------------------------ projects
    def create_project(self, name: str) -> int:
        try:
            with self.engine.begin() as c:
                return int(c.execute(sa.insert(S.projects).values(name=name, created_at=iso())).inserted_primary_key[0])
        except IntegrityError as e:
            if not _is_unique_violation(e):
                raise
            raise DuplicateError(f"A workspace named '{name}' already exists") from e

    def list_projects(self) -> list[dict]:
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(sa.select(S.projects).order_by(S.projects.c.name))]

    def get_project(self, project_id: int) -> Optional[dict]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.projects).where(S.projects.c.id == project_id)).first()
        return _row(r) if r else None

    def delete_project(self, project_id: int) -> None:
        self.invalidate_cache()
        with self.engine.begin() as c:
            c.execute(sa.delete(S.projects).where(S.projects.c.id == project_id))

    # ------------------------------------------------------------------ brands
    def add_brand(self, project_id: int, name: str, domain: str, aliases: Sequence[str], role: str,
                  case_sensitive: bool = False) -> int:
        try:
            with self.engine.begin() as c:
                return int(c.execute(sa.insert(S.brands).values(
                    project_id=project_id, name=name, domain=domain, aliases=_j(list(aliases)), role=role,
                    case_sensitive=int(case_sensitive), created_at=iso())).inserted_primary_key[0])
        except IntegrityError as e:
            if not _is_unique_violation(e):
                raise
            raise DuplicateError(f"'{name}' already exists in this workspace") from e

    def update_brand(self, brand_id: int, *, name: str, domain: str, aliases: Sequence[str], case_sensitive: bool) -> None:
        try:
            with self.engine.begin() as c:
                c.execute(sa.update(S.brands).where(S.brands.c.id == brand_id).values(
                    name=name, domain=domain, aliases=_j(list(aliases)), case_sensitive=int(case_sensitive)))
        except IntegrityError as e:
            if not _is_unique_violation(e):
                raise
            raise DuplicateError(f"'{name}' already exists in this workspace") from e

    def delete_brand(self, brand_id: int) -> None:
        self.invalidate_cache()
        with self.engine.begin() as c:
            c.execute(sa.delete(S.brands).where(S.brands.c.id == brand_id))

    def list_brands(self, project_id: int, role: Optional[str] = None) -> list[dict]:
        q = sa.select(S.brands).where(S.brands.c.project_id == project_id).order_by(S.brands.c.role.desc(), S.brands.c.name)
        if role:
            q = q.where(S.brands.c.role == role)
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for r in rows:
            r["aliases"] = _uj(r["aliases"], [])
            r["case_sensitive"] = bool(r["case_sensitive"])
        return rows

    # ------------------------------------------------------------------ keywords
    def set_keywords(self, project_id: int, terms: Iterable[str]) -> None:
        terms = list(dict.fromkeys(terms))
        with self.engine.begin() as c:
            c.execute(sa.delete(S.keywords).where(S.keywords.c.project_id == project_id))
            for t in terms:
                c.execute(sa.insert(S.keywords).values(project_id=project_id, term=t, created_at=iso()))

    def list_keywords(self, project_id: int) -> list[str]:
        with self.engine.connect() as c:
            return [r[0] for r in c.execute(
                sa.select(S.keywords.c.term).where(S.keywords.c.project_id == project_id).order_by(S.keywords.c.id))]

    # ------------------------------------------------------------------ prompts
    def add_prompt(self, project_id: int, text: str, category: str = "custom") -> int:
        try:
            with self.engine.begin() as c:
                return int(c.execute(sa.insert(S.prompts).values(
                    project_id=project_id, text=text, category=category, active=1, created_at=iso())).inserted_primary_key[0])
        except IntegrityError as e:
            if not _is_unique_violation(e):
                raise
            raise DuplicateError("That prompt already exists in this workspace") from e

    def list_prompts(self, project_id: int, active_only: bool = False) -> list[dict]:
        q = sa.select(S.prompts).where(S.prompts.c.project_id == project_id).order_by(S.prompts.c.id)
        if active_only:
            q = q.where(S.prompts.c.active == 1)
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def set_prompt_active(self, prompt_id: int, active: bool) -> None:
        with self.engine.begin() as c:
            c.execute(sa.update(S.prompts).where(S.prompts.c.id == prompt_id).values(active=int(active)))

    def update_prompt(self, prompt_id: int, text: str, category: str = "custom") -> None:
        """Edit a prompt's text (stored responses keep the prompt text they were actually asked)."""
        try:
            with self.engine.begin() as c:
                c.execute(sa.update(S.prompts).where(S.prompts.c.id == prompt_id).values(text=text, category=category))
        except IntegrityError as e:
            if not _is_unique_violation(e):
                raise
            raise DuplicateError("That prompt already exists in this workspace") from e

    def delete_prompt(self, prompt_id: int) -> None:
        with self.engine.begin() as c:
            c.execute(sa.delete(S.prompts).where(S.prompts.c.id == prompt_id))

    # ------------------------------------------------------------------ runs
    def start_run(self, project_id: int, kind: str, *, provider: Optional[str] = None, model: Optional[str] = None,
                  params: Optional[dict] = None, methodology_version: Optional[str] = None, note: str = "") -> int:
        with self.engine.begin() as c:
            return int(c.execute(sa.insert(S.runs).values(
                project_id=project_id, kind=kind, status="running", started_at=iso(), provider=provider, model=model,
                params_json=_j(params or {}), methodology_version=methodology_version, note=note)).inserted_primary_key[0])

    def finish_run(self, run_id: int, status: str, note: str = "") -> None:
        with self.engine.begin() as c:
            c.execute(sa.update(S.runs).where(S.runs.c.id == run_id).values(status=status, finished_at=iso(), note=note))

    def get_run(self, run_id: int) -> Optional[dict]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.runs).where(S.runs.c.id == run_id)).first()
        if not r:
            return None
        d = _row(r)
        d["params"] = _uj(d.pop("params_json"), {})
        return d

    def list_runs(self, project_id: int, kind: Optional[str] = None, limit: int = 50) -> list[dict]:
        q = sa.select(S.runs).where(S.runs.c.project_id == project_id).order_by(S.runs.c.started_at.desc(), S.runs.c.id.desc()).limit(limit)
        if kind:
            q = q.where(S.runs.c.kind == kind)
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for d in rows:
            d["params"] = _uj(d.pop("params_json"), {})
        return rows

    # ------------------------------------------------------------------ responses & mentions
    def save_response(self, run_id: int, resp: dict, mentions: Sequence[dict] = ()) -> int:
        """Insert one response and its per-entity mention rows atomically."""
        with self.engine.begin() as c:
            values = dict(resp)
            values["run_id"] = run_id
            values.setdefault("created_at", iso())
            values["sources_json"] = _j(values.pop("sources", values.get("sources_json", [])))
            values["citation_capable"] = int(bool(values.get("citation_capable", 0)))
            rid = int(c.execute(sa.insert(S.responses).values(**values)).inserted_primary_key[0])
            for m in mentions:
                mv = dict(m)
                mv["response_id"] = rid
                c.execute(sa.insert(S.mentions).values(**mv))
            return rid

    def replace_mentions(self, response_id: int, mentions: Sequence[dict]) -> None:
        """Re-run of deterministic analysis on stored text (detectors are versioned)."""
        with self.engine.begin() as c:
            c.execute(sa.delete(S.mentions).where(S.mentions.c.response_id == response_id))
            for m in mentions:
                mv = dict(m)
                mv["response_id"] = response_id
                c.execute(sa.insert(S.mentions).values(**mv))

    def list_responses(self, run_id: int, *, only_ok: bool = False) -> list[dict]:
        q = sa.select(S.responses).where(S.responses.c.run_id == run_id).order_by(S.responses.c.id)
        if only_ok:
            q = q.where(S.responses.c.status == "ok")
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for r in rows:
            r["sources"] = _uj(r.pop("sources_json"), [])
            r["citation_capable"] = bool(r["citation_capable"])
        return rows

    def list_mentions(self, response_ids: Sequence[int]) -> list[dict]:
        if not response_ids:
            return []
        out: list[dict] = []
        ids = list(response_ids)
        with self.engine.connect() as c:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                out.extend(_row(r) for r in c.execute(sa.select(S.mentions).where(S.mentions.c.response_id.in_(chunk))))
        return out

    def count_live_requests_since(self, since: datetime) -> int:
        with self.engine.connect() as c:
            return int(c.execute(sa.select(sa.func.count()).select_from(S.responses).where(
                S.responses.c.source == "live", S.responses.c.created_at >= iso(since))).scalar() or 0)

    def usage_summary(self, since: Optional[datetime] = None) -> list[dict]:
        q = sa.select(
            S.responses.c.provider, S.responses.c.model,
            sa.func.count().label("requests"),
            sa.func.sum(sa.case((S.responses.c.status == "error", 1), else_=0)).label("errors"),
            sa.func.sum(S.responses.c.tokens_in).label("tokens_in"),
            sa.func.sum(S.responses.c.tokens_out).label("tokens_out"),
            sa.func.sum(S.responses.c.cost_usd).label("cost_usd"),
        ).where(S.responses.c.source == "live").group_by(S.responses.c.provider, S.responses.c.model)
        if since:
            q = q.where(S.responses.c.created_at >= iso(since))
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    # ------------------------------------------------------------------ human labels
    def save_label(self, response_id: int, brand_id: int, mentioned: bool, recommended: bool, reviewer: str = "") -> None:
        with self.engine.begin() as c:
            c.execute(sa.delete(S.response_labels).where(
                S.response_labels.c.response_id == response_id, S.response_labels.c.brand_id == brand_id))
            c.execute(sa.insert(S.response_labels).values(
                response_id=response_id, brand_id=brand_id, human_mentioned=int(mentioned),
                human_recommended=int(recommended), reviewer=reviewer, reviewed_at=iso()))

    def labelled_pairs(self, project_id: int) -> list[dict]:
        """Human labels joined to the detector's output, for validation metrics."""
        q = (sa.select(
            S.response_labels.c.response_id, S.response_labels.c.brand_id,
            S.response_labels.c.human_mentioned, S.response_labels.c.human_recommended,
            S.mentions.c.mentioned.label("auto_mentioned"), S.mentions.c.recommended.label("auto_recommended"),
            S.mentions.c.detector_version)
             .select_from(S.response_labels
                          .join(S.mentions, sa.and_(S.mentions.c.response_id == S.response_labels.c.response_id,
                                                    S.mentions.c.brand_id == S.response_labels.c.brand_id))
                          .join(S.brands, S.brands.c.id == S.response_labels.c.brand_id))
             .where(S.brands.c.project_id == project_id))
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    # ------------------------------------------------------------------ site audits
    def save_site_audit(self, run_id: int, project_id: int, audit: dict, pages: Sequence[dict]) -> None:
        with self.engine.begin() as c:
            c.execute(sa.insert(S.site_audits).values(
                run_id=run_id, project_id=project_id, domain=audit["domain"], start_url=audit["start_url"],
                robots_json=_j(audit.get("robots", {})), sitemap_json=_j(audit.get("sitemap", {})),
                ai_access_json=_j(audit.get("ai_access", [])), health_json=_j(audit.get("health", {})),
                stats_json=_j(audit.get("stats", {})), site_issues_json=_j(audit.get("site_issues", [])),
                pages_crawled=int(audit.get("pages_crawled", len(pages))), truncated=int(bool(audit.get("truncated")))))
            for p in pages:
                c.execute(sa.insert(S.crawl_pages).values(
                    run_id=run_id, url=p["url"], status_code=p.get("status_code"), depth=p.get("depth"),
                    title=p.get("title", ""), meta_description=p.get("meta_description", ""), h1=p.get("h1", ""),
                    word_count=int(p.get("word_count") or 0), content_hash=p.get("body_hash", ""),
                    indexable=int(bool(p.get("indexable", True))), canonical=p.get("canonical", ""),
                    schema_types=_j(p.get("schema_types", [])), internal_links=int(p.get("internal_links") or 0),
                    external_links=int(p.get("external_links") or 0), response_ms=p.get("response_ms"),
                    issues_json=_j(p.get("issues_struct", [])), data_json=_j(p.get("extra", {})), fetched_at=p.get("fetched_at", iso())))

    def get_site_audit(self, run_id: int) -> Optional[dict]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.site_audits).where(S.site_audits.c.run_id == run_id)).first()
        if not r:
            return None
        d = _row(r)
        for k in ("robots", "sitemap", "ai_access", "health", "stats", "site_issues"):
            d[k] = _uj(d.pop(f"{k}_json"), [] if k in ("ai_access", "site_issues") else {})
        d["truncated"] = bool(d["truncated"])
        return d

    def list_pages(self, run_id: int) -> list[dict]:
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(sa.select(S.crawl_pages).where(S.crawl_pages.c.run_id == run_id).order_by(S.crawl_pages.c.id))]
        for r in rows:
            r["schema_types"] = _uj(r["schema_types"], [])
            r["issues"] = _uj(r.pop("issues_json"), [])
            r["extra"] = _uj(r.pop("data_json"), {})
            r["indexable"] = bool(r["indexable"])
        return rows

    def latest_run(self, project_id: int, kind: str, *, status: Sequence[str] = ("completed", "partial")) -> Optional[dict]:
        q = (sa.select(S.runs).where(S.runs.c.project_id == project_id, S.runs.c.kind == kind, S.runs.c.status.in_(list(status)))
             .order_by(S.runs.c.started_at.desc(), S.runs.c.id.desc()).limit(1))
        with self.engine.connect() as c:
            r = c.execute(q).first()
        if not r:
            return None
        d = _row(r)
        d["params"] = _uj(d.pop("params_json"), {})
        return d

    # ------------------------------------------------------------------ scores
    def save_scores(self, project_id: int, run_id: int, rows: Sequence[dict]) -> None:
        self.invalidate_cache()
        with self.engine.begin() as c:
            for r in rows:
                v = dict(r)
                v["project_id"] = project_id
                v["run_id"] = run_id
                v["components_json"] = _j(v.pop("components", v.get("components_json", {})))
                c.execute(sa.insert(S.scores).values(**v))

    def replace_scores(self, project_id: int, run_id: int, rows: Sequence[dict]) -> None:
        """Atomically replace all score rows of a run (used when a run is re-analysed). Other runs are untouched."""
        self.invalidate_cache()
        with self.engine.begin() as c:
            c.execute(sa.delete(S.scores).where(S.scores.c.project_id == project_id, S.scores.c.run_id == run_id))
            for r in rows:
                v = dict(r)
                v["project_id"] = project_id
                v["run_id"] = run_id
                v["components_json"] = _j(v.pop("components", v.get("components_json", {})))
                c.execute(sa.insert(S.scores).values(**v))

    def list_scores(self, project_id: int, *, metric_key: Optional[str] = None, scope: Optional[str] = None,
                    run_id: Optional[int] = None, provider: Optional[str] = None, model: Optional[str] = None,
                    limit: int = 500) -> list[dict]:
        q = sa.select(S.scores).where(S.scores.c.project_id == project_id).order_by(S.scores.c.measured_at, S.scores.c.id).limit(limit)
        if metric_key:
            q = q.where(S.scores.c.metric_key == metric_key)
        if scope:
            q = q.where(S.scores.c.scope == scope)
        if run_id is not None:
            q = q.where(S.scores.c.run_id == run_id)
        if provider is not None:
            q = q.where(S.scores.c.provider == provider)
        if model is not None:
            q = q.where(S.scores.c.model == model)
        key = (project_id, metric_key, scope, run_id, provider, model, limit)
        hit = self._score_cache.get(key)
        if hit and time.monotonic() - hit[0] < self.SCORE_CACHE_TTL:
            return [dict(r) for r in hit[1]]
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for r in rows:
            r["components"] = _uj(r.pop("components_json"), {})
        self._score_cache[key] = (time.monotonic(), [dict(r) for r in rows])
        return rows

    # ------------------------------------------------------------------ recommendations
    def replace_recommendations(self, project_id: int, run_id: Optional[int], area: str, rows: Sequence[dict]) -> None:
        """Upsert the current set for an area; open items no longer produced become 'stale'.
        Items the user marked done/dismissed keep that status."""
        with self.engine.begin() as c:
            existing = {(r.rule_id, r.dedupe_key): r for r in c.execute(
                sa.select(S.recommendations).where(S.recommendations.c.project_id == project_id, S.recommendations.c.area == area))}
            seen = set()
            for r in rows:
                key = (r["rule_id"], r.get("dedupe_key", ""))
                seen.add(key)
                vals = dict(project_id=project_id, run_id=run_id, area=area, rule_id=r["rule_id"], dedupe_key=r.get("dedupe_key", ""),
                            severity=r["severity"], title=r["title"], detail=r["detail"], evidence_json=_j(r.get("evidence", {})))
                if key in existing:
                    old = existing[key]
                    status = old.status if old.status in ("done", "dismissed") else "open"
                    c.execute(sa.update(S.recommendations).where(S.recommendations.c.id == old.id).values(**vals, status=status))
                else:
                    c.execute(sa.insert(S.recommendations).values(**vals, status="open", created_at=iso()))
            for key, old in existing.items():
                if key not in seen and old.status == "open":
                    c.execute(sa.update(S.recommendations).where(S.recommendations.c.id == old.id).values(status="stale"))

    def list_recommendations(self, project_id: int, *, statuses: Sequence[str] = ("open",), area: Optional[str] = None) -> list[dict]:
        q = sa.select(S.recommendations).where(S.recommendations.c.project_id == project_id,
                                               S.recommendations.c.status.in_(list(statuses)))
        if area:
            q = q.where(S.recommendations.c.area == area)
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for r in rows:
            r["evidence"] = _uj(r.pop("evidence_json"), {})
        order = {"error": 0, "warning": 1, "info": 2}
        rows.sort(key=lambda r: (order.get(r["severity"], 3), r["id"]))
        return rows

    def set_recommendation_status(self, rec_id: int, status: str) -> None:
        with self.engine.begin() as c:
            c.execute(sa.update(S.recommendations).where(S.recommendations.c.id == rec_id).values(status=status))

    # ------------------------------------------------------------------ AI cache
    def cache_get(self, key: str) -> Optional[dict]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.ai_cache).where(S.ai_cache.c.key == key, S.ai_cache.c.expires_at > iso())).first()
        if not r:
            return None
        d = _row(r)
        d["sources"] = _uj(d.pop("sources_json"), [])
        return d

    def cache_put(self, key: str, provider: str, model: str, text: str, sources: Sequence[dict],
                  tokens_in: Optional[int], tokens_out: Optional[int], ttl_hours: int) -> None:
        now = utcnow()
        with self.engine.begin() as c:
            c.execute(sa.delete(S.ai_cache).where(S.ai_cache.c.key == key))
            c.execute(sa.insert(S.ai_cache).values(
                key=key, provider=provider, model=model, text=text, sources_json=_j(list(sources)),
                tokens_in=tokens_in, tokens_out=tokens_out, created_at=iso(now), expires_at=iso(now + timedelta(hours=ttl_hours))))

    def cache_purge(self, *, expired_only: bool = True) -> int:
        with self.engine.begin() as c:
            q = sa.delete(S.ai_cache)
            if expired_only:
                q = q.where(S.ai_cache.c.expires_at <= iso())
            return int(c.execute(q).rowcount or 0)

    def cache_size(self) -> int:
        with self.engine.connect() as c:
            return int(c.execute(sa.select(sa.func.count()).select_from(S.ai_cache)).scalar() or 0)

    # ================================================================== v2: Tier 1-3 tables
    # ------------------------------------------------------------------ ground-truth facts
    def upsert_fact(self, project_id: int, key: str, claim: str, *, category: str = "general",
                    expected: Sequence[str] = (), outdated: Sequence[str] = (), source_url: str = "",
                    region: str = "", language: str = "", active: bool = True) -> int:
        """Create or update one fact (unique per workspace+key). Facts are user-provided, never measured."""
        key = key.strip().lower()
        if not key or not claim.strip():
            raise ValueError("A fact needs a key and a claim")
        now = iso()
        vals = dict(claim=claim.strip(), category=category, expected_json=_j([x for x in expected if str(x).strip()]),
                    outdated_json=_j([x for x in outdated if str(x).strip()]), source_url=source_url.strip(),
                    region=region.strip(), language=language.strip().lower(), active=1 if active else 0, updated_at=now)
        with self.engine.begin() as c:
            r = c.execute(sa.select(S.ground_truth_facts.c.id).where(
                S.ground_truth_facts.c.project_id == project_id, S.ground_truth_facts.c.key == key)).first()
            if r:
                c.execute(sa.update(S.ground_truth_facts).where(S.ground_truth_facts.c.id == r[0]).values(**vals))
                return int(r[0])
            return int(c.execute(sa.insert(S.ground_truth_facts).values(
                project_id=project_id, key=key, quality="user_provided", created_at=now, **vals)).inserted_primary_key[0])

    def list_facts(self, project_id: int, *, active_only: bool = False) -> list[dict]:
        q = sa.select(S.ground_truth_facts).where(S.ground_truth_facts.c.project_id == project_id).order_by(S.ground_truth_facts.c.key)
        if active_only:
            q = q.where(S.ground_truth_facts.c.active == 1)
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for d in rows:
            d["expected"] = _uj(d.pop("expected_json"), [])
            d["outdated"] = _uj(d.pop("outdated_json"), [])
            d["active"] = bool(d["active"])
        return rows

    def delete_fact(self, fact_id: int) -> None:
        with self.engine.begin() as c:
            c.execute(sa.delete(S.ground_truth_facts).where(S.ground_truth_facts.c.id == fact_id))

    # ------------------------------------------------------------------ citation events
    def add_citation_event(self, project_id: int, event_type: str, *, actor: str = "", url: str = "", status: str = "",
                           quality: str = "measured", region: str = "", language: str = "",
                           occurred_at: Optional[str] = None, data: Optional[dict] = None) -> int:
        if event_type not in {"bot_access", "crawl", "citation", "referral"}:
            raise ValueError(f"Unknown event type: {event_type}")
        now = iso()
        with self.engine.begin() as c:
            return int(c.execute(sa.insert(S.citation_events).values(
                project_id=project_id, event_type=event_type, actor=actor, url=url, status=status, quality=quality,
                region=region, language=language.lower(), occurred_at=occurred_at or now, data_json=_j(data or {}),
                created_at=now)).inserted_primary_key[0])

    def list_citation_events(self, project_id: int, *, event_type: Optional[str] = None, since: Optional[str] = None,
                             limit: int = 1000) -> list[dict]:
        t = S.citation_events
        q = sa.select(t).where(t.c.project_id == project_id).order_by(t.c.occurred_at.desc(), t.c.id.desc()).limit(limit)
        if event_type:
            q = q.where(t.c.event_type == event_type)
        if since:
            q = q.where(t.c.occurred_at >= since)
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for d in rows:
            d["data"] = _uj(d.pop("data_json"), {})
        return rows

    # ------------------------------------------------------------------ agent schedules
    def upsert_agent(self, project_id: int, name: str, role: str, *, interval_hours: int = 24, enabled: bool = False,
                     approval_required: bool = True, max_requests_per_run: int = 20, params: Optional[dict] = None) -> int:
        name = name.strip()
        if not name:
            raise ValueError("An agent needs a name")
        vals = dict(role=role, interval_hours=max(1, int(interval_hours)), enabled=1 if enabled else 0,
                    approval_required=1 if approval_required else 0, max_requests_per_run=max(0, int(max_requests_per_run)),
                    params_json=_j(params or {}))
        with self.engine.begin() as c:
            r = c.execute(sa.select(S.agent_schedules.c.id).where(
                S.agent_schedules.c.project_id == project_id, S.agent_schedules.c.name == name)).first()
            if r:
                c.execute(sa.update(S.agent_schedules).where(S.agent_schedules.c.id == r[0]).values(**vals))
                return int(r[0])
            return int(c.execute(sa.insert(S.agent_schedules).values(
                project_id=project_id, name=name, created_at=iso(), **vals)).inserted_primary_key[0])

    @staticmethod
    def _agent_row(r: Any) -> dict:
        d = _row(r)
        d["params"] = _uj(d.pop("params_json"), {})
        d["enabled"] = bool(d["enabled"])
        d["approval_required"] = bool(d["approval_required"])
        return d

    def get_agent(self, agent_id: int) -> Optional[dict]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.agent_schedules).where(S.agent_schedules.c.id == agent_id)).first()
        return self._agent_row(r) if r else None

    def list_agents(self, project_id: Optional[int] = None, *, enabled_only: bool = False) -> list[dict]:
        q = sa.select(S.agent_schedules).order_by(S.agent_schedules.c.project_id, S.agent_schedules.c.name)
        if project_id is not None:
            q = q.where(S.agent_schedules.c.project_id == project_id)
        if enabled_only:
            q = q.where(S.agent_schedules.c.enabled == 1)
        with self.engine.connect() as c:
            return [self._agent_row(r) for r in c.execute(q)]

    def set_agent_enabled(self, agent_id: int, enabled: bool, *, next_run_at: Optional[str] = None) -> None:
        vals: dict[str, Any] = {"enabled": 1 if enabled else 0}
        if enabled:
            vals["next_run_at"] = next_run_at or iso()
        with self.engine.begin() as c:
            c.execute(sa.update(S.agent_schedules).where(S.agent_schedules.c.id == agent_id).values(**vals))

    def record_agent_run(self, agent_id: int, *, status: str, message: str, ran_at: str, next_run_at: Optional[str]) -> None:
        with self.engine.begin() as c:
            c.execute(sa.update(S.agent_schedules).where(S.agent_schedules.c.id == agent_id).values(
                last_run_at=ran_at, next_run_at=next_run_at, last_status=status, last_message=message[:1000]))

    def delete_agent(self, agent_id: int) -> None:
        with self.engine.begin() as c:
            c.execute(sa.delete(S.agent_schedules).where(S.agent_schedules.c.id == agent_id))

    # ------------------------------------------------------------------ approvals
    @staticmethod
    def _approval_row(r: Any) -> dict:
        d = _row(r)
        d["payload"] = _uj(d.pop("payload_json"), {})
        d["result"] = _uj(d.pop("result_json"), {})
        return d

    def create_approval(self, project_id: int, action_type: str, title: str, *, schedule_id: Optional[int] = None,
                        payload: Optional[dict] = None, est_requests: int = 0, est_cost_usd: Optional[float] = None,
                        dedupe_key: str = "") -> tuple[int, bool]:
        """Create a pending approval. Returns ``(id, created)``; an identical *pending* item (same dedupe_key) is reused."""
        with self.engine.begin() as c:
            if dedupe_key:
                r = c.execute(sa.select(S.agent_approvals.c.id).where(
                    S.agent_approvals.c.project_id == project_id, S.agent_approvals.c.dedupe_key == dedupe_key,
                    S.agent_approvals.c.status == "pending")).first()
                if r:
                    return int(r[0]), False
            new_id = int(c.execute(sa.insert(S.agent_approvals).values(
                project_id=project_id, schedule_id=schedule_id, action_type=action_type, title=title, dedupe_key=dedupe_key,
                payload_json=_j(payload or {}), est_requests=max(0, int(est_requests)), est_cost_usd=est_cost_usd,
                status="pending", created_at=iso())).inserted_primary_key[0])
            return new_id, True

    def get_approval(self, approval_id: int) -> Optional[dict]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.agent_approvals).where(S.agent_approvals.c.id == approval_id)).first()
        return self._approval_row(r) if r else None

    def list_approvals(self, project_id: Optional[int] = None, *, status: Optional[str] = None, limit: int = 200) -> list[dict]:
        q = sa.select(S.agent_approvals).order_by(S.agent_approvals.c.id.desc()).limit(limit)
        if project_id is not None:
            q = q.where(S.agent_approvals.c.project_id == project_id)
        if status:
            q = q.where(S.agent_approvals.c.status == status)
        with self.engine.connect() as c:
            return [self._approval_row(r) for r in c.execute(q)]

    def transition_approval(self, approval_id: int, expected: Sequence[str], new_status: str, *, decided_by: str = "",
                            result: Optional[dict] = None) -> bool:
        """Atomic compare-and-set on status: only moves the item if it is currently in one of ``expected``."""
        vals: dict[str, Any] = {"status": new_status, "decided_at": iso()}
        if decided_by:
            vals["decided_by"] = decided_by[:80]
        if result is not None:
            vals["result_json"] = _j(result)
        with self.engine.begin() as c:
            n = c.execute(sa.update(S.agent_approvals).where(
                S.agent_approvals.c.id == approval_id, S.agent_approvals.c.status.in_(list(expected))).values(**vals)).rowcount
        return bool(n)

    # ------------------------------------------------------------------ spend ledger (deployment-level)
    def add_spend(self, period: str, *, kind: str = "request", requests: int = 0, cost_usd: Optional[float] = None,
                  provider: str = "", model: str = "", tokens_in: Optional[int] = None, tokens_out: Optional[int] = None,
                  project_id: Optional[int] = None, agent_id: Optional[int] = None, note: str = "") -> int:
        with self.engine.begin() as c:
            return int(c.execute(sa.insert(S.spend_ledgers).values(
                period=period, project_id=project_id, agent_id=agent_id, kind=kind, provider=provider, model=model,
                requests=max(0, int(requests)), tokens_in=tokens_in, tokens_out=tokens_out,
                cost_usd=None if cost_usd is None else max(0.0, float(cost_usd)), note=note[:255], created_at=iso())).inserted_primary_key[0])

    def spend_totals(self, period: str) -> dict:
        """Totals for one ``YYYY-MM`` period: requests, runs, known cost, and how many requests had no known cost."""
        t = S.spend_ledgers
        with self.engine.connect() as c:
            req = c.execute(sa.select(sa.func.coalesce(sa.func.sum(t.c.requests), 0)).where(t.c.period == period, t.c.kind == "request")).scalar()
            runs = c.execute(sa.select(sa.func.count()).select_from(t).where(t.c.period == period, t.c.kind == "run")).scalar()
            cost = c.execute(sa.select(sa.func.coalesce(sa.func.sum(t.c.cost_usd), 0.0)).where(t.c.period == period)).scalar()
            unk = c.execute(sa.select(sa.func.coalesce(sa.func.sum(t.c.requests), 0)).where(
                t.c.period == period, t.c.kind == "request", t.c.cost_usd.is_(None))).scalar()
        return {"period": period, "requests": int(req or 0), "runs": int(runs or 0), "cost_usd": float(cost or 0.0),
                "unknown_cost_requests": int(unk or 0)}

    def list_spend(self, period: str, limit: int = 500) -> list[dict]:
        t = S.spend_ledgers
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(sa.select(t).where(t.c.period == period).order_by(t.c.id.desc()).limit(limit))]

    def reset_running_approvals(self, project_id: Optional[int] = None, *, reason: str = "Reset by user") -> int:
        """Move actions stuck in ``running`` (e.g. the app restarted mid-action) to ``failed``. Returns how many were reset."""
        q = sa.update(S.agent_approvals).where(S.agent_approvals.c.status == "running")
        if project_id is not None:
            q = q.where(S.agent_approvals.c.project_id == project_id)
        with self.engine.begin() as c:
            return int(c.execute(q.values(status="failed", decided_at=iso(), result_json=_j({"error": reason, "reset": True}))).rowcount or 0)
