"""Workspace backup / restore.

Why: on free hosts (e.g. Streamlit Community Cloud) the container disk is wiped on reboot, so a local SQLite file is not durable.
Two portable formats are supported:

* **JSON** (``argos-backup`` v1): one or more workspaces with all of their data. Works from any database to any database.
* **SQLite file** (.db): a consistent snapshot of the whole local database; can also be re-imported (workspace by workspace).

Restore is **non-destructive and atomic**: every workspace is inserted as a NEW workspace (new ids, name made unique with
"(restored)"), inside one transaction; nothing existing is overwritten, and any error rolls everything back.

Safety of untrusted uploads: no pickles/eval; the JSON must carry the ``argos-backup`` marker and a matching checksum; only
known tables and columns are accepted; value types and sizes are limited; uploaded SQLite files are opened read-only and only
SELECTed from with fixed queries. The ``settings`` table (counters, UI preferences) and ``ai_cache`` are deliberately not part of a
workspace backup, and API keys are never stored in the database at all.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from .. import __version__
from ..database import schema as S
from ..database.repository import Repository

FORMAT = "argos-backup"
FORMAT_VERSION = 1
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_ROWS = 1_000_000
MAX_VALUE_CHARS = 5_000_000

# insertion order = parents before children
CORE_TABLES = ["brands", "keywords", "prompts", "runs", "responses", "mentions", "response_labels", "crawl_pages", "site_audits",
               "scores", "recommendations"]
# schema v2 (Tier 1-3). Backups and SQLite files written before v2 simply lack these and still restore.
# ``spend_ledgers`` is deliberately NOT here: it is deployment-level, and restoring it would invent or double-count spend.
V2_TABLES = ["ground_truth_facts", "citation_events", "agent_schedules", "agent_approvals"]
TABLES = CORE_TABLES + V2_TABLES
# column -> table whose (new) id it must point to
FK_MAP = {"project_id": "projects", "brand_id": "brands", "prompt_id": "prompts", "run_id": "runs", "response_id": "responses",
          "schedule_id": "agent_schedules"}
NULLABLE_FKS = {("responses", "prompt_id"), ("recommendations", "run_id"), ("agent_approvals", "schedule_id")}


class BackupError(ValueError):
    """Message is safe to show to the user."""


@dataclass
class Restored:
    old_name: str
    new_name: str
    project_id: int
    counts: dict[str, int] = field(default_factory=dict)


# ------------------------------------------------------------------ reading a workspace
def _table(name: str) -> sa.Table:
    return S.metadata.tables[name]


def _rows(conn: Connection, stmt) -> list[dict]:
    return [dict(r._mapping) for r in conn.execute(stmt)]


def read_workspace(conn: Connection, project_id: int) -> dict[str, Any]:
    """All rows of one workspace as plain dicts (ids are the source database's ids)."""
    P = S.projects
    proj = _rows(conn, sa.select(P).where(P.c.id == project_id))
    if not proj:
        raise BackupError("Workspace not found.")
    t: dict[str, list[dict]] = {}
    present = set(sa.inspect(conn).get_table_names())      # an older SQLite upload may lack the v2 tables
    for name in ("brands", "keywords", "prompts", "runs", "scores", "recommendations", "site_audits", *V2_TABLES):
        tb = _table(name)
        if name not in present:
            t[name] = []
            continue
        t[name] = _rows(conn, sa.select(tb).where(tb.c.project_id == project_id).order_by(*tb.primary_key.columns))
    run_ids = [r["id"] for r in t["runs"]]
    t["responses"], t["crawl_pages"] = [], []
    if run_ids:
        for name in ("responses", "crawl_pages"):
            tb = _table(name)
            t[name] = _rows(conn, sa.select(tb).where(tb.c.run_id.in_(run_ids)).order_by(tb.c.id))
    resp_ids = [r["id"] for r in t["responses"]]
    t["mentions"], t["response_labels"] = [], []
    if resp_ids:
        for name in ("mentions", "response_labels"):
            tb = _table(name)
            # chunk the IN list (SQLite has a variable limit)
            for i in range(0, len(resp_ids), 500):
                t[name] += _rows(conn, sa.select(tb).where(tb.c.response_id.in_(resp_ids[i:i + 500])).order_by(tb.c.id))
    return {"project": proj[0], "tables": {k: t[k] for k in TABLES}}


def _checksum(workspaces: list[dict]) -> str:
    blob = json.dumps(workspaces, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def export_json(repo: Repository, project_ids: Optional[list[int]] = None) -> bytes:
    with repo.engine.connect() as conn:
        ids = project_ids if project_ids is not None else [p["id"] for p in repo.list_projects()]
        workspaces = [read_workspace(conn, pid) for pid in ids]
    doc = {"format": FORMAT, "format_version": FORMAT_VERSION, "schema_version": S.SCHEMA_VERSION, "app_version": __version__,
           "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "workspaces": workspaces,
           "checksum_sha256": _checksum(workspaces)}
    return json.dumps(doc, ensure_ascii=False, indent=1, default=str).encode("utf-8")


def export_sqlite_bytes(repo: Repository) -> bytes:
    """Consistent snapshot of the whole local SQLite database (works while the app is running, WAL included)."""
    url = repo.engine.url
    if repo.engine.dialect.name != "sqlite" or url.drivername not in ("sqlite", "sqlite+pysqlite") or not url.database or url.database == ":memory:":
        raise BackupError("A .db snapshot is only available for the local SQLite database. For a hosted database use the JSON backup "
                          "(or your provider's own backup tools).")
    fd, tmp = tempfile.mkstemp(suffix=".db", prefix="argos-snapshot-")
    os.close(fd)
    try:
        src = sqlite3.connect(f"file:{url.database}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


# ------------------------------------------------------------------ validation
def _clean_value(table: str, col: sa.Column, v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    try:
        py = col.type.python_type
    except NotImplementedError:
        py = str
    if py is int and isinstance(v, (int,)) and not isinstance(v, bool):
        return v
    if py is int and isinstance(v, float) and v.is_integer():
        return int(v)
    if py is float and isinstance(v, (int, float)):
        return float(v)
    if py is str and isinstance(v, str):
        if len(v) > MAX_VALUE_CHARS:
            raise BackupError(f"A value in '{table}.{col.name}' is too large.")
        return v
    raise BackupError(f"Unexpected value type in '{table}.{col.name}'.")


def _validate_workspace(ws: Any) -> dict:
    if not isinstance(ws, dict) or not isinstance(ws.get("project"), dict) or not isinstance(ws.get("tables"), dict):
        raise BackupError("The file is not a valid ARGOS backup (workspace structure).")
    unknown = set(ws["tables"]) - set(TABLES)
    if unknown:
        raise BackupError("The backup contains unknown tables: " + ", ".join(sorted(map(str, unknown))[:5]))
    name = ws["project"].get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise BackupError("The backup has an invalid workspace name.")
    out_tables: dict[str, list[dict]] = {}
    for tname in TABLES:
        rows = ws["tables"].get(tname, [])
        if not isinstance(rows, list):
            raise BackupError(f"Table '{tname}' is malformed.")
        tb = _table(tname)
        cleaned = []
        for r in rows:
            if not isinstance(r, dict):
                raise BackupError(f"Table '{tname}' is malformed.")
            bad = set(r) - set(tb.c.keys())
            if bad:
                raise BackupError(f"Unknown column(s) in '{tname}': {', '.join(sorted(map(str, bad))[:5])}")
            cleaned.append({k: _clean_value(tname, tb.c[k], v) for k, v in r.items()})
        out_tables[tname] = cleaned
    return {"project": {"name": name.strip(), "created_at": str(ws["project"].get("created_at") or "")}, "tables": out_tables}


def parse_json_backup(data: bytes) -> list[dict]:
    if len(data) > MAX_UPLOAD_BYTES:
        raise BackupError("The backup file is too large.")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise BackupError("This is not a JSON file.") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise BackupError("This file is not an ARGOS backup (missing 'argos-backup' marker).")
    if not isinstance(doc.get("format_version"), int) or doc["format_version"] > FORMAT_VERSION:
        raise BackupError("This backup was made by a newer ARGOS version. Update ARGOS and try again.")
    if not isinstance(doc.get("schema_version"), int) or doc["schema_version"] > S.SCHEMA_VERSION:
        raise BackupError("This backup uses a newer database schema than this ARGOS build.")
    workspaces = doc.get("workspaces")
    if not isinstance(workspaces, list) or not workspaces:
        raise BackupError("The backup contains no workspaces.")
    if doc.get("checksum_sha256") != _checksum(workspaces):
        raise BackupError("The backup failed its integrity check (the file was modified or is corrupted).")
    cleaned = [_validate_workspace(w) for w in workspaces]
    total = sum(len(r) for w in cleaned for r in w["tables"].values())
    if total > MAX_ROWS:
        raise BackupError("The backup contains too many rows.")
    return cleaned


def _read_sqlite_upload(data: bytes) -> list[dict]:
    if len(data) > MAX_UPLOAD_BYTES:
        raise BackupError("The database file is too large.")
    if not data.startswith(b"SQLite format 3\x00"):
        raise BackupError("This is not a SQLite database file.")
    fd, tmp = tempfile.mkstemp(suffix=".db", prefix="argos-upload-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        eng = sa.create_engine(f"sqlite:///file:{tmp}?mode=ro&uri=true", future=True)
        try:
            with eng.connect() as conn:
                insp = sa.inspect(conn)
                names = set(insp.get_table_names())
                if not {"projects", "schema_info"} <= names or not set(CORE_TABLES) <= names:
                    raise BackupError("This SQLite file is not an ARGOS database.")
                ver = conn.execute(sa.select(S.schema_info.c.value).where(S.schema_info.c.key == "version")).scalar()
                if ver is None or not str(ver).isdigit() or int(ver) > S.SCHEMA_VERSION:
                    raise BackupError("This database was written by a newer ARGOS version (or is not an ARGOS database).")
                ids = [r[0] for r in conn.execute(sa.select(S.projects.c.id).order_by(S.projects.c.id))]
                raw = [read_workspace(conn, pid) for pid in ids]
        except sa.exc.SQLAlchemyError:
            raise BackupError("This file is not a readable ARGOS database (corrupted or a different schema).") from None
        finally:
            eng.dispose()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if not raw:
        raise BackupError("The database contains no workspaces.")
    return [_validate_workspace(w) for w in raw]


# ------------------------------------------------------------------ restoring
def _unique_name(conn: Connection, base: str) -> str:
    taken = {r[0] for r in conn.execute(sa.select(S.projects.c.name))}
    if base not in taken:
        return base
    for i in range(1, 1000):
        cand = f"{base} (restored)" if i == 1 else f"{base} (restored {i})"
        cand = cand[:120]
        if cand not in taken:
            return cand
    raise BackupError("Could not find a free workspace name.")


def _insert_workspaces(repo: Repository, workspaces: list[dict]) -> list[Restored]:
    restored: list[Restored] = []
    try:
        with repo.engine.begin() as conn:                      # ONE transaction: all workspaces or none
            for ws in workspaces:
                idmap: dict[str, dict[int, int]] = {"projects": {}, "brands": {}, "prompts": {}, "runs": {}, "responses": {}, "agent_schedules": {}}
                new_name = _unique_name(conn, ws["project"]["name"])
                pid = conn.execute(sa.insert(S.projects).values(name=new_name, created_at=ws["project"]["created_at"] or
                                                                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
                                   ).inserted_primary_key[0]
                counts: dict[str, int] = {}
                for tname in TABLES:
                    tb = _table(tname)
                    for row in ws["tables"][tname]:
                        vals = dict(row)
                        old_id = vals.pop("id", None) if "id" in tb.c else None
                        if tname == "agent_schedules":
                            # a restored agent must never start spending by itself: it comes back disabled and unscheduled
                            vals.update(enabled=0, next_run_at=None)
                        if tname == "agent_approvals" and vals.get("status") in ("approved", "running"):
                            # an approval is a human decision about THIS deployment; a file can't carry one in. Back to pending.
                            vals.update(status="pending", decided_at=None, decided_by="")
                        for col, parent in FK_MAP.items():
                            if col not in vals or vals[col] is None:
                                continue
                            if col == "project_id":
                                vals[col] = pid
                                continue
                            mapped = idmap[parent].get(vals[col])
                            if mapped is None:
                                if (tname, col) in NULLABLE_FKS:
                                    vals[col] = None
                                    continue
                                raise BackupError(f"Backup is inconsistent: '{tname}.{col}' points to a missing row.")
                            vals[col] = mapped
                        res = conn.execute(sa.insert(tb).values(**vals))
                        if old_id is not None and tname in idmap:
                            idmap[tname][old_id] = res.inserted_primary_key[0]
                    counts[tname] = len(ws["tables"][tname])
                restored.append(Restored(ws["project"]["name"], new_name, pid, counts))
        repo.invalidate_cache()
    except BackupError:
        raise
    except sa.exc.IntegrityError:
        raise BackupError("The backup violates database constraints (it may be damaged or edited). Nothing was restored.") from None
    except sa.exc.SQLAlchemyError:
        raise BackupError("The database rejected the backup. Nothing was restored.") from None
    return restored


def restore_json(repo: Repository, data: bytes) -> list[Restored]:
    return _insert_workspaces(repo, parse_json_backup(data))


def restore_sqlite(repo: Repository, data: bytes) -> list[Restored]:
    return _insert_workspaces(repo, _read_sqlite_upload(data))


def preview(data: bytes, filename: str) -> list[dict]:
    """Validate an upload and describe what restoring it would add (no writes)."""
    ws = _read_sqlite_upload(data) if filename.lower().endswith((".db", ".sqlite", ".sqlite3")) else parse_json_backup(data)
    return [{"name": w["project"]["name"], "counts": {k: len(v) for k, v in w["tables"].items()}} for w in ws]


def restore(repo: Repository, data: bytes, filename: str) -> list[Restored]:
    if filename.lower().endswith((".db", ".sqlite", ".sqlite3")):
        return restore_sqlite(repo, data)
    return restore_json(repo, data)
