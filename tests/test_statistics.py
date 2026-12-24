"""Independent mathematical checks. Expected values are either published reference values or are derived by a
different route (e.g. solving the Wilson quadratic with numpy) than the implementation uses."""
import math
import os
import subprocess
import sys

import numpy as np
import pytest

from argos.engines import statistics as st
from argos.models import Quality

Z = 1.959963984540054


# ------------------------------------------------------------------ Wilson
@pytest.mark.parametrize("s,n,lo,hi", [
    (0, 10, 0.0, 0.2775),        # published reference values (Wilson 1927 / standard tables)
    (10, 10, 0.7225, 1.0),
    (5, 10, 0.2366, 0.7634),
    (50, 100, 0.4038, 0.5962),
    (1, 20, 0.0089, 0.2361),
])
def test_wilson_reference_values(s, n, lo, hi):
    a, b = st.wilson_interval(s, n)
    assert a == pytest.approx(lo, abs=6e-4) and b == pytest.approx(hi, abs=6e-4)


@pytest.mark.parametrize("n", [1, 2, 7, 30, 250])
def test_wilson_matches_independent_quadratic_roots(n):
    """Wilson bounds are the roots of (n+z²)p² − (2s+z²)p + s²/n = 0."""
    for s in range(0, n + 1, max(1, n // 7)):
        roots = np.roots([n + Z * Z, -(2 * s + Z * Z), s * s / n])
        lo, hi = st.wilson_interval(s, n)
        assert lo == pytest.approx(max(0.0, min(roots.real)), abs=1e-9)
        assert hi == pytest.approx(min(1.0, max(roots.real)), abs=1e-9)


def test_wilson_properties_and_edge_cases():
    assert st.wilson_interval(0, 0) is None
    for n in (1, 5, 40):
        for s in range(n + 1):
            lo, hi = st.wilson_interval(s, n)
            assert 0.0 <= lo <= s / n <= hi <= 1.0
    # more data -> narrower interval
    w_small = st.wilson_interval(5, 10); w_big = st.wilson_interval(50, 100)
    assert (w_big[1] - w_big[0]) < (w_small[1] - w_small[0])
    for bad in ((-1, 5), (6, 5), (1, -1)):
        with pytest.raises(ValueError):
            st.wilson_interval(*bad)


# ------------------------------------------------------------------ rate metric
def test_rate_metric_values_and_provenance():
    m = st.rate_metric("mention_rate", "Mention rate", 3, 12, provider="gemini", model="x", measured_at="t")
    assert m.value == 0.25 and (m.successes, m.failures, m.n) == (3, 9, 12)
    assert m.quality is Quality.MEASURED and m.ci_method == "wilson-95" and m.provider == "gemini"
    assert m.display() == "25.0%"
    assert m.ci_low < 0.25 < m.ci_high


def test_rate_metric_with_no_data_is_na_not_zero():
    m = st.rate_metric("citation_rate", "Citation rate", 0, 0)
    assert m.value is None and m.quality is Quality.UNAVAILABLE and m.display() == "N/A" and m.display_ci() == ""
    z = st.rate_metric("mention_rate", "x", 0, 8)             # genuinely zero is a real measurement, not N/A
    assert z.value == 0.0 and z.available and z.display() == "0.0%" and z.ci_high > 0


# ------------------------------------------------------------------ Newcombe
def test_newcombe_published_example():
    # Newcombe (1998), Stat Med 17:873: 56/70 vs 48/80 -> difference 0.2, method 10 interval 0.0524 .. 0.3339
    d, lo, hi = st.newcombe_difference(56, 70, 48, 80)
    assert d == pytest.approx(0.2)
    assert lo == pytest.approx(0.0524, abs=1.5e-3) and hi == pytest.approx(0.3339, abs=1.5e-3)


def test_newcombe_matches_manual_formula():
    s1, n1, s2, n2 = 12, 40, 5, 35
    p1, p2 = s1 / n1, s2 / n2
    l1, u1 = st.wilson_interval(s1, n1); l2, u2 = st.wilson_interval(s2, n2)
    d, lo, hi = st.newcombe_difference(s1, n1, s2, n2)
    assert lo == pytest.approx(p1 - p2 - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2))
    assert hi == pytest.approx(p1 - p2 + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2))


def test_newcombe_identical_samples_straddle_zero_and_none_when_empty():
    d, lo, hi = st.newcombe_difference(5, 10, 5, 10)
    assert d == 0 and lo < 0 < hi and lo == pytest.approx(-hi)
    assert st.newcombe_difference(1, 0, 1, 5) is None and st.newcombe_difference(1, 5, 1, 0) is None


