"""Schema v2 tables, repository CRUD, in-place upgrade from v1, and snapshot export/import of the new tables."""
import json
import sqlite3

import pytest
import sqlalchemy as sa

from argos.database import schema as S
from argos.database.engine import init_schema, make_engine
from argos.database.repository import Repository
from argos.services import backup as B
from argos.services.workspace import WorkspaceService


@pytest.fixture()
def repo(tmp_path):
    return Repository(make_engine(f"sqlite:///{tmp_path / 'a.db'}"))


def seed(repo, name="Acme Co"):
    pid = WorkspaceService(repo).create_workspace(name)
    repo.upsert_fact(pid, "Starter_Price", "Starter costs $29", expected=["$29"], outdated=["$19"], region="IN", language="EN")
    repo.add_citation_event(pid, "bot_access", actor="GPTBot", url="https://acme.com/", status="allowed", data={"robots": "ok"})
    repo.add_citation_event(pid, "citation", actor="gemini", url="https://acme.com/a", status="cited", quality="measured")
    ag = repo.upsert_agent(pid, "Daily facts", "fact_watch", interval_hours=12, enabled=True, params={"x": 1})
    repo.create_approval(pid, "review_fact_drift", "Fact flagged", schedule_id=ag, payload={"k": 1}, est_requests=3, est_cost_usd=0.5, dedupe_key="d1")
    repo.create_approval(pid, "review_fact_drift", "Orphan", payload={}, dedupe_key="d2")
    return pid, ag


def test_schema_version_and_new_tables_exist(repo):
    assert S.SCHEMA_VERSION == 2
    names = set(sa.inspect(repo.engine).get_table_names())
    assert {"ground_truth_facts", "citation_events", "agent_schedules", "agent_approvals", "spend_ledgers"} <= names


def test_v1_database_upgrades_in_place_without_losing_data(tmp_path):
    path = tmp_path / "old.db"
    eng = make_engine(f"sqlite:///{path}")
    repo = Repository(eng)
    pid = WorkspaceService(repo).create_workspace("Old")
    with eng.begin() as c:                                   # simulate a pre-v2 database
        for t in ("spend_ledgers", "agent_approvals", "agent_schedules", "citation_events", "ground_truth_facts"):
            c.execute(sa.text(f"DROP TABLE {t}"))
        c.execute(sa.update(S.schema_info).where(S.schema_info.c.key == "version").values(value="1"))
    eng.dispose()
    eng2 = make_engine(f"sqlite:///{path}")
    r2 = Repository(eng2)
    assert [p["name"] for p in r2.list_projects()] == ["Old"]
    r2.upsert_fact(pid, "k", "claim")
    with eng2.connect() as c:
        assert c.execute(sa.select(S.schema_info.c.value).where(S.schema_info.c.key == "version")).scalar() == "2"


def test_newer_schema_still_refused(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'n.db'}")
    with eng.begin() as c:
        c.execute(sa.update(S.schema_info).where(S.schema_info.c.key == "version").values(value="99"))
    with pytest.raises(RuntimeError):
        init_schema(eng)


def test_fact_crud_upsert_and_validation(repo):
    pid = WorkspaceService(repo).create_workspace("W")
    a = repo.upsert_fact(pid, " Price ", "Costs $29", expected=["$29", " "], outdated=["$19"])
    b = repo.upsert_fact(pid, "price", "Costs $30", expected=["$30"])
    assert a == b
    f = repo.list_facts(pid)[0]
    assert f["key"] == "price" and f["claim"] == "Costs $30" and f["expected"] == ["$30"] and f["quality"] == "user_provided" and f["active"] is True
    repo.upsert_fact(pid, "off", "x", active=False)
    assert [x["key"] for x in repo.list_facts(pid, active_only=True)] == ["price"]
    with pytest.raises(ValueError):
        repo.upsert_fact(pid, "", "x")
    repo.delete_fact(a)
    assert [x["key"] for x in repo.list_facts(pid)] == ["off"]


def test_citation_events_filters_and_validation(repo):
    pid = WorkspaceService(repo).create_workspace("W")
    repo.add_citation_event(pid, "crawl", url="https://a", occurred_at="2026-01-01T00:00:00.000000Z")
    repo.add_citation_event(pid, "citation", url="https://b", occurred_at="2026-02-01T00:00:00.000000Z", data={"n": 1})
    assert [e["event_type"] for e in repo.list_citation_events(pid)] == ["citation", "crawl"]
    assert len(repo.list_citation_events(pid, event_type="crawl")) == 1
    assert len(repo.list_citation_events(pid, since="2026-01-15")) == 1
    assert repo.list_citation_events(pid, event_type="citation")[0]["data"] == {"n": 1}
    with pytest.raises(ValueError):
        repo.add_citation_event(pid, "made_up")


