"""Tier plans and feature flags (config only; no billing, no gating of scoring maths)."""
import pytest

from argos import config as C


def env(**kw):
    return C.load_settings({k: str(v) for k, v in kw.items()}, load_env_file=False)


def test_default_tier_is_least_privilege_and_has_expected_flags():
    s = env()
    assert s.tier == C.TIER_STARTER and s.plan.number == 1
    assert s.plan.has(C.FEATURE_SCORE_DROP_DIFF) and s.plan.has(C.FEATURE_EXTRACTABILITY)
    assert not s.plan.has(C.FEATURE_AUTOPILOT) and not s.plan.has(C.FEATURE_FACT_DRIFT)


@pytest.mark.parametrize("raw,key", [("growth", "growth"), ("Tier 2", "growth"), ("3", "scale"), ("autopilot", "scale"),
                                      ("SCALE", "scale"), ("nonsense", "starter"), ("", "starter")])
def test_tier_aliases_and_unknown_fall_back_safely(raw, key):
    assert env(ARGOS_TIER=raw).tier == key


def test_scale_is_autopilot_agents_with_every_feature():
    p = env(ARGOS_TIER="scale").plan
    assert p.label == "Autopilot Agents" and p.title == "Tier 3 · Autopilot Agents"
    assert set(p.features) == set(C.ALL_FEATURES)
    assert p.max_agents > 0


def test_tiers_are_monotonic():
    a, b, c = (C.TIER_PLANS[k] for k in (C.TIER_STARTER, C.TIER_GROWTH, C.TIER_SCALE))
    for f in ("max_workspaces", "max_competitors", "max_prompts", "monthly_run_cap", "monthly_request_cap", "monthly_spend_cap_usd"):
        assert getattr(a, f) <= getattr(b, f) <= getattr(c, f)
    assert a.features < b.features < c.features


def test_overrides_enable_disable_and_limits():
    s = env(ARGOS_TIER="starter", ARGOS_FEATURES_ENABLE="fact_drift, bogus", ARGOS_FEATURES_DISABLE="chunk_extractability",
            ARGOS_MONTHLY_SPEND_CAP_USD="7.5", ARGOS_MONTHLY_REQUEST_CAP="42", ARGOS_MAX_AGENTS="2")
    assert s.plan.has("fact_drift") and not s.plan.has("chunk_extractability") and "bogus" not in s.plan.features
    assert s.plan.monthly_spend_cap_usd == 7.5 and s.plan.monthly_request_cap == 42 and s.plan.max_agents == 2


def test_disable_wins_over_enable_and_negative_limits_clamp():
    p = C.plan_for("growth", enable=["autopilot_agents"], disable=["autopilot_agents"], overrides={"monthly_request_cap": -5})
    assert not p.has("autopilot_agents") and p.monthly_request_cap == 0


def test_require_feature_and_upgrade_hint():
    s = env()
    with pytest.raises(C.FeatureLocked) as e:
        C.require_feature(s, C.FEATURE_AUTOPILOT)
    assert "Autopilot Agents" in str(e.value)
    assert C.minimum_tier_for(C.FEATURE_AUTOPILOT).key == "scale"
    assert C.minimum_tier_for(C.FEATURE_FACT_DRIFT).key == "growth"
    assert C.minimum_tier_for("nope") is None
    C.require_feature(env(ARGOS_TIER="scale"), C.FEATURE_AUTOPILOT)


def test_tier_read_from_streamlit_secrets_and_secrets_stay_intact(monkeypatch):
    monkeypatch.delenv("ARGOS_TIER", raising=False)
    monkeypatch.setattr(C, "streamlit_secrets", lambda: {"ARGOS_TIER": "growth", "GEMINI_API_KEY": "sekret-xyz-123", "DATABASE_URL": "postgres://u:p@h/db"})
    s = C.load_settings(load_env_file=False)
    assert s.tier == "growth" and s.gemini_api_key == "sekret-xyz-123" and s.database_url.startswith("postgresql+")
    assert "sekret-xyz-123" not in repr(s)  # the key stays out of repr
