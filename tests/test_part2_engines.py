"""Funnel engine/service, safe page fetch, new agent roles, stuck-action reset and the plain-English explainer."""
import socket

import httpx
import pytest

from argos import config as C
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.engines import funnel as fn
from argos.engines import score_diff as sd
from argos.engines.http_client import SafeFetcher
from argos.services import agents as A
from argos.services.funnel import FunnelService
from argos.services.page_fetch import fetch_page_html
from argos.services.workspace import ValidationError, WorkspaceService
from tests.test_agents_spend import Clock, runner, seed_drift, settings
from tests.test_score_diff import BAD, GOOD, provider, run, snap, sc

UA = "ArgosTest/1.0"


# ------------------------------------------------------------------ funnel
ACCESS = [{"token": "GPTBot", "vendor": "OpenAI", "purpose": "training", "allowed": False},
          {"token": "OAI-SearchBot", "vendor": "OpenAI", "purpose": "search", "allowed": True},
          {"token": "PerplexityBot", "vendor": "Perplexity", "purpose": "search", "allowed": False},
          {"token": "ChatGPT-User", "vendor": "OpenAI", "purpose": "user_fetch", "allowed": None}]
PAGES = [{"url": "https://www.acme.com/pricing/", "status_code": 200}, {"url": "https://acme.com/", "status_code": 200},
         {"url": "https://acme.com/old", "status_code": 404}]


def answers(*urls, capable=True):
    return [{"status": "ok", "citation_capable": capable, "sources": [{"url": u} for u in urls]}]


def test_norm_url_ignores_www_slash_query_fragment_and_case():
    assert fn.norm_url("https://WWW.Acme.com/Pricing/?a=1#x") == fn.norm_url("http://acme.com/pricing")


def test_funnel_stages_counts_and_honest_unknowns():
    rep = fn.build_funnel(ai_access=ACCESS, pages=PAGES, answers=answers("https://acme.com/pricing?x=1", "https://acme.com/blog/new", "https://other.com/acme"),
                          events=[{"event_type": "referral", "quality": "user_provided"}], target_domain="acme.com", have_audit=True)
    s = {x.key: x for x in rep.stages}
    assert (s["robots"].count, s["robots"].of) == (1, 2) and "1 bot(s) unknown" in s["robots"].note       # training bots and unknown excluded
    assert (s["crawled"].count, s["crawled"].of) == (2, 3)
    assert (s["cited"].count, s["cited"].of) == (1, 2)                                                       # only /pricing is inside the crawl
    assert "2 distinct page(s)" in s["cited"].note and "1 are outside" in s["cited"].note                    # other.com is not the target's domain
    assert s["events"].count == 1 and s["events"].quality == "user_provided"
    assert [c["crawled"] for c in rep.cited_pages] == [False, True]


def test_funnel_is_unavailable_not_zero_without_data():
    rep = fn.build_funnel(ai_access=[], pages=[], answers=[], events=[], target_domain="acme.com", have_audit=False)
    assert all(s.quality == "unavailable" and s.count is None and s.rate is None for s in rep.stages)
    rep2 = fn.build_funnel(ai_access=ACCESS, pages=PAGES, answers=answers("https://acme.com/", capable=False), events=[], target_domain="acme.com", have_audit=True)
    assert {x.key: x for x in rep2.stages}["cited"].quality == "unavailable"                                 # no source-capable answers


def test_funnel_service_records_audit_events_once_and_logs_user_events(tmp_path):
    repo = Repository(make_engine(f"sqlite:///{tmp_path / 'f.db'}"))
    pid = WorkspaceService(repo).create_workspace("W")
    svc = FunnelService(repo)
    assert svc.record_latest_audit(pid) == 0 and svc.build(pid).stages[0].quality == "unavailable"
    rid = repo.start_run(pid, "site", params={})
    with repo.engine.begin() as c:
        import sqlalchemy as sa
        from argos.database import schema as S
        c.execute(sa.insert(S.site_audits).values(run_id=rid, project_id=pid, start_url="https://acme.com/", domain="acme.com", robots_json="{}", sitemap_json="{}",
                                                  ai_access_json=__import__("json").dumps(ACCESS), health_json="{}", stats_json="{}", site_issues_json="[]",
                                                  pages_crawled=0, truncated=0))
    repo.finish_run(rid, "completed", "")
    assert svc.record_latest_audit(pid) == 3 and svc.record_latest_audit(pid) == 0        # the unknown bot is skipped; idempotent
    ev = repo.list_citation_events(pid, event_type="bot_access")
    assert {e["status"] for e in ev} == {"allowed", "disallowed"} and all(e["quality"] == "measured" for e in ev)
    svc.log_event(pid, "referral", actor="ChatGPT", url="https://acme.com/")
    assert repo.list_citation_events(pid, event_type="referral")[0]["quality"] == "user_provided"
    with pytest.raises(ValueError):
        svc.log_event(pid, "nonsense")


