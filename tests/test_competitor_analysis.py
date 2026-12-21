import pytest

from argos.engines import competitor_analysis as ca
from argos.engines.geo_scoring import MentionFact as F
from argos.engines.geo_scoring import ResponseRecord as R
from argos.models import Quality

T, C1, C2 = 1, 2, 3


def item(i, prompt, t, c1=(0, 0), c2=(0, 0), text="", sources=(), cap=True, evidence=None):
    facts = {T: F(bool(t[0]), bool(t[1])), C1: F(bool(c1[0]), bool(c1[1])), C2: F(bool(c2[0]), bool(c2[1]))}
    rec = R(i, prompt, "gemini", "g", "Gemini (g)", cap, facts)
    return ca.AnalysedResponse(rec, text, prompt, list(sources), evidence or {})


def test_prompt_visibility_statuses_and_order():
    items = [
        item(1, "gap prompt", (0, 0), (1, 1)), item(2, "gap prompt", (0, 0), (1, 0)),
        item(3, "behind prompt", (1, 0), (1, 1)),
        item(4, "owned prompt", (1, 1)), item(5, "owned prompt", (1, 0)),
        item(6, "shared prompt", (1, 0)), item(7, "shared prompt", (0, 0)),
        item(8, "absent prompt", (0, 0)),
    ]
    rows = ca.prompt_visibility(items, T, [C1, C2])
    assert [(r.prompt, r.status) for r in rows] == [
        ("gap prompt", "gap"), ("behind prompt", "behind"), ("shared prompt", "shared"), ("absent prompt", "absent"), ("owned prompt", "owned")]
    gap = rows[0]
    assert (gap.n, gap.target_mentions, gap.competitor_mentions[C1], gap.competitor_recs[C1]) == (2, 0, 2, 1)


def test_prompt_visibility_ignores_responses_without_target_analysis():
    rec = R(1, "p", "g", "m", "g", True, {C1: F(True)})        # target never analysed for this response
    assert ca.prompt_visibility([ca.AnalysedResponse(rec, "", "p")], T, [C1]) == []


def test_competitor_evidence_only_where_target_absent_and_recommended_first():
    items = [
        item(1, "p1", (0, 0), (1, 0), evidence={C1: "Rival is okay."}),
        item(2, "p2", (0, 0), (1, 1), evidence={C1: "Rival is the best choice."}),
        item(3, "p3", (1, 0), (1, 1), evidence={C1: "Target present, so excluded."}),
        item(4, "p2", (0, 0), (1, 1), evidence={C1: "Rival is the best choice."}),             # duplicate sentence+prompt
        item(5, "p4", (0, 0), (0, 0), evidence={}),
    ]
    ev = ca.competitor_evidence(items, C1, T)
    assert [(e["prompt"], e["recommended"]) for e in ev] == [("p2", True), ("p1", False)]
    assert all("excluded" not in e["sentence"] for e in ev)
    assert ca.competitor_evidence(items, C1, T, limit=1)[0]["prompt"] == "p2"


def test_source_domains_counted_once_per_response_and_only_capable_providers():
    items = [
        item(1, "p", (0, 0), sources=[{"url": "https://www.a.com/1"}, {"url": "https://a.com/2"}, {"url": "https://b.org/x"}]),
        item(2, "p", (0, 0), sources=[{"url": "https://a.com/3"}]),
        item(3, "p", (0, 0), sources=[{"url": "https://c.net"}], cap=False),               # provider cannot cite: excluded
    ]
    rows = ca.source_domains(items)
    assert rows[0] == {"domain": "a.com", "responses": 2, "share": 1.0}
    assert {r["domain"] for r in rows} == {"a.com", "b.org"}
    assert ca.source_domains([item(1, "p", (0, 0), cap=False)]) == []


def test_source_gap_excludes_responses_citing_target_and_flags_competitors():
    items = [
        item(1, "p", (0, 0), sources=[{"url": "https://rival.io/a"}, {"url": "https://news.com/x"}]),
        item(2, "p", (0, 0), sources=[{"url": "https://rival.io/b"}]),
        item(3, "p", (1, 0), sources=[{"url": "https://docs.acme.com/q"}, {"url": "https://other.org"}]),   # cites target: excluded
        item(4, "p", (0, 0), sources=[{"url": "https://bad"}, {"url": "not a url"}, {"title": "x"}]),
    ]
    rows = ca.source_gap(items, "acme.com", {C1: "rival.io", C2: ""})
    assert rows[0] == {"domain": "rival.io", "responses": 2, "competitor_id": C1}
    assert {r["domain"] for r in rows} == {"rival.io", "news.com", "bad"}
    assert all(r["domain"] != "other.org" for r in rows)


def test_keyword_coverage_hand_values_and_na():
    items = [
        item(1, "p", (1, 0), text="Acme offers SSO and great pricing."),
        item(2, "p", (1, 0), text="Acme has an API."),
        item(3, "p", (0, 0), text="Rival has SSO and pricing"),                          # target not mentioned: not in denominator
        item(4, "p", (1, 0), text="Acme supports single sign-on."),
    ]
    sso, pricing, soc2 = ca.keyword_coverage(items, T, ["SSO", "pricing", "SOC 2"])
    assert (sso.successes, sso.n) == (1, 3) and sso.value == pytest.approx(1 / 3) and sso.quality is Quality.MEASURED
    assert pricing.successes == 1 and soc2.successes == 0 and soc2.value == 0.0 and soc2.available     # missing info is a real 0
    na = ca.keyword_coverage([item(1, "p", (0, 0), text="x")], T, ["SSO"])[0]
    assert na.value is None and na.display() == "N/A"
    assert ca.keyword_coverage(items, T, ["SS"])[0].successes == 0                       # no substring matches


def test_discover_entities_finds_list_items_and_bold_names_but_not_tracked_ones():
    t1 = "Top tools:\n1. **Zeta CRM** - fine\n2. Acme - ok\n- Rival Pro: good\n- Pricing: varies\n"
    t2 = "Consider **Zeta CRM** or Omega.\n- Omega Suite: new\n- The best option"
    t3 = "1. Zeta CRM\n"
    items = [item(i, "p", (0, 0), text=t) for i, t in enumerate([t1, t2, t3], 1)]
    rows = ca.discover_entities(items, ["Acme", "Rival"], min_responses=2)
    names = {r["name"]: r["responses"] for r in rows}
    assert names["Zeta CRM"] == 3 and "Acme" not in names and "Rival Pro" not in names
    assert "Pricing" not in names and "The best option" not in names
    assert all("verify" in r["note"] for r in rows)
    assert ca.discover_entities(items, ["Acme"], min_responses=4) == []


def test_analysed_from_db_joins_evidence_and_text():
    responses = [dict(id=1, text="Acme is good.", prompt_text="q", sources=[{"url": "https://a.com"}])]
    mentions = [dict(response_id=1, brand_id=T, evidence="Acme is good.")]
    rec = R(1, "q", "g", "m", "g", True, {T: F(True)})
    out = ca.analysed_from_db(responses, mentions, [rec, R(2, "q", "g", "m", "g", True, {})])
    assert len(out) == 1 and out[0].evidence == {T: "Acme is good."} and out[0].sources == [{"url": "https://a.com"}]
