"""Provider abstraction. Every result is labelled with the provider/model that really produced it."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

# error kinds
CONFIG, AUTH, RATE_LIMIT, QUOTA, TIMEOUT, NETWORK, SERVER, BAD_RESPONSE, BLOCKED, BUDGET = (
    "config", "auth", "rate_limit", "quota", "timeout", "network", "server", "bad_response", "blocked", "budget")
RETRYABLE = {RATE_LIMIT, TIMEOUT, NETWORK, SERVER}


class AIError(Exception):
    def __init__(self, kind: str, message: str, *, retry_after: Optional[float] = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE


@dataclass(frozen=True)
class LLMRequest:
    prompt: str
    system: str = ""
    temperature: Optional[float] = None
    max_output_tokens: Optional[int] = 1024
    grounding: bool = False              # ask the provider to use its web-search tool (only if it supports sources)


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    latency_ms: Optional[int] = None
    sources: list[dict] = field(default_factory=list)    # [{"url", "title", "domain"?}]
    citation_capable: bool = False                         # True only if THIS call could return source links
    cost_usd: Optional[float] = None                       # None = unknown (never guessed)
    finish_reason: str = ""


class LLMProvider(ABC):
    name: str = ""
    model: str = ""
    supports_sources: bool = False

    @property
    def platform_label(self) -> str:
        return f"{self.name.capitalize()} ({self.model})"

    @abstractmethod
    def generate(self, req: LLMRequest) -> LLMResult: ...

    @abstractmethod
    def check_available(self) -> tuple[bool, str]:
        """(ok, human-readable reason). Must not spend quota."""


from ..security import source_host  # noqa: E402,F401  (re-exported; pure helper shared with the deterministic engines)