# ------------------------------------------------------------------ safe page fetch
def factory(handler, mapping=None):
    mapping = mapping or {"example.com": ["93.184.216.34"], "10.example.com": ["10.0.0.5"]}

    def resolver(host, port):
        if host not in mapping:
            raise socket.gaierror("nx")
        return mapping[host]
    return lambda: SafeFetcher(user_agent=UA, min_delay=0, sleep=lambda s: None, resolver=resolver, transport=httpx.MockTransport(handler))


SETTINGS = C.Settings(crawl_user_agent=UA)


def site(robots="User-agent: *\nAllow: /\n", page="<html><body><h1>Hi</h1></body></html>", status=200, ctype="text/html"):
    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=robots, headers={"content-type": "text/plain"})
        return httpx.Response(status, text=page, headers={"content-type": ctype})
    return handler


def test_fetch_returns_html_when_allowed():
    assert "<h1>Hi</h1>" in fetch_page_html("https://example.com/p", SETTINGS, fetcher_factory=factory(site()))


@pytest.mark.parametrize("url,handler,needle", [
    ("ftp://example.com/x", site(), "https://"),
    ("https://10.example.com/x", site(), "cannot be fetched"),                                   # private address (SSRF guard)
    ("https://example.com/private/x", site(robots="User-agent: *\nDisallow: /private/\n"), "robots.txt asks"),
    ("https://example.com/x", site(status=404), "HTTP 404"),
    ("https://example.com/x", site(page="{}", ctype="application/json"), "not an HTML page"),
])
def test_fetch_refuses_unsafe_or_disallowed(url, handler, needle):
    with pytest.raises(ValidationError) as e:
        fetch_page_html(url, SETTINGS, fetcher_factory=factory(handler))
    assert needle in str(e.value)


# ------------------------------------------------------------------ roles, reset, explainer
def make(tmp_path):
    repo = Repository(make_engine(f"sqlite:///{tmp_path / 'r.db'}"))
    return repo, WorkspaceService(repo).create_workspace("W")


def test_competitor_watch_and_report_compile_roles(tmp_path):
    from argos.ai.gateway import AIGateway
    from argos.services.ai_visibility import AIVisibilityService
    repo, pid = make(tmp_path)
    ws = WorkspaceService(repo)
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.add_competitor(pid, "Globex", "globex.com")
    ws.add_prompts(pid, [f"Best tools {i}?" for i in range(4)])
    r = runner(repo)
    cw = r.create_agent(pid, "comp", "competitor_watch")
    rc = r.create_agent(pid, "rep", "report_compile")
    assert r.run_agent(cw).created == 0 and r.run_agent(rc).created == 0                # nothing stored yet
    for ans, src in ((GOOD, "https://acme.com/a"), (BAD, "https://rival.io/a")):
        repo.cache_purge(expired_only=False)
        AIVisibilityService(repo).run(pid, AIGateway(provider(ans, src), repo, sleep=lambda s: None))
    assert r.run_agent(cw).created == 1 and r.run_agent(rc).created == 1
    items = {a["action_type"]: a for a in repo.list_approvals(pid)}
    assert "Globex" in items["review_competitor_move"]["payload"]["appeared"]
    assert items["review_report"]["payload"]["markdown"].lstrip().startswith("#")
    assert all(a["est_requests"] == 0 for a in items.values())                          # these roles never spend
    assert r.run_agent(cw).deduped == 1


def test_role_labels_match_the_ui_names():
    assert A.ROLES["prompt_refresh"][0] == "Visibility Checker" and A.ROLES["competitor_watch"][0] == "Competitor Monitor" and A.ROLES["report_compile"][0] == "Report Compiler"


def test_reset_stuck_moves_only_running_items(tmp_path):
    repo, pid = make(tmp_path)
    other = WorkspaceService(repo).create_workspace("Other")
    a, _ = repo.create_approval(pid, "t", "A", dedupe_key="a")
    b, _ = repo.create_approval(pid, "t", "B", dedupe_key="b")
    c, _ = repo.create_approval(other, "t", "C", dedupe_key="c")
    for i in (a, c):
        repo.transition_approval(i, ["pending"], "running")
    r = A.AgentRunner(repo, settings(), clock=Clock())
    assert r.reset_stuck(pid) == 1
    assert [repo.get_approval(i)["status"] for i in (a, b, c)] == ["failed", "pending", "running"]
    assert repo.get_approval(a)["result"]["reset"] is True and r.reset_stuck(pid) == 0


def test_explain_is_plain_english_and_honest():
    old = snap(1, {"p1": (1, 0), "p2": (1, 0)}, scores=[sc(0.9, 0.8, 0.95), sc(0.5, 0.4, 0.6, key="citation_rate")])
    new = snap(2, {"p1": (0, 1), "p2": (0, 1)}, scores=[sc(0.1, 0.05, 0.2), sc(0.5, 0.4, 0.6, key="citation_rate")])
    text = "\n".join(sd.explain(sd.diff_runs(old, new)))
    assert "Mention Rate fell from 90% to 10%" in text and "likely a real change" in text
    assert "Citation Rate was unchanged at 50%" in text and "What changed alongside it" in text and "Rival" in text
    none = "\n".join(sd.explain(sd.diff_runs(snap(1, {"a": (1, 0)}), snap(2, {"a": (1, 0)}))))
    assert "not available in both runs" not in none
