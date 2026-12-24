"""Streamlit AppTest smoke tests: every page renders without exceptions on an empty database and on a populated one,
survives a 'restart' (cache cleared, same SQLite file), and never renders model text as HTML."""
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from argos.ai import base
from argos.ai.base import LLMResult
from argos.ai.gateway import AIGateway
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.services.ai_visibility import AIVisibilityService
from argos.services.workspace import WorkspaceService

VIEWS = ["dashboard", "discovery", "ai_visibility", "website", "brands", "competitors", "opportunities", "issues", "reports", "autopilot", "settings"]
HOSTILE = '<script>alert(1)</script> <img src=x onerror=alert(2)> I recommend Acme.'


def _page():
    import importlib
    import os
    import streamlit as st
    from argos.components import theme
    theme.inject()
    importlib.import_module(f"argos.views.{os.environ['ARGOS_TEST_VIEW']}").render()


class Hostile(base.LLMProvider):
    name, model, supports_sources = "fake", "hostile-1", False

    def check_available(self):
        return True, "ok"

    def generate(self, req):
        text = HOSTILE if req.prompt.endswith("1?") else '<script>alert(3)</script> Rival is great. <img src=x onerror=alert(4)>'
        return LLMResult(text=text, provider=self.name, model=self.model, sources=[], citation_capable=False)


@pytest.fixture
def dbfile(tmp_path, monkeypatch):
    path = tmp_path / "ui.db"
    monkeypatch.setenv("ARGOS_DATABASE_URL", f"sqlite:///{path}")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")          # nothing listens -> provider honestly unavailable
    st.cache_resource.clear()
    yield path
    st.cache_resource.clear()


def populate(path):
    repo = Repository(make_engine(f"sqlite:///{path}"))
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("Smoke")
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.set_keywords(pid, ["email"])
    ws.add_prompts(pid, [f"Best email tools {i}?" for i in range(3)])
    AIVisibilityService(repo).run(pid, AIGateway(Hostile(), repo, sleep=lambda s: None))
    repo.engine.dispose()
    return pid


def run_view(view, monkeypatch):
    monkeypatch.setenv("ARGOS_TEST_VIEW", view)
    return AppTest.from_function(_page, default_timeout=60).run()


@pytest.mark.parametrize("view", VIEWS)
def test_every_page_renders_on_empty_database(view, dbfile, monkeypatch):
    at = run_view(view, monkeypatch)
    assert not at.exception, [x.value for x in at.exception]


@pytest.mark.parametrize("view", VIEWS)
def test_every_page_renders_with_data_and_after_restart(view, dbfile, monkeypatch):
    populate(dbfile)
    at = run_view(view, monkeypatch)
    assert not at.exception, [x.value for x in at.exception]
    st.cache_resource.clear()                                          # simulated process restart: only the SQLite file remains
    at2 = run_view(view, monkeypatch)
    assert not at2.exception, [x.value for x in at2.exception]


def test_dashboard_shows_persisted_numbers_after_restart(dbfile, monkeypatch):
    populate(dbfile)
    st.cache_resource.clear()
    at = run_view("dashboard", monkeypatch)
    text = " ".join(m.value for m in at.markdown)
    assert "33.3%" in text                                             # Acme mentioned in 1 of 3 answers
    assert "Measured" in text and "N/A" in text                        # website health has no audit -> N/A, not 0


def test_model_text_is_never_injected_as_html(dbfile, monkeypatch):
    populate(dbfile)
    for view in ("dashboard", "competitors", "opportunities", "issues", "ai_visibility", "reports"):
        at = run_view(view, monkeypatch)
        assert not at.exception, view
        for m in at.markdown:
            assert "<script" not in m.value.lower(), (view, m.value[:200])
            assert "<img" not in m.value.lower(), (view, m.value[:200])
    # and the evidence IS shown, escaped, on the competitor page
    at = run_view("competitors", monkeypatch)
    assert any("&lt;script&gt;" in m.value for m in at.markdown)


def test_workspace_onboarding_when_empty(dbfile, monkeypatch):
    at = run_view("dashboard", monkeypatch)
    assert any("Welcome to ARGOS" in m.value for m in at.markdown)
