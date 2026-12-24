"""Site-audit service (crawler -> audit -> SQLite) and recommendation rules."""
import socket

import httpx
import pytest

from argos.config import Settings
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.engines.http_client import SafeFetcher
from argos.engines.statistics import rate_metric
from argos.services.recommendations import ai_recommendations, website_recommendations
from argos.services.site_audit import SiteAuditService
from argos.services.workspace import ValidationError, WorkspaceService
from tests.test_crawler import BASIC, PUBLIC, UA, Site, page

MAPPING = {"example.com": [PUBLIC], "www.example.com": [PUBLIC], "other.com": ["1.1.1.1"]}


def factory_for(site):
    def resolver(host, port):
        if host not in MAPPING:
            raise socket.gaierror("nx")
        return MAPPING[host]

    def make():
        return SafeFetcher(user_agent=UA, min_delay=0, sleep=lambda s: None, resolver=resolver, transport=httpx.MockTransport(site))
    return make


def svc(repo, site):
    return SiteAuditService(repo, Settings(crawl_user_agent=UA), fetcher_factory=factory_for(site))


@pytest.fixture
def env():
    e = make_engine("sqlite://")
    repo = Repository(e)
    pid = WorkspaceService(repo).create_workspace("W")
    yield repo, pid
    e.dispose()


def test_full_audit_is_persisted_scored_and_recommended(env):
    repo, pid = env
    site = Site(BASIC, robots="User-agent: *\nDisallow: /private/\n")
    s = svc(repo, site).run(pid, "https://example.com/", max_pages=20)
    assert s.status == "completed" and s.pages == 4 and s.health is not None and 0 < s.health <= 100
    audit = repo.get_site_audit(s.run_id)
    assert audit["domain"] == "example.com" and audit["robots"]["status"] == "ok" and audit["health"]["score"] == pytest.approx(s.health)
    assert audit["health"]["quality"] == "estimated" and audit["stats"]["pages_crawled"] == 4
    assert "/private/secret" not in site.fetched_paths()
    pages = repo.list_pages(s.run_id)
    assert {p["url"] for p in pages} >= {"https://example.com/", "https://example.com/a", "https://example.com/b"}
    assert all(isinstance(p["issues"], list) for p in pages)
    # scores: composite + per-check Wilson rates
    sc = {x["metric_key"]: x for x in repo.list_scores(pid, run_id=s.run_id, scope="site")}
    assert sc["website_health"]["value"] == pytest.approx(s.health) and sc["website_health"]["quality"] == "estimated"
    t = sc["check:title_present"]
    assert (t["successes"], t["n"], t["ci_method"]) == (3, 3, "wilson-95")       # 3 HTML 2xx pages (the 404 is not an HTML page) and t["quality"] == "measured"
    # recommendations include the broken link found on /a -> /missing
    recs = repo.list_recommendations(pid, area="website")
    assert any(r["rule_id"] == "website.links.broken" and r["severity"] == "error" for r in recs)
    assert repo.latest_run(pid, "site")["id"] == s.run_id


def test_unsafe_urls_are_rejected_before_any_run_or_request(env):
    repo, pid = env
    site = Site(BASIC)
    for url in ("http://127.0.0.1/", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "ftp://example.com/", "https://user:pw@example.com/",
                "http://localhost:8501/"):
        with pytest.raises(ValidationError):
            svc(repo, site).run(pid, url)
    assert repo.list_runs(pid) == [] and site.requests == []


def test_robots_disallow_all_produces_failed_run_and_no_fabricated_score(env):
    repo, pid = env
    site = Site(BASIC, robots="User-agent: *\nDisallow: /\n")
    s = svc(repo, site).run(pid, "https://example.com/")
    assert s.status == "failed" and s.health is None
    assert [p for p in site.fetched_paths() if p != "/robots.txt"] == []
    row = repo.list_scores(pid, run_id=s.run_id, metric_key="website_health")[0]
    assert row["value"] is None and row["quality"] == "unavailable"           # recorded as N/A, never 0
    assert repo.get_site_audit(s.run_id)["robots"]["status"] == "ok"           # the reason stays visible to the user
    assert repo.latest_run(pid, "site") is None                                # failed runs are not "latest completed"


def test_robots_server_error_skips_crawl(env):
    repo, pid = env
    s = svc(repo, Site(BASIC, robots="x", robots_status=503)).run(pid, "https://example.com/")
    assert s.status == "failed" and s.pages == 0 and s.health is None


def test_page_limit_makes_run_partial(env):
    repo, pid = env
    s = svc(repo, Site(BASIC)).run(pid, "https://example.com/", max_pages=2)
    assert s.status == "partial" and s.pages == 2
    assert repo.get_site_audit(s.run_id)["truncated"] is True


def test_unexpected_errors_fail_the_run_without_leaking_details(env, monkeypatch):
    repo, pid = env
    from argos.engines import crawler

    def boom(self):
        raise RuntimeError("super-secret-internal-detail")
    monkeypatch.setattr(crawler.SiteCrawler, "run", boom)
    s = svc(repo, Site(BASIC)).run(pid, "https://example.com/")
    assert s.status == "failed" and "super-secret" not in " ".join(s.notes)
    assert "super-secret" not in repo.get_run(s.run_id)["note"]


