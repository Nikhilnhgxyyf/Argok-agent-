"""Thread-safe sliding-window rate limiter. A process-wide registry keeps one limiter per provider so Streamlit
reruns (which re-execute the script but not imported modules) cannot reset it."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable, Optional

from .base import RATE_LIMIT, AIError


class SlidingWindowLimiter:
    def __init__(self, max_calls: int, period_s: float = 60.0, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        if max_calls < 1 or period_s <= 0:
            raise ValueError("max_calls must be >= 1 and period_s > 0")
        self.max_calls, self.period_s = max_calls, period_s
        self._clock, self._sleep = clock, sleep
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def _reserve(self) -> float:
        """Return 0 and record a call, or the number of seconds to wait."""
        with self._lock:
            now = self._clock()
            while self._calls and now - self._calls[0] >= self.period_s:
                self._calls.popleft()
            if len(self._calls) < self.max_calls:
                self._calls.append(now)
                return 0.0
            return self.period_s - (now - self._calls[0])

    def acquire(self, max_wait_s: float = 120.0) -> float:
        """Block until a slot is free. Raises AIError(rate_limit) if that would exceed ``max_wait_s``. Returns seconds waited."""
        waited = 0.0
        while True:
            w = self._reserve()
            if w <= 0:
                return waited
            if waited + w > max_wait_s:
                raise AIError(RATE_LIMIT, f"Local rate limit ({self.max_calls}/{self.period_s:g}s) reached; not waiting {w:.0f}s more.")
            self._sleep(w)
            waited += w

    def in_window(self) -> int:
        with self._lock:
            now = self._clock()
            return sum(1 for c in self._calls if now - c < self.period_s)


_REGISTRY: dict[tuple[str, int], SlidingWindowLimiter] = {}
_REG_LOCK = threading.Lock()


def limiter_for(name: str, rpm: int) -> SlidingWindowLimiter:
    with _REG_LOCK:
        key = (name, rpm)
        if key not in _REGISTRY:
            _REGISTRY[key] = SlidingWindowLimiter(rpm, 60.0)
        return _REGISTRY[key]
