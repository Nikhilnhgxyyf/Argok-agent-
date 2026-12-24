"""Process-wide wiring for the Streamlit app (settings, engine, repository, providers, gateway factory).

Everything user-visible is read back from SQLite, so a browser refresh, a Streamlit rerun or a full restart keeps the data.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Optional

import streamlit as st

from .ai.gateway import AIGateway
from .ai.providers import ProviderStatus, build_providers
from .ai.rate_limit import limiter_for
from .config import (FEATURE_AUTOPILOT, TIER_PLANS, Settings, TierPlan, configure_logging, load_settings, normalize_tier,
                     resolve_plan)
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
        if pid is not None:                 # the active workspace was deleted
            clear_workspace_state()
        raw = repo.get_setting("active_workspace")
        pid = int(raw) if raw and raw.isdigit() and int(raw) in projects else (min(projects) if projects else None)
        st.session_state[ACTIVE_KEY] = pid
    return pid


# Keys that are about the browser session, not about one workspace. Everything else is dropped when the workspace changes, so
# text typed (or results computed) for one brand can never be shown or saved under another. Keys starting "_" are also kept.
_SESSION_KEYS = frozenset({ACTIVE_KEY, "flash", "tier_pick"})
_GEN = "_ws_generation"


def wkey(name: str) -> str:
    """Key for a widget that belongs to one workspace. The browser keeps a widget's typed value for as long as its key stays
    the same, whatever the server forgets, so the key itself has to change when the workspace does."""
    gen = st.session_state.get(_GEN, 0)
    return f"{name}__{gen}" if gen else name


def clear_workspace_state() -> None:
    st.session_state[_GEN] = st.session_state.get(_GEN, 0) + 1
    for key in list(st.session_state.keys()):
        k = str(key)
        if k not in _SESSION_KEYS and not k.startswith(("_", "mnav_", "argos_intro")):
            del st.session_state[key]


def set_active_workspace(pid: int) -> None:
    previous = st.session_state.get(ACTIVE_KEY)
    if previous is not None and previous != pid:
        clear_workspace_state()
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


# ---------------------------------------------------------------------------------------------- tier / plan (demo selector)
TIER_KEY = "tier_override"
CAPS_KEY = "spend_caps"
_PLAN_TTL = 5.0


def tier_locked() -> bool:
    return get_context().settings.lock_tier


def plan() -> TierPlan:
    """The active plan: the Settings selector (stored in the database) unless ``ARGOS_LOCK_TIER`` is set, then ``ARGOS_TIER``.
    User-set monthly caps can only *lower* the plan's caps. Cached for a few seconds because every rerun asks."""
    ctx = get_context()
    now = time.monotonic()
    hit = getattr(ctx, "_plan_hit", None)
    if hit and now - hit[0] < _PLAN_TTL:
        return hit[1]
    base = ctx.settings.plan
    if not ctx.settings.lock_tier:
        raw = ctx.repo.get_setting(TIER_KEY)
        if raw in TIER_PLANS:
            base = resolve_plan(raw)
    caps = ctx.repo.get_json_setting(CAPS_KEY, None)
    if isinstance(caps, dict):
        ch = {}
        for field, key, cast in (("monthly_request_cap", "requests", int), ("monthly_run_cap", "runs", int), ("monthly_spend_cap_usd", "usd", float)):
            try:
                if key in caps and caps[key] is not None:
                    ch[field] = min(getattr(base, field), max(0, cast(caps[key])))
            except (TypeError, ValueError):
                continue
        if ch:
            base = replace(base, **ch)
    ctx._plan_hit = (now, base)
    return base


def set_tier(tier: str) -> None:
    if tier_locked():
        raise RuntimeError("The tier is locked by ARGOS_LOCK_TIER.")
    get_context().repo.set_setting(TIER_KEY, normalize_tier(tier))
    get_context()._plan_hit = None


def set_spend_caps(requests: Optional[int], runs: Optional[int], usd: Optional[float]) -> None:
    get_context().repo.set_json_setting(CAPS_KEY, {"requests": requests, "runs": runs, "usd": usd})
    get_context()._plan_hit = None


def feature(name: str) -> bool:
    return plan().has(name)


def effective_settings() -> Settings:
    """``Settings`` with the active plan applied (use for new tier-aware code; plain ``ctx.settings`` keeps the env plan)."""
    return replace(get_context().settings, plan=plan())


def workspace_service():
    from .services.workspace import WorkspaceService
    return WorkspaceService(get_context().repo, plan())


def agent_runner():
    """Runner wired to the active plan and the real executors. Lazy import keeps ``app_context`` light."""
    from .services.agent_exec import build_executors
    from .services.agents import AgentRunner
    ctx = get_context()
    s = effective_settings()
    return AgentRunner(ctx.repo, s, executors=build_executors(ctx.repo, s, make_gateway, get_providers, geo_weights))
