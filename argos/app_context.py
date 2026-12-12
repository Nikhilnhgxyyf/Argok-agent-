"""Process-wide wiring for the Streamlit app (settings, engine, repository, providers, gateway factory).

Everything user-visible is read back from SQLite, so a browser refresh, a Streamlit rerun or a full restart keeps the data.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import streamlit as st

from .ai.gateway import AIGateway
from .ai.providers import ProviderStatus, build_providers
from .ai.rate_limit import limiter_for
from .config import Settings, configure_logging, load_settings
from .database.engine import make_engine
from .database.repository import Repository

ACTIVE_KEY = "active_workspace_id"
DEFAULT_WIDGETS = ["trend", "distribution", "models", "competitors", "issues", "history"]


@dataclass
class Context:
    settings: Settings
    repo: Repository


@st.cache_resource(show_spinner=False)
def get_context() -> Context:
    settings = load_settings()
    configure_logging(settings.log_level)
    return Context(settings, Repository(make_engine(settings.database_url)))


@st.cache_resource(ttl=45, show_spinner=False)
def _providers(fingerprint: str) -> dict[str, ProviderStatus]:
    return build_providers(get_context().settings)


def get_providers() -> dict[str, ProviderStatus]:
    s = get_context().settings
    # the fingerprint never contains the API key (only whether one is set)
    return _providers(f"{s.ollama_host}|{s.ollama_model}|{s.gemini_model}|{bool(s.gemini_api_key)}")


def refresh_providers() -> None:
    _providers.clear()


def make_gateway(provider_name: str) -> AIGateway:
    ctx = get_context()
    st_ = get_providers()[provider_name]
    if not st_.available or st_.provider is None:
        raise RuntimeError(st_.reason or f"{provider_name} is not available")
    rpm = ctx.settings.gemini_rpm if provider_name == "gemini" else 600
    return AIGateway(st_.provider, ctx.repo, limiter=limiter_for(provider_name, rpm), max_requests_per_day=ctx.settings.max_requests_per_day,
                     cache_ttl_hours=ctx.settings.cache_ttl_hours)


def active_workspace_id() -> Optional[int]:
    """Active workspace, remembered in session state and persisted in SQLite (survives reruns and restarts)."""
    repo = get_context().repo
    projects = {p["id"] for p in repo.list_projects()}
    pid = st.session_state.get(ACTIVE_KEY)
    if pid not in projects:
        raw = repo.get_setting("active_workspace")
        pid = int(raw) if raw and raw.isdigit() and int(raw) in projects else (min(projects) if projects else None)
        st.session_state[ACTIVE_KEY] = pid
    return pid


def set_active_workspace(pid: int) -> None:
    st.session_state[ACTIVE_KEY] = pid
    get_context().repo.set_setting("active_workspace", str(pid))


def dashboard_widgets() -> list[str]:
    raw = get_context().repo.get_json_setting("dashboard_widgets", None)
    return [w for w in DEFAULT_WIDGETS if w in raw] if isinstance(raw, list) else list(DEFAULT_WIDGETS)


def set_dashboard_widgets(widgets: list[str]) -> None:
    get_context().repo.set_json_setting("dashboard_widgets", [w for w in DEFAULT_WIDGETS if w in widgets])


def geo_weights() -> Optional[dict]:
    """User-configured GEO score weights (None = documented defaults, methodology 'geo-v1')."""
    raw = get_context().repo.get_json_setting("geo_weights", None)
    return raw if isinstance(raw, dict) and raw else None


def set_geo_weights(weights: Optional[dict]) -> None:
    repo = get_context().repo
    if weights is None:
        repo.set_json_setting("geo_weights", {})
    else:
        repo.set_json_setting("geo_weights", weights)
