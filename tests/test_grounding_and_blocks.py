"""Grounding / citation handling, Quick Test isolation, per-response errors, Gemini edge cases, bot-block handling, entry points."""
from pathlib import Path

import httpx
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from argos.ai import base
from argos.ai.base import AIError, LLMRequest, LLMResult
from argos.ai.gateway import AIGateway
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.engines.bot_block import classify_block, explain
from argos.services import dashboard as dash
from argos.services.ai_visibility import AIVisibilityService
from argos.services.workspace import WorkspaceService

from test_crawler import Site, crawler_for, page          # local helpers (same tests directory)

ROOT = Path(__file__).resolve().parent.parent
REDIRECT = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC"


class Scripted(base.LLMProvider):
    name, model, supports_sources = "fake", "fake-g", True

    def __init__(self, errors=None, grounded=True, sources=None):
        self.errors, self.grounded, self.sources = errors or {}, grounded, sources
        self.seen = []

    def check_available(self):
        return True, "ok"

    def generate(self, req):
        self.seen.append(req)
        for k, err in self.errors.items():
            if k in req.prompt:
                raise err
        src = self.sources if self.sources is not None else [{"url": REDIRECT, "title": "acme.com"}]
        return LLMResult(text="Acme is a decent option.", provider=self.name, model=self.model, sources=src if req.grounding else [],
                         citation_capable=bool(req.grounding), latency_ms=1)


@pytest.fixture
def env():
    e = make_engine("sqlite://")
    repo = Repository(e)
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("W")
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.add_prompts(pid, [f"Best crm tool {i}?" for i in range(4)])
    yield repo, pid, AIVisibilityService(repo)
    e.dispose()


def gw(repo, prov):
    return AIGateway(prov, repo, sleep=lambda s: None)


# ---------------------------------------------------------------- grounding and citations
def test_grounded_run_measures_citation_rate_ungrounded_is_na(env):
    repo, pid, svc = env
    svc.run(pid, gw(repo, Scripted()), grounding=True)
    rows = {r["metric_key"]: r for r in repo.list_scores(pid, scope="target")}
    assert rows["citation_rate"]["value"] == 1.0 and rows["citation_rate"]["quality"] == "measured"

    repo2 = Repository(make_engine("sqlite://"))
    ws2 = WorkspaceService(repo2)
    p2 = ws2.create_workspace("W2")
    ws2.set_target(p2, "Acme", "acme.com")
    ws2.add_prompts(p2, ["Best crm tool 1?", "Best crm tool 2?"])
    svc2 = AIVisibilityService(repo2)
    res = svc2.run(p2, gw(repo2, Scripted()), grounding=False)
    cit = [r for r in repo2.list_scores(p2, scope="target") if r["metric_key"] == "citation_rate"]
    assert not cit or cit[0]["value"] is None
    assert svc2.grounding_summary(res.run_id) == {"ok": 2, "citation_capable": 0, "with_sources": 0}


def test_grounding_summary_distinguishes_no_sources_from_off(env):
    repo, pid, svc = env
    res = svc.run(pid, gw(repo, Scripted(sources=[])), grounding=True)
    g = svc.grounding_summary(res.run_id)
    assert g["citation_capable"] == 4 and g["with_sources"] == 0


# ---------------------------------------------------------------- Quick Test
def test_quick_test_asks_one_prompt_and_never_feeds_scores_or_sources(env):
    repo, pid, svc = env
    prov = Scripted()
    first = repo.list_prompts(pid, active_only=True)[0]
    res = svc.run(pid, gw(repo, prov), grounding=True, prompt_ids=[first["id"]], note_prefix="Quick test (1 prompt); not representative.")
    assert res.ok == 1 and len(prov.seen) == 1 and prov.seen[0].grounding is True
    run = repo.get_run(res.run_id)
    assert run["params"]["quick_test"] is True and "Quick test" in (run["note"] or "")
    assert repo.list_scores(pid, run_id=res.run_id) == []                    # no headline numbers from a one-prompt check
    assert dash.list_sources(repo, pid) == []                                # and it does not become a dashboard source
    svc.run(pid, gw(repo, prov), grounding=True)                            # a real run still does
    assert len(dash.list_sources(repo, pid)) == 1


