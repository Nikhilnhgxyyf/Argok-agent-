"""Deterministic brand-detection rules (detector det-1). Each case states the intended behaviour explicitly."""
import pytest

from argos.engines.brand_detection import (DETECTOR_VERSION, Entity, ambiguity_warning, analyze_response, normalize_text,
                                           split_clauses, split_sentences)

ACME = Entity(1, "Acme", aliases=("Acme Inc",), domain="acme.com", role="target")
RIVAL = Entity(2, "Rival", domain="rival.io")
THIRD = Entity(3, "Third Co", aliases=("ThirdCo",), domain="third.dev")
ALL = [ACME, RIVAL, THIRD]


def run(text, entities=ALL, sources=(), cap=False):
    return {d.entity_id: d for d in analyze_response(text, entities, sources, cap)}


# ------------------------------------------------------------------ mention matching
def test_basic_mention_and_absence():
    r = run("For small teams, Acme is a common choice.")
    assert r[1].mentioned and not r[2].mentioned and not r[3].mentioned
    assert r[1].first_pos == 17 and r[1].detector_version == DETECTOR_VERSION


@pytest.mark.parametrize("text", ["Acmeville is a town.", "The pacme device.", "Acme2 is different", "SuperAcme rocks"])
def test_word_boundaries_prevent_substring_false_positives(text):
    assert not run(text)[1].mentioned


@pytest.mark.parametrize("text", ["Acme's pricing", "(Acme)", "**Acme**", "Acme, Rival", "ACME is", "acme.", "Acme-based"])
def test_boundary_punctuation_matches(text):
    assert run(text)[1].mentioned


def test_alias_and_multiword_names_with_flexible_whitespace():
    assert run("We used Acme Inc for years")[1].mentioned
    assert run("Third   Co is new")[3].mentioned
    assert run("ThirdCo is new")[3].mentioned
    assert not run("Third is new")[3].mentioned                # partial name is not the brand


def test_case_sensitive_entity():
    e = Entity(9, "Notion", case_sensitive=True)
    assert not run("I have a notion that it works.", [e])[9].mentioned
    assert run("Use Notion for docs.", [e])[9].mentioned
    assert run("I have a notion that it works.", [Entity(9, "Notion")])[9].mentioned   # case-insensitive default (documented)


def test_domain_mentions_and_lookalikes():
    assert run("See https://www.acme.com/pricing for details")[1].mentioned
    assert run("See https://docs.acme.com/x")[1].url_in_text
    for bad in ("https://notacme.com", "https://acme.com.evil.net/login", "https://evil-acme.com"):
        d = run(f"visit {bad}")[1]
        assert not d.mentioned and not d.url_in_text, bad
    assert run("Go to acme.com.")[1].mentioned                    # trailing sentence period is fine


def test_regex_metacharacters_in_names_are_literal():
    e = Entity(5, "C++ (Pro)", aliases=("a.b",))
    assert run("I like C++ (Pro) a lot", [e])[5].mentioned
    assert not run("axb", [e])[5].mentioned
    assert run("version a.b here", [e])[5].mentioned


def test_unicode_normalisation():
    assert run("Use ‘Acme’ today")[1].mentioned
    assert run("Ａｃｍｅ is wide")[1].mentioned                      # full-width letters normalise via NFKC
    assert normalize_text("a b\r\nc") == "a b\nc"


def test_empty_and_huge_inputs_are_safe():
    assert not run("")[1].mentioned
    assert not any(d.mentioned for d in run("   \n\n  ").values())
    big = "word " * 400_000 + "Acme"
    assert not run(big)[1].mentioned                              # text beyond the 200k cap is not analysed (documented)
    assert run("x" * 50_000 + " Acme")[1].mentioned


# ------------------------------------------------------------------ recommendation rules
@pytest.mark.parametrize("text", [
    "I recommend Acme for small teams.",
    "Acme is the best choice for startups.",
    "You should try Acme first.",
    "If budget is tight, go with Acme.",
    "Acme is a great option for freelancers.",
    "Acme is my top pick.",
    "Acme isn't cheap. Acme is worth considering.",
])
def test_positive_recommendations(text):
    d = run(text)[1]
    assert d.mentioned and d.recommended, text


