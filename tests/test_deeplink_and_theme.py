"""Website entry links (?agent= / ?view=) and the cream-studio theme contract."""
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from argos.components import deeplink, theme

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def dbfile(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGOS_DATABASE_URL", f"sqlite:///{tmp_path / 'dl.db'}")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.delenv("ARGOS_APP_PASSWORD", raising=False)
    st.cache_resource.clear()
    yield tmp_path
    st.cache_resource.clear()


def _heads(at):
    return " ".join(str(m.value) for m in at.markdown)


# ---------------------------------------------------------------------------------------------------- link parsing
def test_agent_links_map_to_their_pages():
    assert deeplink.target_page({"agent": "visibility"}) == "ai_visibility"
    assert deeplink.target_page({"agent": "competitor"}) == "competitors"
    assert deeplink.target_page({"agent": "drift"}) == "brands"
    assert deeplink.target_page({"agent": "report"}) == "reports"


def test_view_links_open_autopilot_and_win_over_agent():
    assert deeplink.target_page({"view": "approvals"}) == "autopilot"
    assert deeplink.target_page({"view": "run-due", "agent": "report"}) == "autopilot"


@pytest.mark.parametrize("params", [{}, {"agent": "nope"}, {"agent": "../settings"}, {"view": "<script>"}, {"tier": "scale"}, {"agent": ""}])
def test_unknown_or_hostile_values_are_ignored(params):
    assert deeplink.target_page(params) is None


def test_list_values_and_case_are_tolerated():
    assert deeplink.target_page({"agent": ["Visibility", "report"]}) == "ai_visibility"


# ---------------------------------------------------------------------------------------------------- end to end
def test_plain_visit_lands_on_dashboard_onboarding(dbfile):
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, [x.value for x in at.exception]
    assert "Welcome to ARGOS" in _heads(at)


def _workspace(tmp_path):
    from argos.database.engine import make_engine
    from argos.database.repository import Repository
    from argos.services.workspace import WorkspaceService
    repo = Repository(make_engine(f"sqlite:///{tmp_path / 'dl.db'}"))
    svc = WorkspaceService(repo)
    pid = svc.create_workspace("Link test")
    svc.set_target(pid, "Acme", "acme.com")          # most agent pages need a brand before they draw
    repo.engine.dispose()
    return pid


@pytest.mark.parametrize("params,heading", [({"agent": "visibility"}, "AI Visibility"), ({"agent": "competitor"}, "Competitor Intelligence"),
                                            ({"agent": "drift"}, "Brand Inventory"), ({"agent": "report"}, "Reports"),
                                            ({"view": "approvals"}, "Autopilot Agents")])
def test_link_lands_on_the_requested_page(dbfile, params, heading):
    _workspace(dbfile)
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in params.items():
        at.query_params[k] = v
    at.run()
    assert not at.exception, [x.value for x in at.exception]
    assert f"<h1>{heading}</h1>" in _heads(at), _heads(at)[:400]


def test_plain_visit_with_a_workspace_lands_on_dashboard(dbfile):
    _workspace(dbfile)
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert "<h1>Dashboard</h1>" in _heads(at)


def test_bad_link_is_harmless(dbfile):
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["agent"] = "../../etc/passwd"
    at.query_params["tier"] = "scale"
    at.run()
    assert not at.exception, [x.value for x in at.exception]
    assert "Welcome to ARGOS" in _heads(at)


def test_password_gate_still_comes_first_and_keeps_the_link(dbfile, monkeypatch):
    monkeypatch.setenv("ARGOS_APP_PASSWORD", "s3cret")
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["agent"] = "report"
    at.run()
    assert not at.exception, [x.value for x in at.exception]
    assert "password protected" in _heads(at)
    assert not at.session_state["_deeplink_done"] if "_deeplink_done" in at.session_state else True   # not consumed behind the gate


# ---------------------------------------------------------------------------------------------------- theme contract
def test_theme_uses_the_website_palette_and_no_gradients():
    css = theme.CSS
    for token in ("#F8F7F4", "#EFEDE7", "#111111", "#2C63F2", "#FF8A1F", "#EF4459", "#14B788"):
        assert token in css
    assert "gradient" not in css.lower() and "glow" not in css.lower()


def test_motion_is_gated_on_reduced_motion_preference():
    css = theme.CSS
    assert "prefers-reduced-motion: no-preference" in css and "prefers-reduced-motion: reduce" in css
    outside = css.split("@media (prefers-reduced-motion: no-preference)")[0]
    assert "transition:" not in outside.replace("transition-duration", "")      # no transition is declared outside the motion-safe block


def test_streamlit_config_matches_cream_canvas():
    import tomllib
    cfg = tomllib.loads((Path(__file__).resolve().parents[1] / ".streamlit" / "config.toml").read_text())
    t = cfg["theme"]
    assert t["base"] == "light" and t["backgroundColor"].upper() == "#F8F7F4" and t["textColor"].upper() == "#111111"