# ---------------------------------------------------------------- per-response errors never crash the batch
@pytest.mark.parametrize("kind", [base.BLOCKED, base.BAD_RESPONSE, base.NETWORK, base.SERVER])
def test_one_failing_response_is_recorded_and_the_batch_continues(env, kind):
    repo, pid, svc = env
    prov = Scripted(errors={"tool 1?": AIError(kind, f"{kind} happened")})
    res = svc.run(pid, gw(repo, prov), grounding=True)
    assert res.ok == 3 and res.errors == 1 and res.status in ("completed", "partial")
    errs = svc.run_errors(res.run_id)
    assert len(errs) == 1 and errs[0]["kind"] == kind and errs[0]["hint"] and "tool 1?" in errs[0]["prompt"]


def test_quota_stops_the_run_but_is_reported_not_raised(env):
    repo, pid, svc = env
    res = svc.run(pid, gw(repo, Scripted(errors={"tool 0?": AIError(base.QUOTA, "quota exhausted")})), grounding=True)
    assert res.ok == 0 and svc.run_errors(res.run_id)[0]["kind"] == base.QUOTA


# ---------------------------------------------------------------- Gemini edge cases through the real SDK (HTTP mocked)
genai = pytest.importorskip("google.genai")
from google.genai import types  # noqa: E402
from argos.ai.gemini_provider import GeminiProvider  # noqa: E402


def gem(handler):
    c = genai.Client(api_key="K", http_options=types.HttpOptions(httpx_client=httpx.Client(transport=httpx.MockTransport(handler))))
    return GeminiProvider("K", "gemini-3.6-flash", client=c)


def test_gemini_max_tokens_with_no_text_gets_an_actionable_error():
    body = {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "MAX_TOKENS"}]}
    with pytest.raises(AIError) as ei:
        gem(lambda r: httpx.Response(200, json=body)).generate(LLMRequest("q"))
    assert ei.value.kind == base.BAD_RESPONSE and "output limit" in str(ei.value)


