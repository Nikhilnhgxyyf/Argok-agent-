"""Password gate for hosted deployments (ARGOS_APP_PASSWORD)."""
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

APP = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGOS_DATABASE_URL", f"sqlite:///{tmp_path / 'a.db'}")
    st.cache_resource.clear()
    yield monkeypatch
    st.cache_resource.clear()


def text(at):
    return " ".join(m.value for m in at.markdown)


def test_gate_off_by_default(env):
    env.delenv("ARGOS_APP_PASSWORD", raising=False)
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception and "Welcome to ARGOS" in text(at)


def test_locked_until_correct_password(env):
    env.setenv("ARGOS_APP_PASSWORD", "s3cret-pass")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert "password protected" in text(at) and "Welcome to ARGOS" not in text(at)
    assert len(at.sidebar.button) == 0                                   # no navigation, no data behind the gate
    at.text_input[0].set_value("wrong")
    at.button[0].click().run()
    assert any("Wrong password" in e.value for e in at.error) and "Welcome to ARGOS" not in text(at)
    at.text_input[0].set_value("s3cret-pass")
    at.button[0].click().run()
    assert not at.exception and "Welcome to ARGOS" in text(at)


def test_password_never_rendered(env):
    env.setenv("ARGOS_APP_PASSWORD", "s3cret-pass")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert "s3cret-pass" not in text(at) and all("s3cret-pass" not in str(e.value) for e in at.text_input)
