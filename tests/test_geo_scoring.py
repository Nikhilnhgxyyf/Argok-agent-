"""GEO metric maths. Expected values are hand-calculated from the scenario below, independent of the implementation.

Scenario (10 responses, 5 prompts x 2 samples, all citation-capable). Target = entity 1, competitor = entity 2.
 idx  T:mentioned rec cited rank | C:mentioned rank
  0     Y  Y  Y  1              | Y 2
  1     Y  N  N  2              | Y 1
  2     Y  Y  N  1              | N
  3     N  N  N  -              | Y 1
  4     N  N  N  -              | Y 1 (recommended)
  5     Y  N  Y  2              | N
  6     Y  Y  N  1              | N
  7     N  N  N  -              | Y 1
  8     Y  N  N  3              | N
  9     N  N  N  -              | Y 1 (recommended)  [3 and 4 recommended competitor]
Target: mention 6/10, rec 3/10, cite 2/10, prominence mean(1,.5,1,0,0,.5,1,0,1/3,0)=0.43333
Default weights .40/.30/.15/.15 -> 100*(.24+.09+.03+.065)=42.5
"""
import random

import pytest

from argos.database.engine import make_engine
from argos.database.repository import Repository, iso
from argos.engines import geo_scoring as g
from argos.engines.geo_scoring import MentionFact as F
from argos.engines.geo_scoring import ResponseRecord as R
from argos.methodology import methodology_version
from argos.models import Quality

T, C = 1, 2
TARGET_ROWS = [  # mentioned, rec, cited, rank
    (1, 1, 1, 1), (1, 0, 0, 2), (1, 1, 0, 1), (0, 0, 0, None), (0, 0, 0, None),
    (1, 0, 1, 2), (1, 1, 0, 1), (0, 0, 0, None), (1, 0, 0, 3), (0, 0, 0, None)]
COMP_ROWS = [(1, 0, 0, 2), (1, 0, 0, 1), (0, 0, 0, None), (1, 0, 0, 1), (1, 1, 0, 1), (0, 0, 0, None), (0, 0, 0, None),
             (1, 0, 0, 1), (0, 0, 0, None), (1, 1, 0, 1)]


def rec(i, *, cap=True, provider="gemini", model="g1", with_comp=True, label=None):
    t = TARGET_ROWS[i]
    facts = {T: F(bool(t[0]), bool(t[1]), bool(t[2]) if cap else None, t[3])}
    if with_comp:
        c = COMP_ROWS[i]
        facts[C] = F(bool(c[0]), bool(c[1]), False if cap else None, c[3])
    return R(i, f"p{i // 2}", provider, model, label or f"{provider} ({model})", cap, facts)


def scenario(**kw):
    return [rec(i, **kw) for i in range(10)]


def score(records=None, **kw):
    return g.geo_score(records or scenario(), T, kw.pop("tracked", [T, C]), **kw)


# ------------------------------------------------------------------ rates
def test_entity_rates_hand_values():
    r = g.entity_rates(scenario(), T)
    assert r["mention_rate"].value == pytest.approx(0.6) and (r["mention_rate"].successes, r["mention_rate"].n) == (6, 10)
    assert r["recommendation_rate"].value == pytest.approx(0.3)
    assert r["citation_rate"].value == pytest.approx(0.2) and r["citation_rate"].n == 10
    assert r["prominence"].value == pytest.approx((1 + .5 + 1 + .5 + 1 + 1 / 3) / 6)       # conditional on being mentioned
    assert r["prominence"].n == 6 and r["prominence"].quality is Quality.ESTIMATED
    assert r["mention_rate"].quality is Quality.MEASURED and r["mention_rate"].ci_method == "wilson-95"


def test_competitor_rates():
    r = g.entity_rates(scenario(), C)
    assert r["mention_rate"].value == pytest.approx(0.6) and r["recommendation_rate"].value == pytest.approx(0.2)


# ------------------------------------------------------------------ the score
def test_geo_score_hand_value_and_components():
    s = score()
    assert s.metric.value == pytest.approx(42.5)
    assert s.components_used == ["mention", "recommendation", "citation", "prominence"]
    assert s.components["mention"]["mean"] == pytest.approx(0.6)
    assert s.components["prominence"]["mean"] == pytest.approx(0.43333333)        # overall (non-mentions count 0)
    assert sum(c["contribution"] for c in s.components.values()) == pytest.approx(42.5)
    assert s.version == "geo-v1" and s.metric.quality is Quality.ESTIMATED and s.metric.unit == "index"
    assert s.metric.ci_low <= s.metric.value <= s.metric.ci_high and 0 <= s.metric.ci_low and s.metric.ci_high <= 100


