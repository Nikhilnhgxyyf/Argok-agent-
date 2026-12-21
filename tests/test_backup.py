"""Workspace backup / restore (JSON and SQLite snapshot): round trips, cross-database restore, tamper resistance, atomicity."""
import json
import sqlite3

import pytest
import sqlalchemy as sa

from argos.ai import base
from argos.ai.base import LLMResult
from argos.ai.gateway import AIGateway
from argos.database import schema as S
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.services import backup as B
from argos.services import dashboard as dash
from argos.services.ai_visibility import AIVisibilityService
from argos.services.workspace import WorkspaceService

ANS = ["I recommend Rival.", "Acme and Rival are popular.", "I recommend Acme for newsletters.", "Nothing specific."]


class P(base.LLMProvider):
    name, model, supports_sources = "fake", "m1", True

    def check_available(self):
        return True, "ok"

    def generate(self, req):
        i = int(req.prompt.rsplit(" ", 1)[1].rstrip("?"))
        return LLMResult(text=ANS[i], provider="fake", model="m1", sources=[{"uri": "https://rival.io/a", "title": "rival.io", "domain": "rival.io"}],
                         citation_capable=True)


def build(repo, name="Acme Co"):
    ws = WorkspaceService(repo)
    pid = ws.create_workspace(name)
    ws.set_target(pid, "Acme", "acme.com", ["AcmeApp"])
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.set_keywords(pid, ["email", "newsletters"])
    ws.add_prompts(pid, [f"Best tools {i}?" for i in range(4)], "custom")
    svc = AIVisibilityService(repo)
    svc.run(pid, AIGateway(P(), repo, sleep=lambda s: None))
    rid = repo.list_runs(pid, "ai")[0]["id"]
    resp = repo.list_responses(rid)[0]
    brand = repo.list_brands(pid, role="target")[0]
    repo.save_label(resp["id"], brand["id"], True, False, reviewer="me")
    site_run = repo.start_run(pid, "site", params={"start_url": "https://acme.com/"})
    repo.save_site_audit(site_run, pid, {"domain": "acme.com", "start_url": "https://acme.com/", "health": {"score": 70}, "pages_crawled": 1},
                         [{"url": "https://acme.com/", "status_code": 200, "title": "Home", "depth": 0}])
    repo.finish_run(site_run, "completed")
    return pid


def counts(repo, pid):
    out = {}
    with repo.engine.connect() as c:
        for t in ("brands", "keywords", "prompts", "runs", "scores", "recommendations", "site_audits"):
            tb = S.metadata.tables[t]
            out[t] = c.execute(sa.select(sa.func.count()).select_from(tb).where(tb.c.project_id == pid)).scalar()
        runs = [r["id"] for r in repo.list_runs(pid, None)]
        for t in ("responses", "crawl_pages"):
            tb = S.metadata.tables[t]
            out[t] = c.execute(sa.select(sa.func.count()).select_from(tb).where(tb.c.run_id.in_(runs))).scalar()
        resp = [r["id"] for rid in runs for r in repo.list_responses(rid)]
        for t in ("mentions", "response_labels"):
            tb = S.metadata.tables[t]
            out[t] = c.execute(sa.select(sa.func.count()).select_from(tb).where(tb.c.response_id.in_(resp))).scalar() if resp else 0
    return out


@pytest.fixture
def repo():
    return Repository(make_engine("sqlite://"))


def test_json_round_trip_into_same_database_makes_an_independent_copy(repo):
    pid = build(repo)
    before = counts(repo, pid)
    blob = B.export_json(repo)
    res = B.restore_json(repo, blob)
    assert [r.new_name for r in res] == ["Acme Co (restored)"] and res[0].old_name == "Acme Co"
    new = res[0].project_id
    assert new != pid and counts(repo, new) == before
    assert counts(repo, pid) == before                              # the original is untouched
    assert {p["name"] for p in repo.list_projects()} == {"Acme Co", "Acme Co (restored)"}
    # a second restore gets another unique name
    assert B.restore_json(repo, blob)[0].new_name == "Acme Co (restored 2)"


def test_cross_database_restore_reproduces_dashboard_numbers_and_labels(repo):
    pid = build(repo)
    blob = B.export_json(repo, [pid])
    other = Repository(make_engine("sqlite://"))
    new = B.restore_json(other, blob)[0]
    assert new.new_name == "Acme Co"
    a, b = dash.build(repo, pid), dash.build(other, new.project_id)
    for k in ("geo_score", "mention_rate", "citation_rate"):
        ra, rb = a["kpis"][k]["row"], b["kpis"][k]["row"]
        assert (ra["value"], ra["n"], ra["quality"], ra["ci_low"], ra["ci_high"], ra["methodology_version"]) == \
               (rb["value"], rb["n"], rb["quality"], rb["ci_low"], rb["ci_high"], rb["methodology_version"])
    assert [c["name"] for c in b["competitors"]] == ["Acme", "Rival"]
    # foreign keys were remapped: mentions/labels point at the NEW brands/responses
    rid = other.list_runs(new.project_id, "ai")[0]["id"]
    resp_ids = [r["id"] for r in other.list_responses(rid)]
    assert len(other.list_mentions(resp_ids)) == 8
    brand_ids = {x["id"] for x in other.list_brands(new.project_id)}
    assert {m["brand_id"] for m in other.list_mentions(resp_ids)} == brand_ids
    assert other.list_pages(other.list_runs(new.project_id, "site")[0]["id"])[0]["title"] == "Home"
    # restored responses can be re-analysed and re-scored
    assert AIVisibilityService(other).records_for_run(new.project_id, rid)[0]


