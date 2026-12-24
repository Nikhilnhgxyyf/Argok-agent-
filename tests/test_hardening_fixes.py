"""Regression tests for the workspace-creation bug and the fixes made alongside it."""
import time

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from argos.components import auth
from argos.components.ui import e
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.engines import brand_detection as bd
from argos.engines import extractability, page_parser
from argos.services import backup
from argos.services.spend_guard import SpendGuard, manual_allowance, record_manual
from argos.config import resolve_plan


def _welcome():
    from argos.views.common import current_workspace
    current_workspace()


@pytest.fixture
def app_db(tmp_path, monkeypatch):
    path = tmp_path / "fix.db"
    monkeypatch.setenv("ARGOS_DATABASE_URL", f"sqlite:///{path}")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    st.cache_resource.clear()
    yield path
    st.cache_resource.clear()


def _repo(path):
    return Repository(make_engine(f"sqlite:///{path}"))


def test_name_alone_does_not_create_a_workspace(app_db):
    at = AppTest.from_function(_welcome, default_timeout=30).run()
    at.text_input(key="onboard_name").set_value("My shop")
    at.button[0].click().run()
    assert "brand name" in at.error[0].value
    assert _repo(app_db).list_projects() == []


def test_full_form_creates_workspace_with_brand(app_db):
    at = AppTest.from_function(_welcome, default_timeout=30).run()
    at.text_input(key="onboard_name").set_value("My shop")
    at.text_input(key="onboard_brand").set_value("Acme")
    at.text_input(key="onboard_domain").set_value("acme.com")
    at.button[0].click().run()
    repo = _repo(app_db)
    pid = repo.list_projects()[0]["id"]
    assert repo.list_brands(pid)[0]["name"] == "Acme"


def test_switching_workspace_drops_typed_values():
    def script():
        import streamlit as st
        from argos import app_context as ac
        if "active_workspace_id" not in st.session_state:
            st.session_state.update(active_workspace_id=1, aud_url="https://one.example/", imp_batch=[{"text": "a"}], _argos_authed=True)
        else:
            ac.clear_workspace_state()

    at = AppTest.from_function(script, default_timeout=30).run().run()
    assert "aud_url" not in at.session_state and "imp_batch" not in at.session_state
    assert at.session_state["_argos_authed"] is True and at.session_state["active_workspace_id"] == 1


def test_escaped_value_cannot_break_out_of_its_html_block():
    assert "\n" not in e("cell\n\n![x](https://evil.example/?q=1)")


def test_monthly_caps_apply_to_hand_started_runs(tmp_path):
    repo = _repo(tmp_path / "caps.db")
    guard = SpendGuard(repo, resolve_plan("starter"))
    assert manual_allowance(guard, 25) == (25, "")
    record_manual(guard, requests=guard.plan.monthly_request_cap - 5, provider="p", model="m")
    assert manual_allowance(guard, 25)[0] == 5
    record_manual(guard, requests=5, provider="p", model="m")
    allowed, why = manual_allowance(guard, 1)
    assert allowed == 0 and "request cap" in why


@pytest.mark.parametrize("text", ["a.-" * 40_000, "a." * 60_000])
def test_long_dotted_text_is_matched_quickly(text):
    brand = bd.Entity(1, "Acme", (), "acme.com", False, "target")
    start = time.perf_counter()
    bd.analyze_response(text, [brand], [], False)
    assert time.perf_counter() - start < 3
    assert bd.analyze_response("see www.acme.com today", [brand], [], False)[0].mentioned


@pytest.mark.parametrize("tag", ["p", "blockquote"])
def test_unclosed_tags_do_not_hang_the_scorer(tag):
    start = time.perf_counter()
    doc = extractability.parse_document("<html><body>" + f"<{tag}>word " * 20_000, "html")
    assert time.perf_counter() - start < 8
    assert sum(len(body.split()) for _, _, body in doc.blocks) <= 20_000 + 1


def test_list_item_paragraph_is_counted_once():
    doc = extractability.parse_document("<ul><li><p>one two</p></li></ul>", "html")
    assert " ".join(body for _, _, body in doc.blocks) == "one two"


def test_thousands_of_headings_are_reported_not_analysed():
    html = "<html><body>" + "<h2>word " * 5000
    rec, soup = page_parser.parse_html_page(url="https://a.com/", final_url="https://a.com/", status=200, headers={}, raw_html=html,
                                            depth=0, domain="a.com")
    issues = page_parser.run_vendor_checks(rec, soup, html, {}, "a.com")
    assert len(issues) == 1 and "headings" in issues[0]


def test_deeply_nested_backup_is_rejected_cleanly():
    with pytest.raises(backup.BackupError):
        backup.parse_json_backup(b"[" * 200_000 + b"]" * 200_000)


def test_password_lockout_is_shared_across_sessions():
    st.cache_resource.clear()
    assert not auth._locked_out()
    auth._failures().extend([time.monotonic()] * auth.MAX_FAILS)
    assert auth._locked_out()
    st.cache_resource.clear()
