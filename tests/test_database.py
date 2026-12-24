"""Repository + schema tests. Includes real file-backed SQLite persistence across engine re-creation
(the same thing that happens when the Streamlit process restarts)."""
from datetime import timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from argos.database import schema as S
from argos.database.engine import make_engine
from argos.database.repository import DuplicateError, Repository, iso, utcnow


@pytest.fixture
def repo():
    e = make_engine("sqlite://")
    yield Repository(e)
    e.dispose()


def resp(**kw):
    d = dict(prompt_text="best crm?", platform_label="Gemini (gemini-x)", provider="gemini", model="gemini-x", source="live",
             sample_idx=0, status="ok", text="Use Acme.", citation_capable=True, tokens_in=10, tokens_out=20, cost_usd=None, latency_ms=100)
    d.update(kw)
    return d


def mention(brand_id, **kw):
    d = dict(brand_id=brand_id, mentioned=1, recommended=0, cited=None, url_in_text=0, first_pos=0, rank=1, evidence="Acme", sentiment=None,
             sentiment_n=0, detector_version="det-1")
    d.update(kw)
    return d


def setup_ai_run(repo):
    pid = repo.create_project("W")
    bid = repo.add_brand(pid, "Acme", "acme.com", ["Acme Inc"], "target")
    run = repo.start_run(pid, "ai", provider="gemini", model="gemini-x", params={"temperature": 0.7}, methodology_version="geo-v1")
    return pid, bid, run


# ------------------------------------------------------------ basic CRUD / constraints
def test_projects_unique_and_listing(repo):
    a = repo.create_project("B work")
    repo.create_project("A work")
    assert [p["name"] for p in repo.list_projects()] == ["A work", "B work"]
    with pytest.raises(DuplicateError):
        repo.create_project("A work")
    assert repo.get_project(a)["name"] == "B work"
    assert repo.get_project(9999) is None


def test_brand_roundtrip_unique_and_role_constraint(repo):
    pid = repo.create_project("W")
    bid = repo.add_brand(pid, "Acme", "acme.com", ["Acme Inc", "ACME"], "target", case_sensitive=True)
    b = repo.list_brands(pid)[0]
    assert b["aliases"] == ["Acme Inc", "ACME"] and b["case_sensitive"] is True and b["role"] == "target"
    with pytest.raises(DuplicateError):
        repo.add_brand(pid, "Acme", "", [], "competitor")
    with pytest.raises(IntegrityError):                                 # CHECK failure must NOT be reported as a duplicate
        repo.add_brand(pid, "X", "", [], "owner")
    with pytest.raises(IntegrityError):                                 # FK failure likewise
        repo.add_brand(9999, "Y", "", [], "target")
    repo.update_brand(bid, name="Acme2", domain="acme2.com", aliases=[], case_sensitive=False)
    assert repo.list_brands(pid)[0]["name"] == "Acme2"
    repo.add_brand(pid, "Rival", "", [], "competitor")
    assert [b["name"] for b in repo.list_brands(pid, role="competitor")] == ["Rival"]
    repo.delete_brand(bid)
    assert [b["name"] for b in repo.list_brands(pid)] == ["Rival"]


def test_same_brand_name_allowed_in_different_workspaces(repo):
    p1, p2 = repo.create_project("A"), repo.create_project("B")
    repo.add_brand(p1, "Acme", "", [], "target")
    repo.add_brand(p2, "Acme", "", [], "target")


def test_keywords_prompts(repo):
    pid = repo.create_project("W")
    repo.set_keywords(pid, ["crm", "sales", "crm"])
    assert sorted(repo.list_keywords(pid)) == ["crm", "sales"]
    repo.set_keywords(pid, ["x"])
    assert repo.list_keywords(pid) == ["x"]
    p = repo.add_prompt(pid, "best crm?")
    with pytest.raises(DuplicateError):
        repo.add_prompt(pid, "best crm?")
    repo.add_prompt(pid, "other?")
    repo.set_prompt_active(p, False)
    assert [x["text"] for x in repo.list_prompts(pid, active_only=True)] == ["other?"]
    assert len(repo.list_prompts(pid)) == 2
    repo.delete_prompt(p)
    assert len(repo.list_prompts(pid)) == 1


def test_settings(repo):
    assert repo.get_setting("k") is None and repo.get_setting("k", "d") == "d"
    repo.set_setting("k", "v1")
    repo.set_setting("k", "v2")
    assert repo.get_setting("k") == "v2"
    repo.set_json_setting("j", {"a": [1, 2]})
    assert repo.get_json_setting("j") == {"a": [1, 2]}
    assert repo.get_json_setting("nope", 5) == 5