def test_audit_results_survive_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'a.db'}"
    e1 = make_engine(url)
    repo = Repository(e1)
    pid = WorkspaceService(repo).create_workspace("W")
    s = svc(repo, Site(BASIC)).run(pid, "https://example.com/")
    e1.dispose()
    r2 = Repository(make_engine(url))
    assert r2.get_site_audit(s.run_id)["health"]["score"] == pytest.approx(s.health)
    assert len(r2.list_pages(s.run_id)) == s.pages
    assert r2.list_recommendations(pid, area="website")


def test_rerun_replaces_open_recommendations_and_keeps_history(env):
    repo, pid = env
    bad = dict(BASIC)
    s1 = svc(repo, Site(bad)).run(pid, "https://example.com/")
    fixed = dict(BASIC)
    fixed["/a"] = page("About us page here", links=["/", "/b"])            # broken link removed
    s2 = svc(repo, Site(fixed)).run(pid, "https://example.com/")
    open_codes = {r["rule_id"] for r in repo.list_recommendations(pid, area="website")}
    stale_codes = {r["rule_id"] for r in repo.list_recommendations(pid, area="website", statuses=("stale",))}
    assert "website.links.broken" in stale_codes and "website.links.broken" not in open_codes
    assert [r["id"] for r in repo.list_runs(pid, "site")] == [s2.run_id, s1.run_id]          # both runs kept
    assert len(repo.list_scores(pid, metric_key="website_health")) == 2


# ------------------------------------------------------------------ recommendation rules
def test_website_recommendations_group_by_code_and_sort_by_severity():
    site_issues = [{"code": "sitemap.missing", "severity": "warning", "message": "No XML sitemap", "url": "https://x.com/"},
                   {"code": "crawl.truncated", "severity": "info", "message": "truncated", "url": "https://x.com/"}]
    pages = [{"url": f"https://x.com/{i}", "issues": [{"code": "meta.missing", "severity": "warning", "message": "Missing meta description", "url": f"https://x.com/{i}"},
                                                     {"code": "title.missing" if i == 0 else "x.none", "severity": "error", "message": "Missing <title>", "url": f"https://x.com/{i}"}]}
             for i in range(3)]
    rows = website_recommendations(site_issues, pages)
    ids = [r["rule_id"] for r in rows]
    assert ids[0] == "website.title.missing" or rows[0]["severity"] == "error"
    assert "website.crawl.truncated" not in ids                                  # awareness-only items are not recommendations
    meta = next(r for r in rows if r["rule_id"] == "website.meta.missing")
    assert meta["evidence"]["count"] == 3 and "3 URL(s)" in meta["detail"] and len(meta["evidence"]["urls"]) == 3
    assert meta["title"] == "Add meta descriptions"
    assert [r["severity"] for r in rows] == sorted((r["severity"] for r in rows), key=lambda s: {"error": 0, "warning": 1, "info": 2}[s])


def mrow(key, value, n, successes=None, lo=None, hi=None):
    return {"metric_key": key, "value": value, "n": n, "successes": successes, "ci_low": lo, "ci_high": hi}


def test_ai_recommendations_rules_fire_only_on_evidence():
    scores = {"mention_rate": mrow("mention_rate", 0.1, 20, 2, 0.03, 0.30), "citation_rate": mrow("citation_rate", None, 0)}
    from argos.engines.competitor_analysis import PromptVisibility
    pv = [PromptVisibility("q gap", 3, 0, 0, {5: 2}, {5: 1}, "gap"), PromptVisibility("q ok", 3, 3, 3, {5: 0}, {5: 0}, "owned"),
          PromptVisibility("q behind", 4, 2, 1, {5: 3}, {5: 3}, "behind")]
    km = [rate_metric("keyword:SSO", "SSO", 0, 8), rate_metric("keyword:API", "API", 4, 8), rate_metric("keyword:x", "x", 0, 2)]
    recs = ai_recommendations(target_name="Acme", scores=scores, prompt_rows=pv, has_competitors=False, keyword_metrics=km, provider_label="Gemini")
    ids = {r["rule_id"] for r in recs}
    assert {"ai.low_mention", "ai.citation_unmeasurable", "ai.no_competitors", "ai.prompt_gap", "ai.competitor_ahead", "ai.attribute_missing"} <= ids
    assert "ai.low_sample" not in ids
    assert sum(r["rule_id"] == "ai.attribute_missing" for r in recs) == 1      # "x" has n=2 (<5) -> no rule; API has coverage
    gap = next(r for r in recs if r["rule_id"] == "ai.prompt_gap")
    assert "q gap" in gap["title"] and gap["dedupe_key"] and "will improve" not in gap["detail"].lower()          # no promises
    keys = [(r["rule_id"], r["dedupe_key"]) for r in recs]
    assert len(keys) == len(set(keys))                                        # unique (DB constraint)


def test_ai_recommendations_quiet_when_things_are_fine_and_flag_small_samples():
    good = {"mention_rate": mrow("mention_rate", 0.8, 30, 24, 0.63, 0.91), "citation_rate": mrow("citation_rate", 0.6, 30, 18, 0.42, 0.75)}
    assert ai_recommendations(target_name="Acme", scores=good, prompt_rows=[], has_competitors=True) == []
    small = {"mention_rate": mrow("mention_rate", 0.5, 4, 2, 0.15, 0.85)}
    assert [r["rule_id"] for r in ai_recommendations(target_name="Acme", scores=small, prompt_rows=[], has_competitors=True)] == ["ai.low_sample"]
    none = {"mention_rate": mrow("mention_rate", None, 0)}
    assert [r["rule_id"] for r in ai_recommendations(target_name="Acme", scores=none, prompt_rows=[], has_competitors=True)] == ["ai.no_data"]
