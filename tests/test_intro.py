"""The ARGOS garden arrival animation: once per session, after the password gate, never in the way of the app."""
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from argos.components import intro, theme

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGOS_DATABASE_URL", f"sqlite:///{tmp_path / 'intro.db'}")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.delenv("ARGOS_APP_PASSWORD", raising=False)
    monkeypatch.setenv("ARGOS_INTRO", "1")
    st.cache_resource.clear()
    yield tmp_path
    st.cache_resource.clear()


def _videos(at):
    return at.get("video")


def _skip(at):
    return [b for b in at.button if b.key == "argos_intro_skip"]


def test_asset_is_a_small_mp4():
    data = intro.ASSET.read_bytes()
    assert data[4:8] == b"ftyp" and len(data) < 2_000_000


@pytest.mark.parametrize("value,expected", [("1", True), ("", True), ("0", False), ("off", False), ("False", False), ("no", False)])
def test_env_switch(monkeypatch, value, expected):
    monkeypatch.setenv("ARGOS_INTRO", value)
    assert intro.enabled() is expected


def test_plays_once_per_session_then_never_again(env):
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(_videos(at)) == 1 and len(_skip(at)) == 1
    at.run()                                            # any later click/rerun
    assert not _videos(at) and not _skip(at)


def test_skip_click_removes_it(env):
    at = AppTest.from_file(APP, default_timeout=60).run()
    _skip(at)[0].click().run()
    assert not at.exception and not _videos(at)


def test_can_be_switched_off(env, monkeypatch):
    monkeypatch.setenv("ARGOS_INTRO", "0")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception and not _videos(at)
    assert "Welcome to ARGOS" in " ".join(str(m.value) for m in at.markdown)      # the app is right there


def test_password_gate_comes_first(env, monkeypatch):
    monkeypatch.setenv("ARGOS_APP_PASSWORD", "s3cret")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception and not _videos(at)                                     # nothing before the password
    assert not at.session_state["_intro_done"] if "_intro_done" in at.session_state else True


def test_website_link_still_lands_on_the_requested_page_with_the_intro_on_top(env):
    from argos.database.engine import make_engine
    from argos.database.repository import Repository
    from argos.services.workspace import WorkspaceService
    repo = Repository(make_engine(f"sqlite:///{env / 'intro.db'}"))
    svc = WorkspaceService(repo)
    pid = svc.create_workspace("Link test")
    svc.set_target(pid, "Acme", "acme.com")
    repo.engine.dispose()
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["agent"] = "visibility"
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(_videos(at)) == 1                                                    # intro shown on the page the visitor landed on
    assert "<h1>AI Visibility</h1>" in " ".join(str(m.value) for m in at.markdown)  # and that page is the requested one


def test_css_layer_fades_itself_out_matches_the_clip_and_respects_reduced_motion():
    css = theme.CSS
    flat = css.replace(" ", "").replace("\n", "")
    assert ".st-key-argos_intro{position:fixed;inset:0;" in flat
    assert "#F9D4D6" in css                                                         # same pink as the video's own background
    assert "animation:argos-intro-out" in flat and "@keyframesargos-intro-out{toopacity:0;visibility:hidden;}" in flat.replace("{to{", "{to").replace(";}}", ";}")
    reduced = css.split("@media (prefers-reduced-motion: reduce){.st-key-argos_intro")[1].split("}")[0]
    assert "display:none" in reduced
