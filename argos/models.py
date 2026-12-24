"""Core value types shared across ARGOS.

The most important one is :class:`Metric`: every number shown in the UI carries its provenance
(measured / estimated / user-provided / unavailable), its sample size, and its uncertainty.
A metric that cannot be computed has ``value=None`` and renders as ``N/A``; it is never
replaced with a placeholder.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class Quality(str, Enum):
    MEASURED = "measured"          # directly observed (a counted event, a fetched header)
    ESTIMATED = "estimated"        # derived with a heuristic / unvalidated weights / lexicon
    USER_PROVIDED = "user_provided"  # typed or imported by the user
    UNAVAILABLE = "unavailable"    # cannot be obtained reliably: shown as N/A

    @property
    def label(self) -> str:
        return {
            "measured": "Measured",
            "estimated": "Estimated",
            "user_provided": "User-provided",
            "unavailable": "N/A",
        }[self.value]


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    value: Optional[float]                 # fraction in [0,1] for rates; 0-100 for indices
    quality: Quality = Quality.MEASURED
    unit: str = "rate"                     # "rate" (0-1, shown as %), "index" (0-100), "count", "ratio"
    n: int = 0                             # sample size (denominator)
    successes: Optional[int] = None
    failures: Optional[int] = None
    ci_low: Optional[float] = None
    ci_high: Optional[float] = None
    ci_method: str = ""
    measured_at: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    note: str = ""

    @property
    def available(self) -> bool:
        return self.value is not None and self.quality != Quality.UNAVAILABLE

    def display(self, digits: int = 1) -> str:
        if not self.available:
            return "N/A"
        v = float(self.value)  # type: ignore[arg-type]
        if self.unit == "rate":
            return f"{v * 100:.{digits}f}%"
        if self.unit == "index":
            return f"{v:.{digits}f}"
        if self.unit == "count":
            return f"{int(round(v))}"
        return f"{v:.{max(digits, 2)}f}"

    def display_ci(self, digits: int = 1) -> str:
        if not self.available or self.ci_low is None or self.ci_high is None:
            return ""
        lo, hi = self.ci_low, self.ci_high
        if self.unit == "rate":
            return f"{lo * 100:.{digits}f}-{hi * 100:.{digits}f}%"
        return f"{lo:.{digits}f}-{hi:.{digits}f}"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["quality"] = self.quality.value
        return d


def unavailable(key: str, label: str, note: str, *, unit: str = "rate", n: int = 0, measured_at: Optional[str] = None,
                provider: Optional[str] = None, model: Optional[str] = None) -> Metric:
    """A metric that could not be computed. It still records *when* that was determined and for which source."""
    return Metric(key=key, label=label, value=None, quality=Quality.UNAVAILABLE, unit=unit, n=n, note=note,
                  measured_at=measured_at, provider=provider, model=model)


@dataclass
class Issue:
    code: str
    severity: str          # "error" | "warning" | "info"
    message: str
    url: str = ""
    category: str = "technical"   # technical | content | ai_access | indexing | links | structured_data


SEVERITIES = ("error", "warning", "info")
SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}