def test_unavailable_citation_is_dropped_and_weights_renormalised_not_zeroed():
    s = score(scenario(cap=False))
    assert "citation" not in s.components_used
    assert s.metric.value == pytest.approx(100 * (.4 * .6 + .3 * .3 + .15 * (1.3 / 3)) / .85)     # = 46.4706
    assert s.metric.value > 42.5 - 1e-9                       # NOT treated as a zero citation rate
    assert "Unavailable and excluded: citation" in s.metric.note
    assert s.components["citation"]["available"] is False
    assert g.entity_rates(scenario(cap=False), T)["citation_rate"].value is None


def test_no_competitors_means_prominence_is_unavailable():
    s = score(scenario(with_comp=False), tracked=[T])
    assert "prominence" not in s.components_used
    assert s.metric.value == pytest.approx(100 * (.24 + .09 + .03) / .85)


def test_custom_weights_and_versioning():
    s = score(weights={"mention": 1, "recommendation": 0, "citation": 0, "prominence": 0})
    assert s.metric.value == pytest.approx(60.0)
    assert s.version.startswith("geo-v1+") and s.version != "geo-v1"
    assert score(weights={"mention": .4, "recommendation": .3, "citation": .15, "prominence": .15}).version == "geo-v1"
    assert score(weights={"mention": 4, "recommendation": 3, "citation": 1.5, "prominence": 1.5}).metric.value == pytest.approx(42.5)  # scale invariant
    assert methodology_version({"mention": 1, "recommendation": 0, "citation": 0, "prominence": 0}) == s.version


def test_weights_validation_errors_propagate():
    from argos.methodology import WeightError
    for bad in ({"mention": 1}, {"mention": -1, "recommendation": 1, "citation": 1, "prominence": 1},
                {"mention": 0, "recommendation": 0, "citation": 0, "prominence": 0},
                {"mention": float("nan"), "recommendation": 1, "citation": 1, "prominence": 1}):
        with pytest.raises(WeightError):
            score(weights=bad)


def test_extremes_zero_and_perfect():
    absent = [R(i, f"p{i}", "g", "m", "g", True, {T: F(False, False, False, None), C: F(True, False, False, 1)}) for i in range(6)]
    assert score(absent).metric.value == 0.0
    perfect = [R(i, f"p{i}", "g", "m", "g", True, {T: F(True, True, True, 1), C: F(False, False, False, None)}) for i in range(6)]
    assert score(perfect).metric.value == pytest.approx(100.0)


def test_no_data_is_na_not_zero():
    s = g.geo_score([], T, [T, C])
    assert s.metric.value is None and s.metric.quality is Quality.UNAVAILABLE and s.metric.display() == "N/A"


def test_score_ci_deterministic_and_needs_two_prompts():
    a, b = score(), score()
    assert (a.metric.ci_low, a.metric.ci_high) == (b.metric.ci_low, b.metric.ci_high)
    one_prompt = [R(i, "same", "g", "m", "g", True, {T: F(i % 2 == 0, False, False, 1), C: F(False, False, False, None)}) for i in range(8)]
    s = score(one_prompt)
    assert s.metric.value is not None and s.metric.ci_low is None and "Interval unavailable" in s.metric.note


def test_low_sample_is_flagged():
    s = score(scenario()[:4])
    assert "Low sample" in s.metric.note
    assert "Low sample" not in score().metric.note


def test_score_properties_on_random_data():
    rng = random.Random(7)
    for _ in range(60):
        n = rng.randint(1, 25)
        recs = []
        for i in range(n):
            m = rng.random() < .5
            recs.append(R(i, f"p{rng.randint(0, 5)}", "g", "m", "g", rng.random() < .8,
                          {T: F(m, m and rng.random() < .5, rng.random() < .3, rng.randint(1, 3) if m else None),
                           C: F(rng.random() < .5, False, False, rng.randint(1, 3))}))
        base = score(recs).metric.value
        assert 0 <= base <= 100
        # monotonicity: upgrading one mentioned-but-not-recommended response to recommended cannot lower the score
        for j, r in enumerate(recs):
            f = r.facts[T]
            if f.mentioned and not f.recommended:
                up = list(recs)
                up[j] = R(r.response_id, r.prompt_key, r.provider, r.model, r.platform_label, r.citation_capable,
                          {**r.facts, T: F(True, True, f.cited, f.rank)})
                assert score(up).metric.value >= base - 1e-9
                break