# ------------------------------------------------------------ responses / atomicity / cascade
def test_response_and_mentions_roundtrip(repo):
    pid, bid, run = setup_ai_run(repo)
    rid = repo.save_response(run, resp(sources=[{"url": "https://acme.com"}]), [mention(bid, mentioned=1, recommended=1, cited=1)])
    r = repo.list_responses(run)[0]
    assert r["id"] == rid and r["sources"] == [{"url": "https://acme.com"}] and r["citation_capable"] is True
    m = repo.list_mentions([rid])[0]
    assert m["mentioned"] == 1 and m["recommended"] == 1 and m["cited"] == 1
    assert repo.list_mentions([]) == []
    assert repo.get_run(run)["params"] == {"temperature": 0.7}


def test_save_response_is_atomic(repo):
    pid, bid, run = setup_ai_run(repo)
    with pytest.raises(IntegrityError):
        repo.save_response(run, resp(), [mention(bid), mention(bid + 99)])      # 2nd mention violates FK
    assert repo.list_responses(run) == []                                        # response rolled back too
    with pytest.raises(IntegrityError):
        repo.save_response(run, resp(), [mention(bid), mention(bid)])           # duplicate (response, brand)
    assert repo.list_responses(run) == []


def test_replace_mentions_is_atomic_and_replaces(repo):
    pid, bid, run = setup_ai_run(repo)
    rid = repo.save_response(run, resp(), [mention(bid, detector_version="old")])
    repo.replace_mentions(rid, [mention(bid, detector_version="new", mentioned=0)])
    ms = repo.list_mentions([rid])
    assert len(ms) == 1 and ms[0]["detector_version"] == "new" and ms[0]["mentioned"] == 0
    with pytest.raises(IntegrityError):
        repo.replace_mentions(rid, [mention(bid), mention(bid)])
    assert repo.list_mentions([rid])[0]["detector_version"] == "new"            # unchanged after failed replace


def test_foreign_keys_enforced_and_cascade(repo):
    pid, bid, run = setup_ai_run(repo)
    rid = repo.save_response(run, resp(), [mention(bid)])
    repo.save_scores(pid, run, [dict(metric_key="x", scope="target", quality="measured", n=1, measured_at=iso())])
    repo.replace_recommendations(pid, run, "website", [dict(rule_id="r", severity="info", title="t", detail="d")])
    with pytest.raises(IntegrityError):
        repo.start_run(9999, "ai")
    repo.delete_project(pid)
    with repo.engine.connect() as c:
        for t in (S.brands, S.runs, S.responses, S.mentions, S.scores, S.recommendations, S.prompts, S.keywords):
            assert c.execute(sa.select(sa.func.count()).select_from(t)).scalar() == 0, t.name


def test_deleting_prompt_keeps_response_history(repo):
    pid, bid, run = setup_ai_run(repo)
    p = repo.add_prompt(pid, "q?")
    repo.save_response(run, resp(prompt_id=p), [])
    repo.delete_prompt(p)
    r = repo.list_responses(run)[0]
    assert r["prompt_id"] is None and r["prompt_text"] == "best crm?"          # stored text keeps history intact


def test_only_ok_filter_and_usage_and_daily_count(repo):
    pid, bid, run = setup_ai_run(repo)
    repo.save_response(run, resp(), [])
    repo.save_response(run, resp(status="error", error="boom", text="", tokens_in=None, tokens_out=None), [])
    repo.save_response(run, resp(source="manual", provider="manual", model="chatgpt-web"), [])
    repo.save_response(run, resp(source="cache"), [])
    assert len(repo.list_responses(run)) == 4 and len(repo.list_responses(run, only_ok=True)) == 3
    assert repo.count_live_requests_since(utcnow() - timedelta(hours=1)) == 2        # live only (ok + error)
    assert repo.count_live_requests_since(utcnow() + timedelta(hours=1)) == 0
    u = repo.usage_summary()
    assert len(u) == 1 and u[0]["requests"] == 2 and u[0]["errors"] == 1 and u[0]["tokens_in"] == 10 and u[0]["cost_usd"] is None


def test_labels_join_detector_output(repo):
    pid, bid, run = setup_ai_run(repo)
    rid = repo.save_response(run, resp(), [mention(bid, mentioned=1, recommended=0)])
    repo.save_label(rid, bid, True, True, "me")
    repo.save_label(rid, bid, False, False, "me")                      # relabel overwrites
    pairs = repo.labelled_pairs(pid)
    assert len(pairs) == 1
    assert pairs[0]["human_mentioned"] == 0 and pairs[0]["auto_mentioned"] == 1 and pairs[0]["detector_version"] == "det-1"


# ------------------------------------------------------------ site audit
def audit_payload():
    return dict(domain="example.com", start_url="https://example.com/", robots={"status": "ok"}, sitemap={"found": True},
                ai_access=[{"token": "GPTBot", "allowed": False}], health={"score": 77.5, "version": "health-v1"},
                stats={"pages_crawled": 2}, site_issues=[{"code": "x"}], truncated=True)


