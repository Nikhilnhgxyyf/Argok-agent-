"""Runtime configuration. Everything comes from environment variables (optionally a .env file).

No secret is ever hard-coded. API keys are read here once and passed to providers; they are
never written to the database, logs, or UI.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable, Mapping, Optional

try:  # python-dotenv is optional at runtime
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent

APP_NAME = "ARGOS"
APP_TAGLINE = "AI Search & GEO Intelligence"
APP_VERSION = "1.0.0"


def streamlit_secrets() -> dict[str, str]:
    """Top-level scalar entries of ``st.secrets`` as strings, or ``{}``.

    Never raises: outside Streamlit, or when no ``secrets.toml`` exists (the normal local case), the result is simply empty.
    Nested tables (e.g. ``[connections.x]``) are ignored on purpose; ARGOS only needs flat keys such as ``GEMINI_API_KEY``.
    """
    try:
        import streamlit as st

        sec = st.secrets
        out: dict[str, str] = {}
        for key in list(sec.keys()):
            val = sec[key]
            if isinstance(val, (str, int, float, bool)):
                out[str(key)] = str(val)
        return out
    except Exception:
        return {}


def get_secret(key: str, default: str = "") -> str:
    """One setting: environment variable first, then ``st.secrets``, then ``default``."""
    v = os.environ.get(key)
    if v is not None and v != "":
        return v
    return streamlit_secrets().get(key, default)


def normalize_database_url(url: str) -> str:
    """Make common hosted-database URLs work with SQLAlchemy.

    * ``postgres://`` / ``postgresql://``  ->  an explicit driver (psycopg 3 if installed, else psycopg2), because SQLAlchemy would
      otherwise guess psycopg2 and fail on hosts that only install psycopg 3.
    * ``libsql://host?authToken=...``  ->  ``sqlite+libsql://host?authToken=...&secure=true`` (needs the optional ``sqlalchemy-libsql``).
    Anything else is returned unchanged.
    """
    u = url.strip()
    low = u.lower()
    for prefix in ("postgres://", "postgresql://"):
        if low.startswith(prefix):
            rest = u[len(prefix):]
            driver = "psycopg"
            try:
                import psycopg  # noqa: F401
            except Exception:
                try:
                    import psycopg2  # noqa: F401
                    driver = "psycopg2"
                except Exception:
                    driver = "psycopg"
            return f"postgresql+{driver}://{rest}"
    if low.startswith("libsql://"):
        rest = u[len("libsql://"):]
        if "secure=" not in rest:
            rest += ("&" if "?" in rest else "?") + "secure=true"
        return f"sqlite+libsql://{rest}"
    return u


def describe_database(url: str) -> str:
    """Human-readable storage description with credentials removed (safe to show in the UI)."""
    try:
        from sqlalchemy.engine import make_url

        u = make_url(url)
    except Exception:
        return "unrecognised database URL"
    if u.get_backend_name() == "sqlite" and u.drivername in ("sqlite", "sqlite+pysqlite"):
        return "SQLite file: " + (u.database or ":memory:")
    host = f"{u.host or ''}{':' + str(u.port) if u.port else ''}"
    return f"{u.get_backend_name()} database at {host}/{u.database or ''}".rstrip("/")


def is_local_sqlite(url: str) -> bool:
    return url.startswith("sqlite:") or url.startswith("sqlite+pysqlite:")


def _int(env: Mapping[str, str], key: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(str(env.get(key, default)).strip())
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _float(env: Mapping[str, str], key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(str(env.get(key, default)).strip())
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _opt_float(env: Mapping[str, str], key: str) -> Optional[float]:
    raw = str(env.get(key, "")).strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if v >= 0 else None


def _bool(env: Mapping[str, str], key: str, default: bool = False) -> bool:
    raw = str(env.get(key, "")).strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


# --------------------------------------------------------------------------------------------- tiers & feature flags
# Plans are plain data: no billing, no licence server. ``ARGOS_TIER`` picks one; individual limits and flags can be
# overridden per deployment (see ``load_settings``). Plans only *gate* features; they never change scoring maths.
FEATURE_AUTOPILOT = "autopilot_agents"
FEATURE_FACT_DRIFT = "fact_drift"
FEATURE_CRAWL_TO_CITATION = "crawl_to_citation"
FEATURE_EXTRACTABILITY = "chunk_extractability"
FEATURE_SCORE_DROP_DIFF = "score_drop_diff"
FEATURE_REGIONAL_TAGS = "regional_tags"
FEATURE_PREPUBLISH = "prepublish_simulator"

ALL_FEATURES: tuple[str, ...] = (
    FEATURE_AUTOPILOT, FEATURE_FACT_DRIFT, FEATURE_CRAWL_TO_CITATION, FEATURE_EXTRACTABILITY,
    FEATURE_SCORE_DROP_DIFF, FEATURE_REGIONAL_TAGS, FEATURE_PREPUBLISH,
)
FEATURE_LABELS: dict[str, str] = {
    FEATURE_AUTOPILOT: "Autopilot Agents",
    FEATURE_FACT_DRIFT: "Fact Drift Detector",
    FEATURE_CRAWL_TO_CITATION: "Crawl-to-Citation Funnel",
    FEATURE_EXTRACTABILITY: "Chunk Extractability Scorer",
    FEATURE_SCORE_DROP_DIFF: "Score Drop Diff",
    FEATURE_REGIONAL_TAGS: "Regional & language tags",
    FEATURE_PREPUBLISH: "Pre-Publish Draft Simulator",
}

TIER_STARTER = "starter"
TIER_GROWTH = "growth"
TIER_SCALE = "scale"
DEFAULT_TIER = TIER_STARTER  # least privilege when ARGOS_TIER is unset or unrecognised


@dataclass(frozen=True)
class TierPlan:
    key: str
    number: int
    label: str
    max_workspaces: int
    max_competitors: int
    max_prompts: int
    max_agents: int                    # enabled agent schedules per workspace (0 = none)
    monthly_run_cap: int               # AI runs per calendar month (UTC), across all workspaces
    monthly_request_cap: int           # provider requests per calendar month, hard cap
    monthly_spend_cap_usd: float       # hard cap on *known* spend; unknown-cost requests still count against the request cap
    features: frozenset = frozenset()

    def has(self, feature: str) -> bool:
        return feature in self.features

    @property
    def title(self) -> str:
        return f"Tier {self.number} · {self.label}"


TIER_PLANS: dict[str, TierPlan] = {
    TIER_STARTER: TierPlan(
        TIER_STARTER, 1, "Starter", max_workspaces=1, max_competitors=3, max_prompts=25, max_agents=0,
        monthly_run_cap=30, monthly_request_cap=300, monthly_spend_cap_usd=2.0,
        features=frozenset({FEATURE_SCORE_DROP_DIFF, FEATURE_EXTRACTABILITY}),
    ),
    TIER_GROWTH: TierPlan(
        TIER_GROWTH, 2, "Growth", max_workspaces=5, max_competitors=10, max_prompts=60, max_agents=0,
        monthly_run_cap=150, monthly_request_cap=3000, monthly_spend_cap_usd=20.0,
        features=frozenset({FEATURE_SCORE_DROP_DIFF, FEATURE_EXTRACTABILITY, FEATURE_FACT_DRIFT,
                            FEATURE_CRAWL_TO_CITATION, FEATURE_REGIONAL_TAGS, FEATURE_PREPUBLISH}),
    ),
    TIER_SCALE: TierPlan(
        TIER_SCALE, 3, "Autopilot Agents", max_workspaces=25, max_competitors=15, max_prompts=100, max_agents=5,
        monthly_run_cap=600, monthly_request_cap=15000, monthly_spend_cap_usd=100.0,
        features=frozenset(ALL_FEATURES),
    ),
}
_TIER_ALIASES = {
    "1": TIER_STARTER, "tier1": TIER_STARTER, "tier 1": TIER_STARTER, "free": TIER_STARTER,
    "2": TIER_GROWTH, "tier2": TIER_GROWTH, "tier 2": TIER_GROWTH, "pro": TIER_GROWTH,
    "3": TIER_SCALE, "tier3": TIER_SCALE, "tier 3": TIER_SCALE, "autopilot": TIER_SCALE, "autopilot agents": TIER_SCALE,
}


def normalize_tier(value: object) -> str:
    """Map user input to a plan key; unknown or empty input -> ``DEFAULT_TIER`` (never raises)."""
    v = str(value or "").strip().lower()
    if v in TIER_PLANS:
        return v
    return _TIER_ALIASES.get(v, DEFAULT_TIER)


def plan_for(tier: object = DEFAULT_TIER, *, enable: Iterable[str] = (), disable: Iterable[str] = (),
             overrides: Optional[Mapping[str, float]] = None) -> TierPlan:
    """A plan with optional per-deployment feature and limit overrides. Unknown feature names are ignored.

    ``disable`` wins over ``enable``. ``overrides`` may set any numeric field (e.g. ``monthly_spend_cap_usd``).
    """
    plan = TIER_PLANS[normalize_tier(tier)]
    feats = set(plan.features) | {f for f in enable if f in ALL_FEATURES}
    feats -= set(disable)
    changes: dict[str, object] = {"features": frozenset(feats)}
    for k, v in (overrides or {}).items():
        if k in {"max_workspaces", "max_competitors", "max_prompts", "max_agents", "monthly_run_cap", "monthly_request_cap"}:
            changes[k] = max(0, int(v))
        elif k == "monthly_spend_cap_usd":
            changes[k] = max(0.0, float(v))
    return replace(plan, **changes)


def _csv(env: Mapping[str, str], key: str) -> tuple[str, ...]:
    return tuple(x.strip().lower() for x in str(env.get(key, "")).split(",") if x.strip())


class FeatureLocked(Exception):
    """Raised by ``require_feature`` when the active plan does not include a feature."""

    def __init__(self, feature: str, plan: TierPlan):
        self.feature = feature
        self.plan = plan
        super().__init__(f"{FEATURE_LABELS.get(feature, feature)} is not included in {plan.title}.")


def feature_enabled(settings: "Settings", feature: str) -> bool:
    return settings.plan.has(feature)


def require_feature(settings: "Settings", feature: str) -> None:
    if not settings.plan.has(feature):
        raise FeatureLocked(feature, settings.plan)


def minimum_tier_for(feature: str) -> Optional[TierPlan]:
    """The lowest plan that includes ``feature`` (for 'upgrade to ...' hints), or None if unknown."""
    for key in (TIER_STARTER, TIER_GROWTH, TIER_SCALE):
        if TIER_PLANS[key].has(feature):
            return TIER_PLANS[key]
    return None


@dataclass(frozen=True)
class Settings:
    # storage
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'data' / 'argos.db'}"

    # AI providers (all optional)
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-3.6-flash"
    gemini_rpm: int = 4  # free tier is very low; conservative default
    gemini_price_in_per_m: Optional[float] = None  # USD per 1M input tokens; None = unknown
    gemini_price_out_per_m: Optional[float] = None
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2"

    # AI request limits
    max_requests_per_run: int = 60
    max_requests_per_day: int = 300
    ai_timeout_s: float = 120.0
    cache_ttl_hours: int = 24

    # crawler
    crawl_max_pages: int = 50
    crawl_max_depth: int = 3
    crawl_delay_s: float = 1.0
    crawl_timeout_s: float = 15.0
    crawl_max_page_bytes: int = 2_000_000
    crawl_user_agent: str = "ARGOSBot/1.0 (+local SEO audit; respects robots.txt)"
    # Test hook only. Never expose in the UI. Disables the private-network block.
    allow_private_networks: bool = False

    log_level: str = "INFO"

    # SaaS tier / feature gating (see TIER_PLANS)
    plan: TierPlan = TIER_PLANS[DEFAULT_TIER]
    # When true the Settings -> Plan selector is hidden and ARGOS_TIER is final (use this once real billing decides the tier).
    lock_tier: bool = False

    @property
    def tier(self) -> str:
        return self.plan.key


def load_settings(env: Optional[Mapping[str, str]] = None, *, load_env_file: bool = True) -> Settings:
    if env is None:
        if load_env_file and load_dotenv is not None:
            load_dotenv(PROJECT_ROOT / ".env", override=False)
        # precedence: real environment variables / .env  >  st.secrets (Streamlit Cloud)  >  built-in defaults
        env = {**streamlit_secrets(), **{k: v for k, v in os.environ.items() if v != ""}}
    db = str(env.get("ARGOS_DATABASE_URL", "")).strip() or str(env.get("DATABASE_URL", "")).strip()
    if not db:
        db = f"sqlite:///{PROJECT_ROOT / 'data' / 'argos.db'}"
    db = normalize_database_url(db)
    return Settings(
        database_url=db,
        gemini_api_key=str(env.get("GEMINI_API_KEY", "")).strip(),
        gemini_model=str(env.get("GEMINI_MODEL", "gemini-3.6-flash")).strip() or "gemini-3.6-flash",
        gemini_rpm=_int(env, "GEMINI_RPM", 4, 1, 1000),
        gemini_price_in_per_m=_opt_float(env, "GEMINI_PRICE_IN_PER_M"),
        gemini_price_out_per_m=_opt_float(env, "GEMINI_PRICE_OUT_PER_M"),
        ollama_host=str(env.get("OLLAMA_HOST", "http://127.0.0.1:11434")).strip() or "http://127.0.0.1:11434",
        ollama_model=str(env.get("OLLAMA_MODEL", "llama3.2")).strip() or "llama3.2",
        max_requests_per_run=_int(env, "ARGOS_MAX_REQUESTS_PER_RUN", 60, 1, 2000),
        max_requests_per_day=_int(env, "ARGOS_MAX_REQUESTS_PER_DAY", 300, 1, 20000),
        ai_timeout_s=_float(env, "ARGOS_AI_TIMEOUT_S", 120.0, 5.0, 900.0),
        cache_ttl_hours=_int(env, "ARGOS_CACHE_TTL_HOURS", 24, 1, 24 * 30),
        crawl_max_pages=_int(env, "ARGOS_CRAWL_MAX_PAGES", 50, 1, 500),
        crawl_max_depth=_int(env, "ARGOS_CRAWL_MAX_DEPTH", 3, 0, 10),
        crawl_delay_s=_float(env, "ARGOS_CRAWL_DELAY_S", 1.0, 0.0, 30.0),
        crawl_timeout_s=_float(env, "ARGOS_CRAWL_TIMEOUT_S", 15.0, 2.0, 120.0),
        crawl_max_page_bytes=_int(env, "ARGOS_CRAWL_MAX_PAGE_BYTES", 2_000_000, 50_000, 20_000_000),
        crawl_user_agent=str(env.get("ARGOS_CRAWL_USER_AGENT", "")).strip()
        or "ARGOSBot/1.0 (+local SEO audit; respects robots.txt)",
        allow_private_networks=_bool(env, "ARGOS_ALLOW_PRIVATE_NETWORKS_FOR_TESTS", False),
        log_level=str(env.get("ARGOS_LOG_LEVEL", "INFO")).strip().upper() or "INFO",
        plan=_plan_from_env(env),
        lock_tier=_bool(env, "ARGOS_LOCK_TIER", False),
    )


def _plan_from_env(env: Mapping[str, str]) -> TierPlan:
    """``ARGOS_TIER`` plus optional ``ARGOS_FEATURES_ENABLE`` / ``ARGOS_FEATURES_DISABLE`` (comma lists) and ``ARGOS_<LIMIT>`` overrides."""
    overrides: dict[str, float] = {}
    for field_name, env_key in (
        ("max_workspaces", "ARGOS_MAX_WORKSPACES"), ("max_competitors", "ARGOS_MAX_COMPETITORS"),
        ("max_prompts", "ARGOS_MAX_PROMPTS"), ("max_agents", "ARGOS_MAX_AGENTS"),
        ("monthly_run_cap", "ARGOS_MONTHLY_RUN_CAP"), ("monthly_request_cap", "ARGOS_MONTHLY_REQUEST_CAP"),
    ):
        if str(env.get(env_key, "")).strip():
            overrides[field_name] = _int(env, env_key, 0, 0, 10_000_000)
    cap = _opt_float(env, "ARGOS_MONTHLY_SPEND_CAP_USD")
    if cap is not None:
        overrides["monthly_spend_cap_usd"] = cap
    return plan_for(env.get("ARGOS_TIER", ""), enable=_csv(env, "ARGOS_FEATURES_ENABLE"),
                    disable=_csv(env, "ARGOS_FEATURES_DISABLE"), overrides=overrides)


def resolve_plan(tier: object, env: Optional[Mapping[str, str]] = None) -> TierPlan:
    """The plan for ``tier`` with this deployment's env/secrets overrides applied (used by the demo tier selector)."""
    if env is None:
        env = {**streamlit_secrets(), **{k: v for k, v in os.environ.items() if v != ""}}
    return _plan_from_env({**env, "ARGOS_TIER": normalize_tier(tier)})


def configure_logging(level: str = "INFO") -> None:
    """Idempotent logging setup. Never logs secrets (they are not passed to loggers)."""
    root = logging.getLogger("argos")
    if root.handlers:
        root.setLevel(level)
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False
