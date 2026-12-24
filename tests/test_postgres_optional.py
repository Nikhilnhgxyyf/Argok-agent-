"""OPTIONAL: runs the schema, services and backup against a REAL PostgreSQL server (embedded via the `pgserver` package).
Skipped automatically when `pgserver`/`psycopg` are not installed (they are not runtime requirements). Install with
`pip install pgserver "psycopg[binary]"` to run it."""
import pytest

pgserver = pytest.importorskip("pgserver")
pytest.importorskip("psycopg")

from argos.config import normalize_database_url  # noqa: E402
from argos.database.engine import make_engine  # noqa: E402
from argos.database.repository import DuplicateError, Repository  # noqa: E402
from argos.services import backup as B  # noqa: E402
from argos.services import dashboard as dash  # noqa: E402
from tests.test_backup import build, counts  # noqa: E402


@pytest.fixture(scope="module")
def pg_url(tmp_path_factory):
    srv = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata")), cleanup_mode="stop")
    yield normalize_database_url(srv.get_uri())
    srv.cleanup()


@pytest.fixture
def pg(pg_url):
    eng = make_engine(pg_url)
    repo = Repository(eng)
    with eng.begin() as c:                                      # clean slate between tests
        c.exec_driver_sql("TRUNCATE projects, settings, ai_cache RESTART IDENTITY CASCADE")
    yield repo
    eng.dispose()


def test_url_is_normalised_to_psycopg3(pg_url):
    assert pg_url.startswith("postgresql+psycopg://")


def test_full_workflow_on_postgres_and_unique_violation_mapping(pg):
    pid = build(pg)                                              # workspace, brands, prompts, AI run, labels, site audit
    vm = dash.build(pg, pid)
    assert vm["kpis"]["mention_rate"]["row"]["n"] == 4 and vm["kpis"]["mention_rate"]["row"]["quality"] == "measured"
    assert [c["name"] for c in vm["competitors"]] == ["Acme", "Rival"]
    with pytest.raises(DuplicateError):
        pg.create_project("Acme Co")                             # UNIQUE violation is recognised on PostgreSQL too (SQLSTATE 23505)


def test_backup_moves_between_sqlite_and_postgres_both_ways(pg):
    sqlite_repo = Repository(make_engine("sqlite://"))
    sp = build(sqlite_repo)
    restored = B.restore_json(pg, B.export_json(sqlite_repo))[0]
    assert counts(pg, restored.project_id) == counts(sqlite_repo, sp)
    back = Repository(make_engine("sqlite://"))
    r2 = B.restore_json(back, B.export_json(pg, [restored.project_id]))[0]
    assert counts(back, r2.project_id) == counts(sqlite_repo, sp)


def test_atomic_rollback_on_postgres(pg):
    build(pg)
    import json
    doc = json.loads(B.export_json(pg))
    doc["workspaces"][0]["tables"]["brands"][0]["role"] = "boss"          # violates the CHECK constraint
    doc["checksum_sha256"] = B._checksum(doc["workspaces"])
    before = len(pg.list_projects())
    with pytest.raises(B.BackupError):
        B.restore_json(pg, json.dumps(doc).encode())
    assert len(pg.list_projects()) == before