def crawl_pages(n=2):
    return [dict(url=f"https://example.com/{i}", status_code=200, depth=i, title=f"T{i}", word_count=100, body_hash="h", indexable=True,
                 schema_types=["Organization"], internal_links=3, response_ms=120, issues_struct=[{"code": "meta.missing"}], extra={"headings": [[1, "H"]]})
            for i in range(n)]


def test_site_audit_roundtrip(repo):
    pid = repo.create_project("W")
    run = repo.start_run(pid, "site")
    repo.save_site_audit(run, pid, audit_payload(), crawl_pages(2))
    repo.finish_run(run, "completed", "ok")
    a = repo.get_site_audit(run)
    assert a["health"]["score"] == 77.5 and a["truncated"] is True and a["ai_access"][0]["token"] == "GPTBot" and a["pages_crawled"] == 2
    pages = repo.list_pages(run)
    assert [p["title"] for p in pages] == ["T0", "T1"] and pages[0]["issues"] == [{"code": "meta.missing"}]
    assert pages[0]["extra"] == {"headings": [[1, "H"]]} and pages[0]["indexable"] is True and pages[0]["schema_types"] == ["Organization"]
    assert repo.latest_run(pid, "site")["id"] == run
    assert repo.get_site_audit(9999) is None


def test_save_site_audit_is_atomic(repo):
    pid = repo.create_project("W")
    run = repo.start_run(pid, "site")
    bad = crawl_pages(2)
    bad[1]["url"] = None                                         # NOT NULL violation on the 2nd page
    with pytest.raises(IntegrityError):
        repo.save_site_audit(run, pid, audit_payload(), bad)
    assert repo.get_site_audit(run) is None and repo.list_pages(run) == []


def test_latest_run_ignores_running_and_failed(repo):
    pid = repo.create_project("W")
    r1 = repo.start_run(pid, "site"); repo.finish_run(r1, "completed")
    r2 = repo.start_run(pid, "site")                              # still running
    r3 = repo.start_run(pid, "site"); repo.finish_run(r3, "failed", "x")
    assert repo.latest_run(pid, "site")["id"] == r1
    assert repo.latest_run(pid, "ai") is None
    assert repo.latest_run(pid, "site", status=("failed",))["id"] == r3
    assert {r["id"] for r in repo.list_runs(pid, "site")} == {r1, r2, r3}


# ------------------------------------------------------------ scores
def test_scores_roundtrip_and_filters(repo):
    pid = repo.create_project("W")
    run = repo.start_run(pid, "ai")
    rows = [dict(metric_key="mention_rate", scope="target", provider="gemini", model="m1", value=0.5, quality="measured", n=10, successes=5,
                 failures=5, ci_low=0.24, ci_high=0.76, ci_method="wilson", components={"a": 1}, methodology_version="geo-v1", measured_at=iso()),
            dict(metric_key="mention_rate", scope="target", provider="ollama", model="m2", value=None, quality="unavailable", n=0, measured_at=iso()),
            dict(metric_key="geo_score", scope="target", value=61.2, quality="estimated", unit="index", n=10, measured_at=iso())]
    repo.save_scores(pid, run, rows)
    assert len(repo.list_scores(pid)) == 3
    ms = repo.list_scores(pid, metric_key="mention_rate")
    assert len(ms) == 2
    g = repo.list_scores(pid, metric_key="mention_rate", provider="gemini")[0]
    assert g["value"] == 0.5 and g["components"] == {"a": 1} and g["ci_method"] == "wilson"
    unavailable = repo.list_scores(pid, provider="ollama")[0]
    assert unavailable["value"] is None and unavailable["quality"] == "unavailable"       # N/A is stored as NULL, never as 0
    assert repo.list_scores(pid, run_id=999) == []


# ------------------------------------------------------------ recommendations
def rec(rule="r1", key="", sev="warning", title="T"):
    return dict(rule_id=rule, dedupe_key=key, severity=sev, title=title, detail="d", evidence={"n": 1})


def test_recommendation_lifecycle(repo):
    pid = repo.create_project("W")
    repo.replace_recommendations(pid, None, "website", [rec("a"), rec("b", sev="error")])
    open_ = repo.list_recommendations(pid)
    assert [r["rule_id"] for r in open_] == ["b", "a"]                       # errors sort first
    a = next(r for r in open_ if r["rule_id"] == "a")
    repo.set_recommendation_status(a["id"], "dismissed")
    # next run: 'a' still triggers, 'b' no longer does, 'c' is new
    repo.replace_recommendations(pid, None, "website", [rec("a"), rec("c")])
    by_rule = {r["rule_id"]: r["status"] for r in repo.list_recommendations(pid, statuses=("open", "done", "dismissed", "stale"))}
    assert by_rule == {"a": "dismissed", "b": "stale", "c": "open"}          # dismissal sticks; vanished -> stale; no duplicates
    # b comes back -> reopened
    repo.replace_recommendations(pid, None, "website", [rec("a"), rec("b"), rec("c")])
    assert {r["rule_id"] for r in repo.list_recommendations(pid)} == {"b", "c"}


