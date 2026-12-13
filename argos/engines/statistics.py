"""Statistical primitives used by the GEO metrics. Pure, deterministic, dependency-light.

Definitions (all at 95% confidence, z = 1.959964):

* Wilson score interval for a binomial proportion p = s/n:
      centre = (p + z²/2n) / (1 + z²/n)
      half   = z·sqrt(p(1-p)/n + z²/4n²) / (1 + z²/n)
  Equivalent to the roots of (n+z²)p² − (2s+z²)p + s²/n = 0 (used as an independent check in tests).
* Newcombe hybrid-score interval (method 10) for a difference of two independent proportions.
* Percentile bootstrap with a fixed seed, optionally resampling *clusters* (e.g. all samples of one prompt)
  because repeated samples of the same prompt are not independent observations.
* Cohen's kappa, precision, recall and F1 for validating automatic detectors against human labels.

Nothing here guesses: when a quantity is undefined (n = 0, zero variance, empty denominator) the function
returns ``None`` and callers must render N/A.
"""
from __future__ import annotations

import math
from typing import Callable, Optional, Sequence, TypeVar

import numpy as np

from ..methodology import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, CONFIDENCE_Z
from ..models import Metric, Quality

T = TypeVar("T")


# --------------------------------------------------------------------------- binomial
def wilson_interval(successes: int, n: int, z: float = CONFIDENCE_Z) -> Optional[tuple[float, float]]:
    """Wilson score interval. ``None`` if n == 0. Raises ValueError on impossible counts."""
    if n < 0 or successes < 0 or successes > n:
        raise ValueError(f"invalid counts: successes={successes}, n={n}")
    if n == 0:
        return None
    p = successes / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    lo, hi = max(0.0, centre - half), min(1.0, centre + half)
    # at the boundaries the interval touches 0/1 exactly; remove floating-point dust
    if successes == 0:
        lo = 0.0
    if successes == n:
        hi = 1.0
    return lo, hi


def rate_metric(key: str, label: str, successes: int, n: int, *, measured_at: Optional[str] = None,
                provider: Optional[str] = None, model: Optional[str] = None, note: str = "",
                quality: Quality = Quality.MEASURED) -> Metric:
    """A binary rate as a Metric with Wilson CI. n == 0 -> value None (N/A), never 0."""
    if n <= 0:
        return Metric(key=key, label=label, value=None, quality=Quality.UNAVAILABLE, unit="rate", n=0,
                      measured_at=measured_at, provider=provider, model=model,
                      note=note or "No eligible responses, so this rate cannot be computed.")
    ci = wilson_interval(successes, n)
    assert ci is not None
    return Metric(key=key, label=label, value=successes / n, quality=quality, unit="rate", n=n, successes=successes,
                  failures=n - successes, ci_low=ci[0], ci_high=ci[1], ci_method="wilson-95", measured_at=measured_at,
                  provider=provider, model=model, note=note)


def newcombe_difference(s1: int, n1: int, s2: int, n2: int, z: float = CONFIDENCE_Z) -> Optional[tuple[float, float, float]]:
    """Difference p1 - p2 of two independent proportions with Newcombe's hybrid-score interval.

    Returns (difference, lower, upper) or None if either sample is empty.
    """
    if n1 <= 0 or n2 <= 0:
        return None
    p1, p2 = s1 / n1, s2 / n2
    l1, u1 = wilson_interval(s1, n1, z)  # type: ignore[misc]
    l2, u2 = wilson_interval(s2, n2, z)  # type: ignore[misc]
    d = p1 - p2
    lower = d - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    upper = d + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return d, max(-1.0, lower), min(1.0, upper)


def change_between(prev: tuple[int, int], cur: tuple[int, int]) -> dict:
    """Compare two binary-rate measurements (successes, n). Never claims a trend the data cannot support.

    ``direction`` is 'up'/'down' only if the 95% Newcombe interval of (cur - prev) excludes 0;
    otherwise 'no_clear_change'. 'insufficient_data' when either sample is empty.
    """
    r = newcombe_difference(cur[0], cur[1], prev[0], prev[1])
    if r is None:
        return {"direction": "insufficient_data", "delta": None, "ci_low": None, "ci_high": None}
    d, lo, hi = r
    direction = "up" if lo > 0 else "down" if hi < 0 else "no_clear_change"
    return {"direction": direction, "delta": d, "ci_low": lo, "ci_high": hi}


# --------------------------------------------------------------------------- bootstrap
def bootstrap_interval(
    items: Sequence[T], statistic: Callable[[Sequence[T]], Optional[float]], *,
    cluster_of: Optional[Callable[[T], object]] = None, resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED, confidence: float = 0.95, min_valid_fraction: float = 0.8,
) -> Optional[tuple[float, float]]:
    """Percentile bootstrap interval of ``statistic(items)``.

    * Deterministic: a fixed seed gives identical output on every run and machine (numpy PCG64).
    * With ``cluster_of`` the unit of resampling is the cluster (all items with the same key), which keeps
      repeated samples of one prompt together instead of treating them as independent evidence.
    * Replicates for which the statistic is undefined (``None``) are dropped; if fewer than
      ``min_valid_fraction`` of replicates are valid the interval is ``None`` (N/A).
    * Fewer than 2 resampling units -> ``None`` (an interval from one unit would be meaningless).
    """
    if not items:
        return None
    if cluster_of is None:
        units: list[list[T]] = [[x] for x in items]
    else:
        groups: dict[object, list[T]] = {}
        for x in items:
            groups.setdefault(cluster_of(x), []).append(x)
        units = list(groups.values())            # dict preserves insertion order -> deterministic
    k = len(units)
    if k < 2:
        return None
    rng = np.random.default_rng(seed)
    vals: list[float] = []
    for _ in range(resamples):
        idx = rng.integers(0, k, size=k)
        sample = [x for i in idx for x in units[int(i)]]
        v = statistic(sample)
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            vals.append(float(v))
    if len(vals) < min_valid_fraction * resamples:
        return None
    alpha = (1.0 - confidence) / 2.0
    lo, hi = np.percentile(np.asarray(vals), [100 * alpha, 100 * (1 - alpha)])
    return float(lo), float(hi)


# --------------------------------------------------------------------------- agreement metrics
def precision_recall_f1(y_true: Sequence[bool], y_pred: Sequence[bool]) -> dict[str, Optional[float]]:
    """Positive class = True. Undefined ratios are None, not 0."""
    if len(y_true) != len(y_pred):
        raise ValueError("length mismatch")
    tp = sum(1 for t, p in zip(y_true, y_pred) if t and p)
    fp = sum(1 for t, p in zip(y_true, y_pred) if not t and p)
    fn = sum(1 for t, p in zip(y_true, y_pred) if t and not p)
    tn = len(y_true) - tp - fp - fn
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else None
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": len(y_true), "precision": prec, "recall": rec, "f1": f1}


def cohens_kappa(a: Sequence[bool], b: Sequence[bool]) -> Optional[float]:
    """Cohen's kappa for two binary raters. None if undefined (no data, or expected agreement == 1)."""
    if len(a) != len(b):
        raise ValueError("length mismatch")
    n = len(a)
    if n == 0:
        return None
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    if abs(1 - pe) < 1e-12:
        return None
    return (po - pe) / (1 - pe)


def mean_or_none(xs: Sequence[float]) -> Optional[float]:
    return (sum(xs) / len(xs)) if xs else None
