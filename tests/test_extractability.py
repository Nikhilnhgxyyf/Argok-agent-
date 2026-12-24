"""Chunk Extractability & Pre-Publish scorer: deterministic heuristics, honest about being a proxy."""
import json

import pytest

from argos.engines import extractability as ex

GOOD_HTML = """<html><head><title>Acme Newsletter Tool</title>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization","name":"Acme"}</script></head><body>
<h1>Acme Newsletter Tool</h1>
<p>Acme is a newsletter platform for small teams, founded in 2019 in Pune and used by 5,000 writers to send weekly email.</p>
<h2>What does Acme cost?</h2>
<p>The Acme Starter plan costs $29 per month and includes 5,000 subscribers, unlimited sends and the Acme template library for new publishers.</p>
<h2>Which integrations does Acme support?</h2>
<p>Acme integrates with Stripe, Zapier and Slack, so a team can connect payments, automations and alerts without writing code. Setup takes about ten minutes.</p>
<h2>How do I migrate to Acme?</h2>
<ul><li>Export your list as CSV</li><li>Import it in Acme settings</li></ul>
<p>Acme keeps your sender reputation by warming new domains over 14 days, according to the migration guide on the Acme help centre.</p>
</body></html>"""

BAD_TEXT = """Welcome!

This is great. It does many things and they are good. We think you will like it because it is nice and very good for everything you need.

# Stuff

Check it out
"""


def test_good_page_scores_high_and_bad_draft_low():
    good = ex.score_document(GOOD_HTML, entities=["Acme"])
    bad = ex.score_document(BAD_TEXT, entities=["Acme"])
    assert good.score > 75 and bad.score < 45 and good.score > bad.score + 30
    assert good.quality == "estimated" and good.version == ex.EXTRACT_VERSION
    assert "does not predict" in good.note


def test_scoring_is_deterministic():
    a = ex.score_document(GOOD_HTML, entities=["Acme"])
    b = ex.score_document(GOOD_HTML, entities=["Acme"])
    assert a.score == b.score and [c.score for c in a.chunks] == [c.score for c in b.chunks]


def test_weights_sum_to_one_and_components_renormalise_without_schema():
    assert sum(ex.WEIGHTS.values()) == pytest.approx(1.0) and sum(ex.CHUNK_WEIGHTS.values()) == pytest.approx(1.0)
    html = ex.score_document(GOOD_HTML, entities=["Acme"])
    txt = ex.score_document("# Acme Newsletter Tool\n\n" + "Acme is a newsletter platform founded in 2019 for teams. " * 3, entities=["Acme"])
    assert "schema" in html.components_used and html.components["schema"] is not None
    assert "schema" not in txt.components_used and txt.components["schema"] is None      # unavailable, never scored 0
    assert 0 <= txt.score <= 100


def test_dangling_opening_and_missing_entity_are_called_out():
    c = ex.score_chunk("Details", 2, "This is why it works. They said so in 2020 and it did.", ["Acme"])
    assert c.parts["opening"] < 0.5 and c.parts["entity"] == 0.0
    assert any("outside the chunk" in i for i in c.issues) and any("brand" in i.lower() for i in c.issues)


def test_standalone_chunk_scores_well():
    c = ex.score_chunk("What does Acme cost?", 2, "The Acme Starter plan costs $29 per month and includes 5,000 subscribers, unlimited sends and the Acme template library for new publishers.", ["Acme"])
    assert c.score >= 85 and c.parts["specifics"] == 1.0


def test_long_sections_are_split():
    body = " ".join(f"Acme sentence number {i} explains a detail about pricing in 2020." for i in range(60))
    rep = ex.score_document(f"# Acme\n\n## Pricing\n\n{body}", entities=["Acme"])
    assert len([c for c in rep.chunks if c.heading == "Pricing"]) >= 2 and all(c.words <= ex.MAX_CHUNK_WORDS + 40 for c in rep.chunks)


def test_structure_issues_reported():
    rep = ex.score_document("<h1>A</h1><h1>B</h1><h4>Deep</h4><p>Acme text here with 3 words more and more words to read.</p>", entities=["Acme"])
    joined = " ".join(rep.issues)
    assert "exactly one H1" in joined and "H2" in joined and "skip" in joined


def test_empty_input_does_not_crash_or_invent_a_score():
    for s in ("", "   ", "<html></html>"):
        rep = ex.score_document(s)
        assert rep.score is None and rep.chunks == []


def test_answer_blocks_come_only_from_page_text_and_user_facts():
    facts = [{"key": "free_trial", "claim": "Acme offers a 14-day free trial.", "expected": ["14-day"], "outdated": [], "active": True},
             {"key": "starter price", "claim": "Starter costs $29", "expected": ["$29"], "outdated": [], "active": True}]
    rep = ex.score_document(GOOD_HTML, entities=["Acme"], facts=facts)
    page = [b for b in rep.answer_blocks if b.origin == "page"]
    fact = [b for b in rep.answer_blocks if b.origin == "fact"]
    assert any(b.question == "What does Acme cost?" and "$29" in b.answer for b in page)
    assert [b.question for b in fact] == ["What should I know about free trial?"] and fact[0].answer == "Acme offers a 14-day free trial."
    assert all("Draft" in b.note or "ground-truth" in b.note for b in rep.answer_blocks)


def test_non_question_heading_becomes_question_and_entity_is_prefixed():
    doc = ex.parse_document("# T\n\n## Pricing\n\nOur plans start low and scale with usage across every team size we serve today, with no setup fee at all.")
    b = ex.suggest_answer_blocks(doc, entities=["Acme"])[0]
    assert b.question == "What should I know about Pricing?" and b.answer.startswith("Acme: ")


def test_faq_jsonld_is_valid_and_script_safe():
    blocks = [ex.AnswerBlock("Q </script>?", "A <b>1</b>", "page")]
    out = ex.faq_jsonld(blocks)
    assert "</" not in out
    data = json.loads(out.replace("<\\/", "</"))
    assert data["@type"] == "FAQPage" and data["mainEntity"][0]["acceptedAnswer"]["text"] == "A <b>1</b>"


def test_schema_suggestion_when_faq_present_without_markup():
    html = GOOD_HTML.replace('"@type":"Organization"', '"@type":"WebSite"')
    rep = ex.score_document(html, entities=["Acme"])
    assert any("FAQPage" in s for s in rep.suggestions)


def test_prepublish_matches_prompts_and_flags_stale_values():
    facts = [{"id": 1, "key": "starter_price", "claim": "Acme Starter plan costs $29 per month", "expected": ["$29"], "outdated": ["$19"], "active": True}]
    draft = "# Acme\n\n## Pricing\n\nThe Acme Starter plan costs $19 per month and includes 5,000 subscribers, unlimited sends and templates for publishers."
    rep = ex.simulate_prepublish(draft, ["What does the Starter plan cost per month?", "Does it support Kubernetes clusters?"], entities=["Acme"], facts=facts)
    by = {m.prompt: m for m in rep.matches}
    assert by["What does the Starter plan cost per month?"].verdict in ("covered", "partial")
    assert by["Does it support Kubernetes clusters?"].verdict == "missing"
    assert rep.fact_flags and rep.fact_flags[0]["status"] == "stale_value" and rep.fact_flags[0]["matched"] == "$19"
    assert "does not simulate any AI engine" in rep.note