# ------------------------------------------------------------------ missing data / eligibility
def test_entities_not_analysed_are_excluded_from_denominator_not_counted_as_zero():
    recs = scenario()
    for r in recs[5:]:                                    # competitor was added later: no facts for last 5 responses
        del r.facts[C]
    m = g.entity_rates(recs, C)["mention_rate"]
    assert m.n == 5 and m.successes == 4                  # competitor mentioned in idx 0,1,3,4 of the first five


def test_score_target_denominator_ignores_responses_without_target_facts():
    recs = scenario() + [R(99, "px", "gemini", "g1", "g", True, {})]          # response with no analysis at all
    assert score(recs).metric.n == 10 and score(recs).metric.value == pytest.approx(42.5)


def test_never_mentioned_is_a_real_zero_with_na_prominence():
    recs = [R(i, f"p{i}", "g", "m", "g", True, {T: F(False, False, False, None), C: F(True, False, False, 1)}) for i in range(5)]
    r = g.entity_rates(recs, T)
    assert r["mention_rate"].value == 0.0 and r["mention_rate"].display() == "0.0%"
    assert r["prominence"].value is None and r["prominence"].display() == "N/A"


def test_citation_na_without_domain():
    r = g.entity_rates(scenario(), T, has_domain=False)
    assert r["citation_rate"].value is None and "domain" in r["citation_rate"].note


def test_mixed_capability_citation_denominator_uses_capable_only():
    recs = scenario()
    for r in recs[:4]:
        r.citation_capable = False
        r.facts[T] = F(r.facts[T].mentioned, r.facts[T].recommended, None, r.facts[T].rank)
    c = g.entity_rates(recs, T)["citation_rate"]
    assert c.n == 6 and c.successes == 1              # only idx 5 (cited) among idx 4..9


# ------------------------------------------------------------------ share of voice
def test_share_of_voice_hand_values():
    sov = g.share_of_voice(scenario(), [T, C])
    assert sov[T].value == pytest.approx(0.5) and sov[C].value == pytest.approx(0.5) and sov[T].n == 12
    assert sov[T].value + sov[C].value == pytest.approx(1.0)
    rs = g.share_of_voice(scenario(), [T, C], basis="recommended")
    assert rs[T].value == pytest.approx(3 / 5) and rs[C].value == pytest.approx(2 / 5)
    with pytest.raises(ValueError):
        g.share_of_voice(scenario(), [T, C], basis="cited")


def test_share_of_voice_counts_responses_not_repeated_strings_and_na_when_nobody_mentioned():
    none = [R(i, f"p{i}", "g", "m", "g", True, {T: F(False), C: F(False)}) for i in range(4)]
    s = g.share_of_voice(none, [T, C])
    assert s[T].value is None and s[T].quality is Quality.UNAVAILABLE


def test_share_of_voice_uses_complete_cases_only():
    recs = scenario()
    for r in recs[5:]:
        del r.facts[C]
    sov = g.share_of_voice(recs, [T, C])
    # complete cases idx0..4: target mentioned 0,1,2 =3 ; comp 0,1,3,4 = 4
    assert (sov[T].successes, sov[C].successes, sov[T].n) == (3, 4, 7)


# ------------------------------------------------------------------ sentiment
def test_sentiment_requires_minimum_evidence_and_is_sentence_weighted():
    few = [R(0, "p", "g", "m", "g", True, {T: F(True, False, None, 1, 0.9, 4)})]
    assert g.sentiment_metric(few, T).value is None and "at least 5" in g.sentiment_metric(few, T).note
    enough = [R(0, "p0", "g", "m", "g", True, {T: F(True, False, None, 1, 0.5, 2)}),
              R(1, "p1", "g", "m", "g", True, {T: F(True, False, None, 1, -0.1, 4)})]
    s = g.sentiment_metric(enough, T)
    assert s.value == pytest.approx((0.5 * 2 + -0.1 * 4) / 6) and s.n == 6 and s.quality is Quality.ESTIMATED
    unmentioned = [R(0, "p0", "g", "m", "g", True, {T: F(False, False, None, None, None, 0)})]
    assert g.sentiment_metric(unmentioned, T).value is None