def test_change_between_only_claims_significant_moves():
    assert st.change_between((10, 100), (60, 100))["direction"] == "up"
    assert st.change_between((60, 100), (10, 100))["direction"] == "down"
    assert st.change_between((5, 10), (6, 10))["direction"] == "no_clear_change"        # small samples: don't over-claim
    assert st.change_between((0, 0), (6, 10))["direction"] == "insufficient_data"
    assert st.change_between((3, 10), (0, 0))["delta"] is None


# ------------------------------------------------------------------ bootstrap
def mean(xs):
    return sum(xs) / len(xs) if xs else None


def test_bootstrap_is_deterministic_and_seeded():
    data = [math.sin(i) * 10 + i for i in range(40)]          # continuous values so different seeds give different percentiles
    a = st.bootstrap_interval(data, mean)
    b = st.bootstrap_interval(data, mean)
    c = st.bootstrap_interval(data, mean, seed=7)
    assert a == b and a != c


def test_bootstrap_deterministic_across_processes_and_hash_seeds():
    code = ("from argos.engines import statistics as st;"
            "print(st.bootstrap_interval([0,1,1,0,1,0,0,1,1,1,0,1], lambda x: sum(x)/len(x)))")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=root, check=True,
                           env=dict(os.environ, PYTHONHASHSEED=s)).stdout for s in ("0", "99")}
    assert len(outs) == 1


def test_bootstrap_interval_covers_estimate_and_matches_theory_roughly():
    rng = np.random.default_rng(1)
    data = list((rng.random(200) < 0.3).astype(int))
    lo, hi = st.bootstrap_interval(data, mean, resamples=3000)
    p = sum(data) / 200
    assert lo < p < hi
    se = math.sqrt(p * (1 - p) / 200)
    assert (hi - lo) == pytest.approx(2 * 1.96 * se, rel=0.15)           # agrees with the normal-theory width


def test_cluster_bootstrap_is_wider_than_naive_when_samples_are_correlated():
    # 10 prompts x 5 samples; each prompt is all-or-nothing => strongly clustered
    items = [(pid, 1 if pid < 5 else 0) for pid in range(10) for _ in range(5)]
    naive = st.bootstrap_interval(items, lambda xs: mean([v for _, v in xs]))
    clustered = st.bootstrap_interval(items, lambda xs: mean([v for _, v in xs]), cluster_of=lambda x: x[0])
    assert (clustered[1] - clustered[0]) > 1.8 * (naive[1] - naive[0])


def test_bootstrap_degenerate_inputs():
    assert st.bootstrap_interval([], mean) is None
    assert st.bootstrap_interval([1], mean) is None                                 # one unit: no interval
    assert st.bootstrap_interval([(1, 1), (1, 0), (1, 1)], lambda xs: 0.5, cluster_of=lambda x: x[0]) is None   # one cluster
    assert st.bootstrap_interval([1, 2, 3], lambda xs: None) is None               # statistic undefined everywhere
    assert st.bootstrap_interval([1, 1, 1, 1], mean) == (1.0, 1.0)                  # zero variance -> degenerate but defined


# ------------------------------------------------------------------ agreement metrics
def test_precision_recall_f1_hand_values():
    y_true = [True] * 12 + [False] * 8
    y_pred = [True] * 8 + [False] * 4 + [True] * 2 + [False] * 6          # tp=8 fn=4 fp=2 tn=6
    r = st.precision_recall_f1(y_true, y_pred)
    assert (r["tp"], r["fn"], r["fp"], r["tn"]) == (8, 4, 2, 6)
    assert r["precision"] == pytest.approx(0.8) and r["recall"] == pytest.approx(2 / 3) and r["f1"] == pytest.approx(16 / 22)


def test_precision_recall_undefined_is_none():
    r = st.precision_recall_f1([False, False], [False, False])
    assert r["precision"] is None and r["recall"] is None and r["f1"] is None
    with pytest.raises(ValueError):
        st.precision_recall_f1([True], [True, False])


def test_cohens_kappa_textbook_example():
    # 50 items: both yes 20, A yes/B no 5, A no/B yes 10, both no 15 -> po=.7, pe=.5, kappa=.4
    a = [True] * 20 + [True] * 5 + [False] * 10 + [False] * 15
    b = [True] * 20 + [False] * 5 + [True] * 10 + [False] * 15
    assert st.cohens_kappa(a, b) == pytest.approx(0.4)
    assert st.cohens_kappa(a, a) == pytest.approx(1.0)
    assert st.cohens_kappa([], []) is None
    assert st.cohens_kappa([True, True], [True, True]) is None                     # pe == 1: undefined
    assert st.cohens_kappa([True, False], [False, True]) == pytest.approx(-1.0)