@pytest.mark.parametrize("text", [
    "I don't recommend Acme.",
    "I wouldn't recommend Acme to anyone.",
    "Acme is not recommended for large teams.",
    "Avoid Acme if you need SSO.",
    "Nobody would recommend Acme here.",
    "Would you recommend Acme?",
    "Acme is a company founded in 2010.",
    "Acme offers a free plan.",
    "Many people recommend Rival, while Acme is slower.",
    "Rival is the best choice, but Acme is cheaper.",
])
def test_non_recommendations(text):
    d = run(text)[1]
    assert not d.recommended, text


def test_negation_is_clause_local():
    # a negator in an earlier clause must not cancel a later cue
    r = run("I don't recommend Rival, but I recommend Acme.")
    assert r[1].recommended and not r[2].recommended
    r = run("Rival isn't cheap, but I recommend Acme.")
    assert r[1].recommended and not r[2].recommended
    assert not run("I don't recommend Acme, but Rival is a great choice.")[1].recommended
    assert run("I don't recommend Acme, but Rival is a great choice.")[2].recommended


def test_known_limitation_pronoun_references_are_not_resolved():
    """'it' refers to Acme, but rule-based detection cannot resolve pronouns: documented, not hidden."""
    assert not run("Acme isn't cheap, but I recommend it.")[1].recommended


def test_urls_are_not_scanned_for_brand_names():
    assert not run("see https://evil.example/acme-review")[1].mentioned
    assert run("[Acme](https://x.example/a) is listed")[1].mentioned          # markdown link text is prose
    assert run("Acme: https://acme.com/x")[1].url_in_text


def test_contrast_marker_after_cue_excludes_comparand():
    r = run("I recommend Acme over Rival.")
    assert r[1].recommended and r[2].mentioned and not r[2].recommended
    r = run("I recommend Acme rather than Rival or Third Co.")
    assert r[1].recommended and not r[2].recommended and not r[3].recommended


def test_contrast_marker_before_cue_excludes_comparand():
    r = run("Compared to Rival, Acme is the best choice.")
    assert r[1].recommended and not r[2].recommended


def test_comma_lists_all_recommended_without_contrast():
    r = run("I recommend Acme, Rival and Third Co.")
    assert all(r[i].recommended for i in (1, 2, 3))


def test_recommended_implies_mentioned_invariant():
    for text in ["I recommend a CRM.", "Best choice overall.", ""]:
        for d in run(text).values():
            assert not (d.recommended and not d.mentioned)


# ------------------------------------------------------------------ list rules
def test_list_under_positive_intro_recommends_item_subjects():
    text = "Here are the best CRM tools:\n1. Acme - great for startups\n2. Rival: cheaper than Acme\n3. Third Co"
    r = run(text)
    assert r[1].recommended and r[2].recommended and r[3].recommended
    assert "listed under" in r[2].recommend_reason


def test_item_subject_only_not_every_entity_in_the_item():
    text = "Top picks:\n- Rival: more expensive than Acme\n"
    r = run(text)
    assert r[2].recommended and r[1].mentioned and not r[1].recommended


def test_neutral_or_negative_list_headings_do_not_recommend():
    assert not run("Some CRM options exist:\n- Acme\n- Rival")[1].recommended
    assert not run("Tools to avoid:\n- Acme\n- Rival")[1].recommended
    assert not run("Not recommended:\n1. Acme")[1].recommended


def test_markdown_headings_and_bold_intro_lines():
    assert run("## Best CRMs\n- Acme\n")[1].recommended
    assert run("**Top picks**\n- Acme\n")[1].recommended
    assert not run("## Pricing\n- Acme costs $10\n")[1].recommended


def test_list_context_ends_at_prose():
    text = "Best options:\n- Rival\n\nAcme also exists as a company.\n- Acme\n"
    r = run(text)
    assert r[2].recommended and not r[1].recommended


# ------------------------------------------------------------------ citation
def test_citation_uses_provider_sources_only():
    srcs = [{"url": "https://www.acme.com/blog/x", "title": "t"}, {"url": "https://other.org/"}]
    r = run("Some answer without brand names.", sources=srcs, cap=True)
    assert r[1].cited is True and r[2].cited is False and not r[1].mentioned


def test_citation_not_measurable_without_source_capability_or_domain():
    r = run("See https://acme.com", cap=False)
    assert r[1].cited is None and r[1].url_in_text and r[1].mentioned            # text URL is not a citation
    nodomain = Entity(7, "NoDom")
    assert run("x", [nodomain], sources=[{"url": "https://a.com"}], cap=True)[7].cited is None


