"""Engine factory. SQLite gets safe pragmas; any other URL (e.g. PostgreSQL) is passed through."""
from __future__ import annotations

import logging
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.engine import Engine

from .schema import SCHEMA_VERSION, metadata, schema_info

log = logging.getLogger("argos.db")


def make_engine(url: str) -> Engine:
    is_sqlite = url.startswith("sqlite")
    if is_sqlite and ":memory:" not in url and url != "sqlite://":
        path = url.split("///", 1)[-1]
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict = {"future": True}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if ":memory:" in url or url == "sqlite://":
            kwargs["poolclass"] = sa.pool.StaticPool
    engine = sa.create_engine(url, **kwargs)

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

    init_schema(engine)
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
        # future migrations: if int(row[0]) < SCHEMA_VERSION: run migration steps here
