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
    assert t["base"] == "light" and t["backgroundColor"].upper() == "#F8F7F4" and t["textColor"].upper() == "#141418"
    # the same cream palette is declared for the phone's dark mode too, so the app never flips to Streamlit's dark palette
    for mode in ("light", "dark"):
        assert t[mode]["backgroundColor"].upper() == "#F8F7F4" and t[mode]["textColor"].upper() == "#141418"


# ---------------------------------------------------------------------------------------------------- contrast / fields / mobile
def _flat(css: str) -> str:
    return css.replace(" ", "").replace("\n", "")


def test_text_scale_is_forced_regardless_of_streamlits_own_palette():
    css = theme.CSS
    for hexv in ("#141418", "#4B5563", "#111827"):
        assert hexv in css
    flat = _flat(css)
    # labels / markdown / headings forced dark, helper text forced secondary, active nav item forced darkest
    assert 'label,label*,:is(h1,h2,h3,h4,h5,h6){color:var(--c-text)!important;}' in flat
    assert '[data-testid="stCaptionContainer"]' in css and "color:var(--c-text-2)!important" in flat
    assert "color:var(--c-active)!important" in flat and "color-scheme:light" in flat


def test_form_fields_are_light_studio_inputs():
    flat = _flat(theme.CSS)
    for hexv in ("#FFFFFF", "#D1D5DB", "#111827", "#6B7280"):
        assert hexv in theme.CSS
    assert '[data-testid="stTextInputRootElement"]' in theme.CSS and '[role="group"]' in theme.CSS      # current Streamlit field wrappers
    assert "border:1pxsolidvar(--c-field-border)!important" in flat and "background:var(--c-field-bg)!important" in flat
    assert "::placeholder" in theme.CSS and "var(--c-placeholder)" in flat
    assert "box-shadow:0003pxrgba(36,87,230,.25)" in flat                                                   # visible focus ring


def test_cards_keep_long_text_inside_and_nav_labels_are_not_cut():
    css = theme.CSS
    assert "overflow-wrap:anywhere" in css
    nav = css.split(".st-key-nav a[data-testid=\"stPageLink-NavLink\"] p{")[1].split("}")[0]
    assert "text-overflow" not in nav and "nowrap" not in nav


def test_compact_layout_rules_exist_for_phones_and_desktop_site_mode():
    flat = _flat(theme.CSS)
    assert "@media(max-width:1024px)" in flat and "@media(max-width:640px)" in flat
    assert '[data-testid="stFormSubmitButton"]' in theme.CSS and "width:100%!important" in flat
    assert "font-size:16px!important" in flat                                                              # no iOS zoom on focus


def test_app_collapses_sidebar_on_phones_and_charts_use_our_colours():
    root = Path(__file__).resolve().parents[1]
    assert 'initial_sidebar_state="auto"' in (root / "app.py").read_text()
    assert (root / "argos" / "views" / "dashboard.py").read_text().count("theme=None") == 3


def test_provider_readiness_shows_the_whole_reason(dbfile, monkeypatch):
    long_reason = "Ollama is not reachable at http://127.0.0.1:11434. Start it with `ollama serve` and pull a model first."
    from argos import app_context as ac
    from argos.views import common
    prov = type("P", (), {"available": False, "label": "Ollama (local)", "reason": long_reason})()
    seen = []
    monkeypatch.setattr(ac, "get_providers", lambda: {"ollama": prov})
    monkeypatch.setattr(common, "html_block", lambda h: seen.append(h))
    common.provider_chips()
    assert "ollama serve" in seen[0] and "pull a model first" in seen[0]