def test_citation_host_matching_is_strict():
    srcs = [{"url": "https://notacme.com/"}, {"url": "https://acme.com.evil.net/"}]
    assert run("x", sources=srcs, cap=True)[1].cited is False
    assert run("x", sources=[{"url": "https://blog.acme.com/p"}], cap=True)[1].cited is True
    assert run("x", sources=[{"url": "not a url"}, {}, {"url": None}], cap=True)[1].cited is False
    assert run("x", sources=["https://acme.com/a"], cap=True)[1].cited is True      # bare strings accepted


# ------------------------------------------------------------------ prominence
def test_rank_is_order_of_first_mention_among_tracked_entities():
    r = run("Third Co is newer. Rival is older and Acme is cheapest.")
    assert (r[3].rank, r[2].rank, r[1].rank) == (1, 2, 3)
    assert r[1].first_pos > r[2].first_pos > r[3].first_pos


def test_rank_none_for_unmentioned_and_ties_are_deterministic():
    r = run("Only Rival here.")
    assert r[2].rank == 1 and r[1].rank is None and r[1].first_pos is None
    a = Entity(1, "Acme"); b = Entity(2, "Acme Cloud", aliases=("Acme",))
    r = analyze_response("Acme rocks", [a, b])
    assert [d.rank for d in r] == [1, 2]                                          # same position: input order breaks the tie


def test_output_order_and_length_follow_input_entities():
    ds = analyze_response("Rival", [THIRD, ACME, RIVAL])
    assert [d.entity_id for d in ds] == [3, 1, 2]


# ------------------------------------------------------------------ evidence & sentiment
def test_evidence_is_the_first_mentioning_sentence_and_capped():
    d = run("Intro text. Acme is used by many teams. Acme again.")[1]
    assert d.evidence == "Acme is used by many teams."
    assert len(run("Acme " + "x" * 1000)[1].evidence) <= 240


def test_sentiment_present_with_count_and_not_for_unmentioned():
    pos = run("Acme is excellent and wonderful. Acme is fantastic.")[1]
    neg = run("Acme is terrible and awful.")[1]
    assert pos.sentiment_n == 2 and pos.sentiment > 0.5
    assert neg.sentiment_n == 1 and neg.sentiment < -0.5
    none = run("nothing here")[1]
    assert none.sentiment is None and none.sentiment_n == 0


# ------------------------------------------------------------------ segmentation
def test_sentence_splitter_protects_abbreviations_and_keeps_offsets():
    text = "Use e.g. Acme Inc. for CRM. It is good. Is it? Yes!"
    s = split_sentences(text)
    assert [x for _, x in s] == ["Use e.g. Acme Inc. for CRM.", "It is good.", "Is it?", "Yes!"]
    for off, sent in s:
        assert text[off:off + len(sent)] == sent


def test_clause_splitter():
    parts = [c for _, c in split_clauses("Rival is best, while Acme is slow; Third is okay")]
    assert parts == ["Rival is best,", "Acme is slow", "Third is okay"]


# ------------------------------------------------------------------ hygiene
def test_deterministic_and_pure():
    t = "I recommend Acme over Rival. Top picks:\n- Third Co\n"
    assert analyze_response(t, ALL) == analyze_response(t, ALL)


def test_to_row_matches_repository_schema():
    d = run("I recommend Acme.", sources=[{"url": "https://acme.com"}], cap=True)[1]
    row = d.to_row(brand_id=42)
    assert row["brand_id"] == 42 and row["mentioned"] == 1 and row["recommended"] == 1 and row["cited"] == 1
    assert set(row) == {"brand_id", "mentioned", "recommended", "cited", "url_in_text", "first_pos", "rank", "evidence",
                        "sentiment", "sentiment_n", "detector_version"}
    assert run("x", cap=False)[1].to_row()["cited"] is None


def test_ambiguity_warnings():
    assert ambiguity_warning(Entity(1, "AB"))
    assert ambiguity_warning(Entity(1, "notion"))
    assert not ambiguity_warning(Entity(1, "Notion", case_sensitive=True))
    assert not ambiguity_warning(Entity(1, "HubSpot"))