def test_approval_dedupe_and_atomic_transitions(repo):
    pid = WorkspaceService(repo).create_workspace("W")
    i1, c1 = repo.create_approval(pid, "t", "A", dedupe_key="k")
    i2, c2 = repo.create_approval(pid, "t", "A", dedupe_key="k")
    assert (i1 == i2, c1, c2) == (True, True, False)
    assert repo.transition_approval(i1, ["pending"], "approved", decided_by="me")
    assert not repo.transition_approval(i1, ["pending"], "rejected")          # already decided
    i3, c3 = repo.create_approval(pid, "t", "A", dedupe_key="k")               # a decided item no longer blocks a new one
    assert c3 and i3 != i1


def test_spend_totals_never_invent_cost(repo):
    repo.add_spend("2026-12", requests=2, cost_usd=0.10)
    repo.add_spend("2026-12", requests=3)                                     # unknown cost
    repo.add_spend("2026-12", kind="run")
    repo.add_spend("2026-11", requests=9, cost_usd=1.0)
    t = repo.spend_totals("2026-12")
    assert t == {"period": "2026-12", "requests": 5, "runs": 1, "cost_usd": pytest.approx(0.10), "unknown_cost_requests": 3}
    assert repo.spend_totals("2030-01")["requests"] == 0


def test_json_snapshot_roundtrip_includes_v2_tables_and_remaps_ids(repo):
    pid, ag = seed(repo)
    data = B.export_json(repo, [pid])
    doc = json.loads(data)
    tabs = doc["workspaces"][0]["tables"]
    assert doc["schema_version"] == 2
    assert {len(tabs[t]) for t in ("ground_truth_facts",)} == {1} and len(tabs["citation_events"]) == 2 and len(tabs["agent_approvals"]) == 2
    assert "spend_ledgers" not in tabs
    res = B.restore_json(repo, data)[0]
    new = res.project_id
    assert new != pid and res.counts["agent_schedules"] == 1
    f = repo.list_facts(new)[0]
    assert f["key"] == "starter_price" and f["expected"] == ["$29"] and f["region"] == "IN"
    assert len(repo.list_citation_events(new)) == 2
    new_ag = repo.list_agents(new)[0]
    assert new_ag["id"] != ag and new_ag["enabled"] is False and new_ag["next_run_at"] is None   # restored agents never auto-start
    aps = {a["title"]: a for a in repo.list_approvals(new)}
    assert aps["Fact flagged"]["schedule_id"] == new_ag["id"] and aps["Orphan"]["schedule_id"] is None
    assert [a["id"] for a in repo.list_approvals(pid)] and repo.list_agents(pid)[0]["enabled"] is True   # original untouched


def test_spend_is_not_restored_or_erased_by_workspace_operations(repo):
    pid, _ = seed(repo)
    repo.add_spend("2026-12", requests=7, project_id=pid)
    data = B.export_json(repo, [pid])
    B.restore_json(repo, data)
    repo.delete_project(pid)
    assert repo.spend_totals("2026-12")["requests"] == 7


def test_old_v1_json_backup_still_restores(repo):
    pid, _ = seed(repo)
    doc = json.loads(B.export_json(repo, [pid]))
    for t in B.V2_TABLES:
        del doc["workspaces"][0]["tables"][t]
    doc["schema_version"] = 1
    doc["checksum_sha256"] = B._checksum(doc["workspaces"])        # what a genuine v1 file carries for its own contents
    res = B.restore_json(repo, json.dumps(doc).encode())
    assert res[0].counts["ground_truth_facts"] == 0 and res[0].counts["brands"] == 0


def test_old_sqlite_upload_without_v2_tables_restores(repo, tmp_path):
    pid, _ = seed(repo)
    path = tmp_path / "v1.db"
    eng = make_engine(f"sqlite:///{path}")
    r1 = Repository(eng)
    WorkspaceService(r1).create_workspace("From v1")
    with eng.begin() as c:
        for t in ("spend_ledgers", "agent_approvals", "agent_schedules", "citation_events", "ground_truth_facts"):
            c.execute(sa.text(f"DROP TABLE {t}"))
        c.execute(sa.update(S.schema_info).where(S.schema_info.c.key == "version").values(value="1"))
    eng.dispose()
    res = B.restore_sqlite(repo, path.read_bytes())
    assert res[0].new_name == "From v1" and res[0].counts["citation_events"] == 0


def test_sqlite_snapshot_export_includes_v2_rows(repo):
    pid, _ = seed(repo)
    res = B.restore_sqlite(repo, B.export_sqlite_bytes(repo))[0]
    assert len(repo.list_facts(res.project_id)) == 1 and len(repo.list_approvals(res.project_id)) == 2


def test_tampered_v2_rows_rejected(repo):
    pid, _ = seed(repo)
    doc = json.loads(B.export_json(repo, [pid]))
    doc["workspaces"][0]["tables"]["ground_truth_facts"][0]["evil"] = 1
    doc["checksum_sha256"] = B._checksum(doc["workspaces"])
    with pytest.raises(B.BackupError):
        B.restore_json(repo, json.dumps(doc).encode())