def test_recommendation_areas_are_independent(repo):
    pid = repo.create_project("W")
    repo.replace_recommendations(pid, None, "website", [rec("w1")])
    repo.replace_recommendations(pid, None, "ai_visibility", [rec("v1")])
    repo.replace_recommendations(pid, None, "website", [])                  # website rerun clears only website
    assert [r["rule_id"] for r in repo.list_recommendations(pid)] == ["v1"]
    assert [r["rule_id"] for r in repo.list_recommendations(pid, statuses=("stale",))] == ["w1"]


# ------------------------------------------------------------ AI cache
def test_cache_hit_miss_and_ttl(repo):
    repo.cache_put("k1", "gemini", "m", "text", [{"url": "u"}], 1, 2, ttl_hours=24)
    hit = repo.cache_get("k1")
    assert hit["text"] == "text" and hit["sources"] == [{"url": "u"}] and hit["tokens_out"] == 2
    assert repo.cache_get("nope") is None
    repo.cache_put("k1", "gemini", "m", "text2", [], None, None, ttl_hours=24)       # overwrite, same key
    assert repo.cache_get("k1")["text"] == "text2" and repo.cache_size() == 1
    repo.cache_put("old", "gemini", "m", "x", [], None, None, ttl_hours=-1)           # already expired
    assert repo.cache_get("old") is None and repo.cache_size() == 2
    assert repo.cache_purge() == 1 and repo.cache_size() == 1
    assert repo.cache_purge(expired_only=False) == 1 and repo.cache_size() == 0


# ------------------------------------------------------------ persistence across restarts
def test_everything_persists_across_engine_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'sub' / 'argos.db'}"
    e1 = make_engine(url)
    r1 = Repository(e1)
    pid, bid, run = setup_ai_run(r1)
    r1.set_setting("active_project", str(pid))
    rid = r1.save_response(run, resp(), [mention(bid, mentioned=1, recommended=1)])
    r1.save_scores(pid, run, [dict(metric_key="mention_rate", scope="target", value=1.0, quality="measured", n=1, successes=1, failures=0,
                                   ci_low=0.2, ci_high=1.0, ci_method="wilson", measured_at=iso())])
    r1.finish_run(run, "completed")
    srun = r1.start_run(pid, "site")
    r1.save_site_audit(srun, pid, audit_payload(), crawl_pages(3))
    r1.finish_run(srun, "completed")
    r1.replace_recommendations(pid, srun, "website", [rec("a")])
    r1.cache_put("k", "p", "m", "cached", [], None, None, 24)
    e1.dispose()                       # simulate process exit

    e2 = make_engine(url)              # simulate a fresh Streamlit process
    r2 = Repository(e2)
    assert [p["name"] for p in r2.list_projects()] == ["W"]
    assert r2.get_setting("active_project") == str(pid)
    assert r2.list_brands(pid)[0]["aliases"] == ["Acme Inc"]
    assert r2.list_responses(run)[0]["text"] == "Use Acme."
    assert r2.list_mentions([rid])[0]["recommended"] == 1
    s = r2.list_scores(pid)[0]
    assert (s["value"], s["n"], s["ci_low"]) == (1.0, 1, 0.2)
    assert r2.get_site_audit(srun)["health"]["score"] == 77.5 and len(r2.list_pages(srun)) == 3
    assert r2.latest_run(pid, "site")["id"] == srun and r2.latest_run(pid, "ai")["id"] == run
    assert [x["rule_id"] for x in r2.list_recommendations(pid)] == ["a"]
    assert r2.cache_get("k")["text"] == "cached"
    # schema re-initialisation on an existing DB must not wipe or duplicate anything
    assert len(r2.list_projects()) == 1
    with e2.connect() as c:
        assert c.execute(sa.select(sa.func.count()).select_from(S.schema_info)).scalar() == 1
        assert c.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
        assert c.execute(sa.text("PRAGMA journal_mode")).scalar().lower() == "wal"
    e2.dispose()


def test_two_connections_see_each_others_commits(tmp_path):
    """Streamlit runs each session in its own thread: committed data must be visible across connections."""
    url = f"sqlite:///{tmp_path / 'a.db'}"
    e1, e2 = make_engine(url), make_engine(url)
    Repository(e1).create_project("shared")
    assert [p["name"] for p in Repository(e2).list_projects()] == ["shared"]
    e1.dispose(); e2.dispose()
