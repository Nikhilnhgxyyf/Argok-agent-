"""AIGateway: the only way ARGOS calls an LLM. Adds, around any LLMProvider:

* a per-run request budget and a per-day cap (counted in the database, so it survives reruns and restarts),
* a process-wide sliding-window rate limiter,
* bounded retries with exponential backoff for transient errors only (never for auth/config/blocked),
* an optional DB-backed cache whose key includes provider, model, parameters, system and prompt,
* token / cost accounting (cost is None unless prices are configured).

The deterministic engines never import this module.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from ..database.repository import Repository
from .base import BUDGET, QUOTA, AIError, LLMProvider, LLMRequest, LLMResult
from .rate_limit import SlidingWindowLimiter

log = logging.getLogger("argos.ai")
_COUNT_LOCK = threading.Lock()


def cache_key(provider: str, model: str, req: LLMRequest) -> str:
    payload = json.dumps([provider, model, req.temperature, req.max_output_tokens, req.grounding, req.system, req.prompt],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


@dataclass
class GatewayResult:
    result: LLMResult
    source: str                 # 'live' | 'cache'
    attempts: int = 1


class RunBudget:
    """Per-run request budget (cache hits are free)."""

    def __init__(self, max_requests: int):
        self.max_requests = max(0, int(max_requests))
        self.used = 0

    @property
    def remaining(self) -> int:
        return max(0, self.max_requests - self.used)


class AIGateway:
    def __init__(self, provider: LLMProvider, repo: Repository, *, limiter: Optional[SlidingWindowLimiter] = None,
                 max_requests_per_day: int = 300, cache_ttl_hours: int = 24, max_retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 backoff_base_s: float = 2.0):
        self.provider, self.repo, self.limiter = provider, repo, limiter
        self.max_per_day, self.cache_ttl = max_requests_per_day, cache_ttl_hours
        self.max_retries, self._sleep, self._now, self.backoff = max_retries, sleep, now, backoff_base_s

    # ---------------------------------------------------------------- daily counter (persisted)
    def _day_key(self) -> str:
        return f"ai_calls:{self._now().strftime('%Y-%m-%d')}:{self.provider.name}"

    def calls_today(self) -> int:
        return int(self.repo.get_setting(self._day_key(), "0") or 0)

    def _count_call(self) -> None:
        with _COUNT_LOCK:
            self.repo.set_setting(self._day_key(), str(self.calls_today() + 1))

    def remaining_today(self) -> int:
        return max(0, self.max_per_day - self.calls_today())

    # ---------------------------------------------------------------- main entry
    def generate(self, req: LLMRequest, *, budget: Optional[RunBudget] = None, cache: str = "off") -> GatewayResult:
        """``cache``: 'off' (never read or write: measurement default), 'read' (reuse if present), 'readwrite' (reuse and store)."""
        if cache not in ("off", "read", "readwrite"):
            raise ValueError("cache must be 'off', 'read' or 'readwrite'")
        key = cache_key(self.provider.name, self.provider.model, req)
        if cache in ("read", "readwrite"):
            hit = self.repo.cache_get(key)
            if hit:
                return GatewayResult(LLMResult(text=hit["text"], provider=hit["provider"], model=hit["model"], tokens_in=hit["tokens_in"],
                                               tokens_out=hit["tokens_out"], sources=hit["sources"], citation_capable=bool(req.grounding),
                                               latency_ms=0, cost_usd=0.0), "cache", 0)
        if budget is not None and budget.remaining <= 0:
            raise AIError(BUDGET, f"Per-run request limit ({budget.max_requests}) reached")
        if self.remaining_today() <= 0:
            raise AIError(QUOTA, f"Daily request limit ({self.max_per_day}) for {self.provider.name} reached; resets tomorrow (UTC)")

        attempts = 0
        while True:
            attempts += 1
            if self.limiter:
                self.limiter.acquire()
            if budget is not None:
                budget.used += 1
            self._count_call()
            try:
                res = self.provider.generate(req)
                break
            except AIError as e:
                log.warning("AI call failed (%s, attempt %d): %s", e.kind, attempts, e)
                if not e.retryable or attempts > self.max_retries or self.remaining_today() <= 0 or (budget is not None and budget.remaining <= 0):
                    raise
                self._sleep(e.retry_after if e.retry_after else self.backoff * (2 ** (attempts - 1)))
        if cache == "readwrite":
            self.repo.cache_put(key, res.provider, res.model, res.text, res.sources, res.tokens_in, res.tokens_out, self.cache_ttl)
        return GatewayResult(res, "live", attempts)
