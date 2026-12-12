"""Data access layer. All writes happen inside a transaction (``engine.begin()``): either every
row of an operation is stored or none is. SQL is built with SQLAlchemy Core, so every value is
a bound parameter (no string-built SQL anywhere).
"""
from __future__ import annotations

import json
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
    def __init__(self, engine: Engine):
        self.engine = engine

    # ------------------------------------------------------------------ settings
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(S.settings.c.value).where(S.settings.c.key == key)).first()
        return r[0] if r else default

    def set_setting(self, key: str, value: str) -> None:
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
        with self.engine.begin() as c:
            for r in rows:
                v = dict(r)
                v["project_id"] = project_id
                v["run_id"] = run_id
                v["components_json"] = _j(v.pop("components", v.get("components_json", {})))
                c.execute(sa.insert(S.scores).values(**v))

    def replace_scores(self, project_id: int, run_id: int, rows: Sequence[dict]) -> None:
        """Atomically replace all score rows of a run (used when a run is re-analysed). Other runs are untouched."""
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
        with self.engine.connect() as c:
            rows = [_row(r) for r in c.execute(q)]
        for r in rows:
            r["components"] = _uj(r.pop("components_json"), {})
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
