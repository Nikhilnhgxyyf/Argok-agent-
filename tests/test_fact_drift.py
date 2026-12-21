"""Fact Drift Engine: deterministic, evidence-based, never claims certainty."""
from argos.engines import fact_drift as fd

PRICE = {"id": 1, "key": "starter_price", "claim": "Acme Starter plan costs $29 per month", "expected": ["$29"], "outdated": ["$19"], "active": True}
FOUNDED = {"id": 2, "key": "founded", "claim": "Acme was founded in 2019", "expected": ["2019"], "outdated": [], "active": True}
HQ = {"id": 3, "key": "headquarters", "claim": "Acme is headquartered in Pune", "expected": ["Pune"], "outdated": ["Mumbai"], "active": True}


def check(fact, text):
    return fd.check_fact_against_text(fact, text)


def test_consistent_when_expected_value_in_topic_sentence():
    st, m, ev = check(PRICE, "The Acme Starter plan costs $29 per month.")
    assert st == fd.STATUS_OK and m == "$29" and "Starter plan" in ev


def test_stale_value_flagged_with_exact_sentence():
    st, m, ev = check(PRICE, "Acme is cheap. The Acme Starter plan costs $19 per month, billed yearly.")
    assert st == fd.STATUS_STALE and m == "$19" and ev.startswith("The Acme Starter plan")


def test_stale_does_not_match_longer_numbers():
    assert check(PRICE, "The Acme Starter plan costs $19.99 per month.")[0] != fd.STATUS_STALE
    assert check(PRICE, "The Acme Starter plan costs $190 per month.")[0] != fd.STATUS_STALE


def test_possible_conflict_for_different_currency_amount_is_heuristic_not_stale():
    st, m, _ = check(PRICE, "The Acme Starter plan costs $49 per month.")
    assert st == fd.STATUS_CONFLICT and "49" in m
    assert fd.STRENGTH[st] == "heuristic"


def test_currency_formatting_variants_match():
    assert check(PRICE, "Acme Starter plan costs $29.00 each month.")[0] == fd.STATUS_OK
    assert check({**PRICE, "expected": ["$1,000"], "outdated": []}, "The Acme Starter plan costs $1000 per month.")[0] == fd.STATUS_OK


def test_different_currency_is_not_compared():
    assert check(PRICE, "The Acme Starter plan costs €49 per month.")[0] == fd.STATUS_NONE


def test_unrelated_sentence_with_a_number_is_not_a_conflict():
    assert check(PRICE, "Acme has 500 customers and raised $5 million.")[0] == fd.STATUS_NONE


def test_year_conflict_and_ok():
    assert check(FOUNDED, "Acme was founded in 2015.")[0] == fd.STATUS_CONFLICT
    assert check(FOUNDED, "Acme was founded in 2019 in India.")[0] == fd.STATUS_OK


def test_non_numeric_expected_can_be_ok_or_stale_but_never_conflict():
    assert check(HQ, "Acme is headquartered in Pune.")[0] == fd.STATUS_OK
    assert check(HQ, "Acme is headquartered in Mumbai.")[0] == fd.STATUS_STALE
    assert check(HQ, "Acme is headquartered in Delhi.")[0] == fd.STATUS_NONE


def test_stale_not_flagged_when_expected_also_present():
    assert check(PRICE, "Acme Starter plan costs $29 per month, down from $19 last year? No: it was $19 before.")[0] == fd.STATUS_OK


def test_check_facts_report_counts_and_ordering_and_skips_errors():
    responses = [
        {"id": 1, "status": "ok", "text": "The Acme Starter plan costs $19 per month.", "prompt_text": "p1", "provider": "g", "model": "m", "platform_label": "G m"},
        {"id": 2, "status": "ok", "text": "The Acme Starter plan costs $29 per month.", "prompt_text": "p2", "provider": "g", "model": "m"},
        {"id": 3, "status": "error", "text": "The Acme Starter plan costs $19 per month."},
        {"id": 4, "status": "ok", "text": "   "},
    ]
    rep = fd.check_facts([PRICE, {**FOUNDED, "active": False}], responses)
    assert rep.checked_responses == 2 and rep.checked_facts == 1
    assert rep.counts[fd.STATUS_STALE] == 1 and rep.counts[fd.STATUS_OK] == 1
    assert [f.status for f in rep.findings] == [fd.STATUS_STALE, fd.STATUS_OK]
    assert rep.flagged[0].response_id == 1 and rep.flagged[0].severity == "high"
    assert "not whether it is wrong" in rep.note


def test_region_and_language_filter():
    in_fact = {**FOUNDED, "id": 9, "key": "x", "region": "IN", "language": "hi"}
    r = [{"id": 1, "status": "ok", "text": "Acme was founded in 2015."}]
    assert fd.check_facts([in_fact], r, region="US").checked_facts == 0
    assert fd.check_facts([in_fact], r, region="IN", language="hi").checked_facts == 1
    assert fd.check_facts([in_fact], r).checked_facts == 1          # no filter requested -> applies


def test_evidence_is_clipped():
    long = "The Acme Starter plan costs $19 " + "word " * 200 + "per month."
    st, _, ev = check(PRICE, long)
    f = fd.check_facts([PRICE], [{"id": 1, "status": "ok", "text": long}]).findings[0]
    assert st == fd.STATUS_STALE and len(f.evidence) <= fd.MAX_EVIDENCE_CHARS
