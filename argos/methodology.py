"""Versioned scoring methodology.

The weights below are **conventions, not findings**. Nothing in ARGOS claims they are
scientifically validated. They are configurable, versioned (a fingerprint of the weights is
stored with every score), and the detectors that feed them can be validated against human
labels (see ``services/validation.py``).

See docs/METHODOLOGY.md for the mathematical definition of each metric.
"""
from __future__ import annotations

import hashlib
import json
from typing import Mapping

METHODOLOGY_ID = "geo-v1"

# GEO Visibility Score components. Weights are *incremental credits*: a response that mentions
# the brand earns the mention credit; if it also recommends the brand it earns an additional
# recommendation credit; and so on. Recommended responses are a subset of mentioned ones by
# construction, so this is a tiered credit, not double counting.
DEFAULT_WEIGHTS: dict[str, float] = {
    "mention": 0.40,
    "recommendation": 0.30,
    "citation": 0.15,
    "prominence": 0.15,
}
WEIGHT_KEYS = tuple(DEFAULT_WEIGHTS)

# Minimum number of brand-mentioning sentences before a sentiment estimate is shown.
MIN_SENTIMENT_EVIDENCE = 5

# Minimum successful responses before a headline score is displayed without a caution.
MIN_RESPONSES_FOR_CONFIDENCE = 10

BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20240611
CONFIDENCE_Z = 1.959963984540054  # 95%


class WeightError(ValueError):
    pass


def normalize_weights(weights: Mapping[str, float]) -> dict[str, float]:
    """Validate and normalise weights to sum to 1. Unknown/missing keys are errors."""
    if set(weights) != set(WEIGHT_KEYS):
        raise WeightError(f"Weights must define exactly: {', '.join(WEIGHT_KEYS)}")
    out = {}
    for k in WEIGHT_KEYS:
        try:
            v = float(weights[k])
        except (TypeError, ValueError) as e:
            raise WeightError(f"Weight '{k}' is not a number") from e
        if v != v or v < 0 or v == float("inf"):
            raise WeightError(f"Weight '{k}' must be a finite number >= 0")
        out[k] = v
    total = sum(out.values())
    if total <= 0:
        raise WeightError("At least one weight must be > 0")
    return {k: v / total for k, v in out.items()}


def weights_fingerprint(weights: Mapping[str, float]) -> str:
    norm = normalize_weights(weights)
    payload = json.dumps({k: round(norm[k], 6) for k in WEIGHT_KEYS}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:8]


def methodology_version(weights: Mapping[str, float] | None = None) -> str:
    """'geo-v1' for default weights, 'geo-v1+<fingerprint>' for customised ones."""
    if weights is None:
        return METHODOLOGY_ID
    norm = normalize_weights(weights)
    if all(abs(norm[k] - DEFAULT_WEIGHTS[k]) < 1e-9 for k in WEIGHT_KEYS):
        return METHODOLOGY_ID
    return f"{METHODOLOGY_ID}+{weights_fingerprint(weights)}"