# ------------------------------------------------------------------ provider attribution
def test_scopes_are_per_provider_and_pooled_is_clearly_labelled():
    gem = [rec(i, provider="gemini", model="g1") for i in range(5)]
    oll = [rec(i + 5, provider="ollama", model="llama", cap=False) for i in range(5)]
    res = g.score_all_scopes(gem + oll, target_id=T, competitor_ids=[C], domains={T: "a.com", C: "b.com"}, measured_at="t")
    assert [(r.provider, r.model) for r in res] == [("gemini", "g1"), ("ollama", "llama"), ("pooled", "gemini:g1+ollama:llama")]
    gemini, ollama, pooled = res
    assert gemini.n_responses == 5 and ollama.n_responses == 5 and pooled.n_responses == 10
    assert gemini.target["citation_rate"].value is not None and ollama.target["citation_rate"].value is None   # ollama gives no sources
    assert pooled.label.startswith("Pooled: ") and "gemini (g1)" in pooled.label and "ollama (llama)" in pooled.label
    assert pooled.pooled_from == ["gemini (g1)", "ollama (llama)"] and gemini.pooled_from == []
    assert gemini.target["mention_rate"].provider == "gemini" and ollama.target["mention_rate"].model == "llama"


def test_single_provider_has_no_pooled_scope():
    res = g.score_all_scopes(scenario(), target_id=T, competitor_ids=[C], domains={T: "a.com"})
    assert len(res) == 1 and res[0].provider == "gemini"


def test_compute_scope_contents():
    s = g.compute_scope(scenario(), target_id=T, competitor_ids=[C], domains={T: "a.com", C: ""}, provider="gemini", model="g1", label="x")
    assert s.geo.metric.value == pytest.approx(42.5)
    assert s.competitors[C]["citation_rate"].value is None          # competitor without a domain
    assert s.sov[T].value == pytest.approx(.5) and s.target["sentiment"].value is None


# ------------------------------------------------------------------ conversion + persistence
def test_records_from_db_rows_filters_errors_and_keeps_provenance():
    responses = [dict(id=1, status="ok", prompt_id=7, prompt_text="q", provider="gemini", model="m", platform_label="Gemini (m)", citation_capable=1),
                 dict(id=2, status="error", prompt_id=7, prompt_text="q", provider="gemini", model="m", platform_label="Gemini (m)", citation_capable=1),
                 dict(id=3, status="ok", prompt_id=None, prompt_text="free text", provider="manual", model="chatgpt-web",
                      platform_label="ChatGPT web (user-provided)", citation_capable=0)]
    mentions = [dict(response_id=1, brand_id=T, mentioned=1, recommended=1, cited=0, rank=1, sentiment=0.2, sentiment_n=1),
                dict(response_id=3, brand_id=T, mentioned=0, recommended=0, cited=None, rank=None, sentiment=None, sentiment_n=0)]
    recs = g.records_from_db(responses, mentions)
    assert [r.response_id for r in recs] == [1, 3]
    assert recs[0].prompt_key == "7" and recs[1].prompt_key == "free text"
    assert recs[0].facts[T] == F(True, True, False, 1, 0.2, 1) and recs[1].facts[T].cited is None
    assert recs[1].platform_label == "ChatGPT web (user-provided)"      # manual imports keep the platform the user really tested


def test_scope_rows_are_storable_and_round_trip():
    res = g.compute_scope(scenario(), target_id=T, competitor_ids=[C], domains={T: "a.com", C: "b.com"}, provider="gemini", model="g1",
                          label="x", measured_at=iso())
    rows = g.scope_rows(res)
    engine = make_engine("sqlite://")
    repo = Repository(engine)
    pid = repo.create_project("W")
    run = repo.start_run(pid, "ai")
    repo.save_scores(pid, run, rows)
    stored = repo.list_scores(pid, metric_key="geo_score")[0]
    assert stored["value"] == pytest.approx(42.5) and stored["quality"] == "estimated" and stored["methodology_version"] == "geo-v1"
    assert stored["components"]["used"] == ["mention", "recommendation", "citation", "prominence"]
    m = repo.list_scores(pid, metric_key="mention_rate", scope="target")[0]
    assert (m["successes"], m["failures"], m["n"], m["ci_method"]) == (6, 4, 10, "wilson-95")
    assert repo.list_scores(pid, scope=f"competitor:{C}", metric_key="recommendation_rate")[0]["value"] == pytest.approx(0.2)