@pytest.mark.parametrize("reason", ["PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION", "SPII"])
def test_gemini_other_block_reasons_map_to_blocked(reason):
    body = {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": reason}]}
    with pytest.raises(AIError) as ei:
        gem(lambda r: httpx.Response(200, json=body)).generate(LLMRequest("q"))
    assert ei.value.kind == base.BLOCKED


def test_gemini_quota_429_maps_to_quota_or_rate_limit():
    err = {"error": {"code": 429, "message": "Quota exceeded for metric", "status": "RESOURCE_EXHAUSTED"}}
    with pytest.raises(AIError) as ei:
        gem(lambda r: httpx.Response(429, json=err)).generate(LLMRequest("q"))
    assert ei.value.kind in (base.QUOTA, base.RATE_LIMIT) and "K" != str(ei.value)


# ---------------------------------------------------------------- bot-block classification and crawl behaviour
def test_classify_block():
    assert classify_block(403, {}, "") == "http_403" and classify_block(401, {}, "") == "http_401"
    assert classify_block(200, {}, "<title>Just a moment...</title>") == "challenge"
    assert classify_block(200, {"cf-mitigated": "challenge"}, "") == "challenge"
    assert classify_block(403, {}, "<h1>Access Denied</h1>") == "challenge"
    assert classify_block(429, {}, "") is None                              # rate limiting is handled by polite back-off, not as a block
    assert classify_block(200, {}, "<p>Learn what a captcha is and why sites use it.</p>" + "x" * 40000) is None
    assert classify_block(404, {}, "") is None


def test_start_page_403_stops_immediately_and_is_not_scored():
    site = Site({"/": httpx.Response(403, text="<html>Forbidden</html>", headers={"content-type": "text/html"})})
    out = crawler_for(site, {"use_sitemap_seeds": False}).run()
    assert out.stopped_reason == "blocked" and out.pages == [] and out.blocked_count == 1
    assert out.blocked_pages[0]["status"] == 403 and site.fetched_paths().count("/") == 1      # one request, no retries
    msg = explain(out.blocked_pages, domain=out.domain, pages_ok=0)
    assert "403" in msg and "No pages could be read" in msg
    assert "bypass" in msg


def test_partial_crawl_keeps_good_pages_and_reports_blocked_ones():
    routes = {"/": page("Home page title", links=["/a", "/b", "/c"]), "/a": page("About page title here"),
              "/b": httpx.Response(403, text="nope", headers={"content-type": "text/html"}),
              "/c": httpx.Response(200, text="<html><title>Just a moment...</title></html>", headers={"content-type": "text/html"})}
    out = crawler_for(Site(routes), {"use_sitemap_seeds": False}).run()
    assert {p["url"].rstrip("/").split("/")[-1] for p in out.pages} >= {"example.com", "a"}
    assert out.blocked_count == 2 and {b["reason"] for b in out.blocked_pages} == {"http_403", "challenge"}
    assert out.stats["blocked"] == 2
    assert all(p["status_code"] != 403 for p in out.pages)                 # blocked responses never become audited pages


def test_repeated_blocks_stop_the_crawl_politely():
    routes = {"/": page("Home page title", links=["/a", "/b", "/c", "/d", "/e"])}
    for p in "abcde":
        routes["/" + p] = httpx.Response(403, text="no", headers={"content-type": "text/html"})
    site = Site(routes)
    out = crawler_for(site, {"use_sitemap_seeds": False}).run()
    assert out.stopped_reason == "blocked" and out.truncated and out.blocked_count == 3


def test_audit_service_returns_a_friendly_message_not_an_exception(tmp_path):
    from argos.config import load_settings
    from argos.engines.http_client import SafeFetcher
    from argos.services.site_audit import SiteAuditService
    import socket
    e = make_engine("sqlite://")
    repo = Repository(e)
    pid = WorkspaceService(repo).create_workspace("W")
    site = Site({"/": httpx.Response(403, text="Forbidden", headers={"content-type": "text/html"})})

    def factory():
        return SafeFetcher(user_agent="ArgosBot/1.0 (+https://example.com)", min_delay=0, sleep=lambda s: None,
                           resolver=lambda h, p: ["93.184.216.34"], transport=httpx.MockTransport(site))
    res = SiteAuditService(repo, load_settings(env={}), fetcher_factory=factory).run(pid, "https://example.com/")
    assert res.status == "failed" and res.blocked == 1 and "403" in res.message and res.health is None
    e.dispose()


# ---------------------------------------------------------------- entry points and UI controls
@pytest.fixture
def uidb(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGOS_DATABASE_URL", f"sqlite:///{tmp_path / 'u.db'}")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.delenv("ARGOS_APP_PASSWORD", raising=False)
    st.cache_resource.clear()
    yield tmp_path / "u.db"
    st.cache_resource.clear()


def test_app1_shim_runs_the_real_app(uidb):
    at = AppTest.from_file(str(ROOT / "app1.py"), default_timeout=60).run()
    assert not at.exception
    assert any(b.label == "Create workspace" for b in at.button)          # same Welcome screen as app.py


def test_app_shows_a_clear_message_when_the_database_is_unreachable(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGOS_DATABASE_URL", "postgresql://u:secret-pw@127.0.0.1:1/db")
    monkeypatch.delenv("ARGOS_APP_PASSWORD", raising=False)
    st.cache_resource.clear()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not at.exception
    text = " ".join(x.value for x in at.error)
    assert "Database unavailable" in text and "secret-pw" not in text
    st.cache_resource.clear()


def test_onboarding_creates_workspace_with_starter_prompts_and_mobile_nav(uidb):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    at.text_input[0].set_value("My ws"); at.text_input[1].set_value("Acme"); at.text_input[2].set_value("acme.com")
    at.text_input[3].set_value("email marketing")
    [b for b in at.button if b.label == "Create workspace"][0].click().run()
    assert not at.exception
    repo = Repository(make_engine(f"sqlite:///{uidb}"))
    pid = repo.list_projects()[0]["id"]
    ps = repo.list_prompts(pid)
    assert len(ps) == 5 and all(p["category"] == "starter" for p in ps) and all("acme" not in p["text"].lower() for p in ps)
    assert any(s.key and s.key.startswith("mnav_") for s in at.selectbox)       # quick-jump exists once a workspace exists
    repo.engine.dispose()


def _view():
    import importlib
    from argos.components import theme
    theme.inject()
    importlib.import_module("argos.views.ai_visibility").render()


def _ui_ws(path, with_prompts):
    repo = Repository(make_engine(f"sqlite:///{path}"))
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("W")
    ws.set_target(pid, "Acme", "acme.com")
    ws.set_keywords(pid, ["crm"])
    if with_prompts:
        ws.add_prompts(pid, ["Best crm tool?"])
    repo.engine.dispose()
    return pid


def test_run_tab_shows_grounding_state_and_quick_test(uidb, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key-never-called")      # makes the provider 'configured'; no request is sent
    _ui_ws(uidb, True)
    at = AppTest.from_function(_view, default_timeout=60).run()
    assert not at.exception, [x.value for x in at.exception]
    html = " ".join(m.value for m in at.markdown)
    assert "GROUNDING ON" in html and "Citation Rate will be measured" in html
    assert any(b.label == "Quick Test (1 prompt, grounded)" for b in at.button)
    assert any(b.label == "Run measurement" for b in at.button)
    tog = [t for t in at.toggle if t.key == "run_ground"][0]
    assert tog.value is True and "Citation Rate" in tog.help                 # default ON, tooltip explains why
    tog.set_value(False).run()
    html = " ".join(m.value for m in at.markdown)
    assert "GROUNDING OFF" in html and "Citation Rate will show N/A" in html


def test_run_tab_with_no_prompts_offers_quick_add_and_starter(uidb, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key-never-called")
    pid = _ui_ws(uidb, False)
    at = AppTest.from_function(_view, default_timeout=60).run()
    assert not at.exception
    assert any("No active prompts" in w.value for w in at.warning)
    ti = [t for t in at.text_input if t.label == "Quick add a prompt"][0]
    ti.set_value("What is the best CRM for freelancers?")
    [b for b in at.button if b.label == "Add prompt"][0].click().run()
    repo = Repository(make_engine(f"sqlite:///{uidb}"))
    assert [p["text"] for p in repo.list_prompts(pid)] == ["What is the best CRM for freelancers?"]
    repo.engine.dispose()


def _disc():
    import importlib
    from argos.components import theme
    theme.inject()
    importlib.import_module("argos.views.discovery").render()


def test_discovery_auto_seeds_once_and_does_not_resurrect_deleted_prompts(uidb):
    pid = _ui_ws(uidb, False)
    at = AppTest.from_function(_disc, default_timeout=60).run()
    assert not at.exception, [x.value for x in at.exception]
    repo = Repository(make_engine(f"sqlite:///{uidb}"))
    ps = repo.list_prompts(pid)
    assert len(ps) == 5 and {p["category"] for p in ps} == {"starter"}
    for p in ps:
        repo.delete_prompt(p["id"])
    AppTest.from_function(_disc, default_timeout=60).run()
    assert repo.list_prompts(pid) == []                                     # the user's deletion is respected
    repo.engine.dispose()


def test_score_read_cache_never_serves_stale_data_after_a_write(env):
    repo, pid, svc = env
    assert repo.list_scores(pid) == []                      # cached empty
    svc.run(pid, gw(repo, Scripted()), grounding=True)
    assert repo.list_scores(pid)                            # the write invalidated the cache
    n = len(repo.list_scores(pid))
    assert len(repo.list_scores(pid)) == n                  # second read comes from cache and is identical
    repo.delete_project(pid)
    assert repo.list_scores(pid) == []


def test_sidebar_toggle_buttons_are_visible_and_touch_sized():
    from argos.components import theme
    css = theme.CSS.replace(" ", "")
    assert 'stExpandSidebarButton"]{position:fixed' in css and "min-width:44px" in css          # always reachable, >= 44px touch target
    assert 'stSidebarCollapseButton"]{display:none' not in css and 'stExpandSidebarButton"]{display:none' not in css
    assert "mascot" not in css.lower()