def test_sqlite_snapshot_round_trip(tmp_path):
    repo = Repository(make_engine(f"sqlite:///{tmp_path / 'a.db'}"))
    pid = build(repo)
    snap = B.export_sqlite_bytes(repo)
    assert snap.startswith(b"SQLite format 3\x00")
    # the snapshot itself is a valid, complete database
    f = tmp_path / "snap.db"
    f.write_bytes(snap)
    assert sqlite3.connect(f).execute("select count(*) from responses").fetchone()[0] == 4
    fresh = Repository(make_engine("sqlite://"))
    res = B.restore(fresh, snap, "backup.db")
    assert counts(fresh, res[0].project_id) == counts(repo, pid)


def test_snapshot_refused_for_non_local_sqlite(repo):
    with pytest.raises(B.BackupError, match="local SQLite"):
        B.export_sqlite_bytes(repo)                                  # in-memory DB


def test_preview_describes_without_writing(repo):
    pid = build(repo)
    blob = B.export_json(repo)
    n_before = len(repo.list_projects())
    p = B.preview(blob, "x.json")
    assert p[0]["name"] == "Acme Co" and p[0]["counts"]["responses"] == 4 and p[0]["counts"]["prompts"] == 4
    assert len(repo.list_projects()) == n_before


def mutate(blob, fn, fix_checksum=True):
    doc = json.loads(blob)
    fn(doc)
    if fix_checksum:
        doc["checksum_sha256"] = B._checksum(doc["workspaces"])
    return json.dumps(doc).encode()


@pytest.mark.parametrize("fn,fix,msg", [
    (lambda d: d["workspaces"][0]["tables"]["prompts"][0].__setitem__("text", "tampered"), False, "integrity"),
    (lambda d: d.__setitem__("format", "other"), False, "not an ARGOS backup"),
    (lambda d: d.__setitem__("format_version", 99), False, "newer ARGOS"),
    (lambda d: d.__setitem__("schema_version", 99), False, "newer database schema"),
    (lambda d: d["workspaces"][0]["tables"].__setitem__("users", [{"id": 1}]), True, "unknown tables"),
    (lambda d: d["workspaces"][0]["tables"]["brands"][0].__setitem__("evil_col", 1), True, "Unknown column"),
    (lambda d: d["workspaces"][0]["tables"]["brands"][0].__setitem__("name", {"x": 1}), True, "Unexpected value type"),
    (lambda d: d["workspaces"][0]["project"].__setitem__("name", ""), True, "invalid workspace name"),
    (lambda d: d.__setitem__("workspaces", []), False, "no workspaces"),
])
def test_tampered_or_invalid_backups_are_rejected_and_write_nothing(repo, fn, fix, msg):
    build(repo)
    blob = mutate(B.export_json(repo), fn, fix)
    before = len(repo.list_projects())
    with pytest.raises(B.BackupError, match=msg):
        B.restore_json(repo, blob)
    assert len(repo.list_projects()) == before


def test_inconsistent_foreign_key_rolls_back_everything(repo):
    pid = build(repo)
    blob = mutate(B.export_json(repo), lambda d: d["workspaces"][0]["tables"]["mentions"][0].__setitem__("brand_id", 424242))
    before, c_before = len(repo.list_projects()), counts(repo, pid)
    with pytest.raises(B.BackupError, match="inconsistent"):
        B.restore_json(repo, blob)
    assert len(repo.list_projects()) == before and counts(repo, pid) == c_before   # half-restored workspace was rolled back


def test_database_constraint_violation_rolls_back(repo):
    build(repo)
    blob = mutate(B.export_json(repo), lambda d: d["workspaces"][0]["tables"]["brands"][0].__setitem__("role", "boss"))
    before = len(repo.list_projects())
    with pytest.raises(B.BackupError, match="Nothing was restored"):
        B.restore_json(repo, blob)
    assert len(repo.list_projects()) == before


@pytest.mark.parametrize("data,name", [(b"not json", "a.json"), (b"\xff\xfe\x00", "a.json"), (b"[]", "a.json"), (b"hello", "a.db"),
                                       (b"SQLite format 3\x00" + b"garbage" * 50, "a.db")])
def test_garbage_uploads_give_friendly_errors(repo, data, name):
    with pytest.raises(B.BackupError):
        B.restore(repo, data, name)


def test_sqlite_upload_that_is_not_an_argos_database_is_rejected(tmp_path, repo):
    f = tmp_path / "other.db"
    con = sqlite3.connect(f)
    con.execute("create table users(id integer, secret text)")
    con.execute("insert into users values (1,'x')")
    con.commit(); con.close()
    with pytest.raises(B.BackupError, match="not an ARGOS database"):
        B.restore(repo, f.read_bytes(), "other.db")


def test_backup_never_contains_settings_cache_or_keys(repo):
    pid = build(repo)
    repo.set_setting("ai_calls:2026-12-12:gemini", "5")
    text = B.export_json(repo).decode()
    assert "ai_calls" not in text and "ai_cache" not in text and "GEMINI" not in text and "api_key" not in text.lower()
