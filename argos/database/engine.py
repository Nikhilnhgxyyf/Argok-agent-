"""Engine factory. SQLite gets safe pragmas; any other URL (e.g. PostgreSQL) is passed through."""
from __future__ import annotations

import logging
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.engine import Engine

from .schema import SCHEMA_VERSION, metadata, schema_info

log = logging.getLogger("argos.db")


class DatabaseUnavailable(RuntimeError):
    """The configured database could not be opened. The message never contains credentials."""


def make_engine(url: str) -> Engine:
    # Only plain local SQLite files get the SQLite-specific handling. Remote databases (PostgreSQL/Supabase, libSQL/Turso)
    # are passed through to SQLAlchemy as configured.
    is_sqlite = url.startswith("sqlite:") or url.startswith("sqlite+pysqlite:")
    if is_sqlite and ":memory:" not in url and url != "sqlite://":
        path = url.split("///", 1)[-1].split("?", 1)[0]
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict = {"future": True}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if ":memory:" in url or url == "sqlite://":
            kwargs["poolclass"] = sa.pool.StaticPool
    else:
        # Hosted databases drop idle connections (Streamlit Cloud apps sleep). Test a connection before use and recycle often.
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = 280
        if url.startswith("postgresql+psycopg://"):
            # Supabase's transaction pooler (pgbouncer) does not support server-side prepared statements.
            kwargs["connect_args"] = {"prepare_threshold": None}
    try:
        engine = sa.create_engine(url, **kwargs)
    except Exception as e:  # bad URL / missing driver: say what is wrong without echoing the URL
        raise DatabaseUnavailable(f"Invalid DATABASE_URL or missing database driver ({type(e).__name__}). "
                                  "For PostgreSQL install `psycopg[binary]`; for Turso install `sqlalchemy-libsql`.") from None

    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            try:
                cur.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass
            cur.close()

    try:
        init_schema(engine)
    except RuntimeError:
        raise
    except Exception as e:
        engine.dispose()
        if is_sqlite:
            raise
        raise DatabaseUnavailable(f"Could not connect to the configured database ({type(e).__name__}). Check DATABASE_URL, the network "
                                  "allow-list of your database host, and that the password is correct.") from None
    return engine


def init_schema(engine: Engine) -> None:
    metadata.create_all(engine)
    with engine.begin() as conn:
        row = conn.execute(sa.select(schema_info.c.value).where(schema_info.c.key == "version")).first()
        if row is None:
            conn.execute(sa.insert(schema_info).values(key="version", value=str(SCHEMA_VERSION)))
        elif int(row[0]) > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema v{row[0]} is newer than this ARGOS build (v{SCHEMA_VERSION}); refusing to open it."
            )
        elif int(row[0]) < SCHEMA_VERSION:
            # v1 -> v2 only added tables, which ``create_all`` above already created; just record the new version.
            conn.execute(sa.update(schema_info).where(schema_info.c.key == "version").values(value=str(SCHEMA_VERSION)))
        # future migrations that alter existing columns belong here, before the version row is updated
