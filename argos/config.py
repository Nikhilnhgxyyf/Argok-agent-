"""Runtime configuration. Everything comes from environment variables (optionally a .env file).

No secret is ever hard-coded. API keys are read here once and passed to providers; they are
never written to the database, logs, or UI.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

try:  # python-dotenv is optional at runtime
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent

APP_NAME = "ARGOS"
APP_TAGLINE = "AI Search & GEO Intelligence"
APP_VERSION = "1.0.0"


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


def load_settings(env: Optional[Mapping[str, str]] = None, *, load_env_file: bool = True) -> Settings:
    if env is None:
        if load_env_file and load_dotenv is not None:
            load_dotenv(PROJECT_ROOT / ".env", override=False)
        env = os.environ
    db = str(env.get("ARGOS_DATABASE_URL", "")).strip()
    if not db:
        db = f"sqlite:///{PROJECT_ROOT / 'data' / 'argos.db'}"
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
    )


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
