import dataclasses

import pytest

from argos.config import Settings, load_settings


def load(env):
    return load_settings(env, load_env_file=False)


def test_defaults_need_no_secrets_or_paid_services():
    s = load({})
    assert s.gemini_api_key == "" and s.gemini_price_in_per_m is None and s.gemini_price_out_per_m is None
    assert s.allow_private_networks is False
    assert s.database_url.startswith("sqlite:///")


def test_env_overrides_and_secret_not_in_repr():
    s = load({"GEMINI_API_KEY": "sekret-123", "GEMINI_MODEL": "m", "OLLAMA_MODEL": "o", "ARGOS_CRAWL_MAX_PAGES": "10",
              "GEMINI_PRICE_IN_PER_M": "0.5", "ARGOS_DATABASE_URL": "sqlite:///x.db"})
    assert (s.gemini_model, s.ollama_model, s.crawl_max_pages, s.gemini_price_in_per_m) == ("m", "o", 10, 0.5)
    assert "sekret-123" not in repr(s) and "sekret-123" not in str(s)


@pytest.mark.parametrize("key,val", [("ARGOS_CRAWL_MAX_PAGES", "abc"), ("ARGOS_CRAWL_MAX_PAGES", "-5"), ("ARGOS_CRAWL_MAX_PAGES", "10000000"),
                                      ("ARGOS_CRAWL_DELAY_S", "nan"), ("GEMINI_RPM", "0")])
def test_invalid_or_out_of_range_values_fall_back_to_safe_values(key, val):
    s = load({key: val})
    d = Settings()
    assert getattr(s, {"ARGOS_CRAWL_MAX_PAGES": "crawl_max_pages", "ARGOS_CRAWL_DELAY_S": "crawl_delay_s", "GEMINI_RPM": "gemini_rpm"}[key]) is not None
    assert 1 <= s.crawl_max_pages <= 5000
    assert s.crawl_delay_s == s.crawl_delay_s and s.crawl_delay_s >= 0       # not NaN
    assert s.gemini_rpm >= 1
    assert d.crawl_max_pages == Settings().crawl_max_pages


def test_settings_are_immutable():
    with pytest.raises(dataclasses.FrozenInstanceError):
        load({}).crawl_max_pages = 1


def test_private_network_flag_is_opt_in_only():
    assert load({"ARGOS_ALLOW_PRIVATE_NETWORKS_FOR_TESTS": "1"}).allow_private_networks is True
    assert load({"ARGOS_ALLOW_PRIVATE_NETWORKS_FOR_TESTS": "0"}).allow_private_networks is False


# ---------------------------------------------------------------- st.secrets fallback / DATABASE_URL
import streamlit as st  # noqa: E402

from argos import config as C  # noqa: E402


@pytest.fixture
def fake_secrets(monkeypatch):
    """Present given dict as st.secrets (stands in for a secrets.toml, which Streamlit Cloud provides)."""
    def install(d):
        st.secrets._reset()
        monkeypatch.setattr(st.secrets, "_secrets", d, raising=False)
    yield install
    st.secrets._reset()


def clean_env(monkeypatch, *keys):
    for k in keys:
        monkeypatch.delenv(k, raising=False)


def test_no_secrets_file_does_not_crash_and_gives_defaults(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)                                    # no ./.streamlit/secrets.toml here
    st.secrets._reset()
    clean_env(monkeypatch, "GEMINI_API_KEY", "DATABASE_URL", "ARGOS_DATABASE_URL")
    assert C.streamlit_secrets() == {}
    s = C.load_settings(load_env_file=False)
    assert s.gemini_api_key == "" and s.database_url.startswith("sqlite:///")


def test_secrets_are_used_when_environment_is_unset(monkeypatch, fake_secrets):
    clean_env(monkeypatch, "GEMINI_API_KEY", "GEMINI_MODEL", "DATABASE_URL", "ARGOS_DATABASE_URL", "ARGOS_APP_PASSWORD")
    fake_secrets({"GEMINI_API_KEY": "key-from-secrets", "GEMINI_MODEL": "gemini-x", "GEMINI_RPM": 7, "ARGOS_APP_PASSWORD": "pw",
                  "connections": {"nested": {"a": 1}}})
    s = C.load_settings(load_env_file=False)
    assert (s.gemini_api_key, s.gemini_model, s.gemini_rpm) == ("key-from-secrets", "gemini-x", 7)
    assert C.get_secret("ARGOS_APP_PASSWORD") == "pw"
    assert "connections" not in C.streamlit_secrets()              # nested tables are ignored
    assert "key-from-secrets" not in repr(s)                       # still never shown


def test_environment_wins_over_secrets(monkeypatch, fake_secrets):
    fake_secrets({"GEMINI_API_KEY": "from-secrets", "GEMINI_MODEL": "secret-model"})
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    s = C.load_settings(load_env_file=False)
    assert s.gemini_api_key == "from-env" and s.gemini_model == "secret-model"
    assert C.get_secret("GEMINI_API_KEY") == "from-env"


def test_empty_env_var_falls_through_to_secrets(monkeypatch, fake_secrets):
    fake_secrets({"GEMINI_API_KEY": "from-secrets"})
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert C.load_settings(load_env_file=False).gemini_api_key == "from-secrets"


def test_explicit_env_mapping_ignores_secrets(fake_secrets):
    fake_secrets({"GEMINI_API_KEY": "from-secrets"})
    assert C.load_settings({}, load_env_file=False).gemini_api_key == ""     # explicit mapping = fully deterministic (tests)


def test_database_url_precedence_and_normalisation(monkeypatch, fake_secrets):
    fake_secrets({})
    pg = "postgres://user:pw@db.example.co:5432/postgres"
    assert C.load_settings({"DATABASE_URL": pg}).database_url.startswith("postgresql+psycopg")
    assert C.load_settings({"DATABASE_URL": pg, "ARGOS_DATABASE_URL": "sqlite:///x.db"}).database_url == "sqlite:///x.db"
    assert C.normalize_database_url("postgresql://u:p@h/db").split("://")[0] in ("postgresql+psycopg", "postgresql+psycopg2")
    assert C.normalize_database_url("sqlite:///a.db") == "sqlite:///a.db"
    assert C.normalize_database_url("libsql://my-db.turso.io?authToken=T") == "sqlite+libsql://my-db.turso.io?authToken=T&secure=true"
    fake_secrets({"DATABASE_URL": pg})
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ARGOS_DATABASE_URL", raising=False)
    assert C.load_settings(load_env_file=False).database_url.startswith("postgresql+")


def test_describe_database_never_shows_credentials():
    d = C.describe_database("postgresql+psycopg://user:SuperSecret@db.example.co:5432/postgres")
    assert "SuperSecret" not in d and "user" not in d and "db.example.co:5432/postgres" in d
    assert C.describe_database("sqlite:///data/argos.db") == "SQLite file: data/argos.db"
    assert C.is_local_sqlite("sqlite:///x") and not C.is_local_sqlite("sqlite+libsql://h") and not C.is_local_sqlite("postgresql://h")


def test_unreachable_database_error_never_leaks_the_password():
    from argos.database.engine import DatabaseUnavailable, make_engine
    with pytest.raises(DatabaseUnavailable) as ei:
        make_engine("postgresql+psycopg://user:SuperSecret@127.0.0.1:9/db?connect_timeout=2")
    assert "SuperSecret" not in str(ei.value) and "SuperSecret" not in repr(ei.value) and "Could not connect" in str(ei.value)
    assert ei.value.__cause__ is None and ei.value.__suppress_context__
