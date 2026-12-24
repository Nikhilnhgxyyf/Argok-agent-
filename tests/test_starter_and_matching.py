"""Starter prompts, alias warnings, editable prompts, detection forms and grounded-source host handling."""
import pytest

from argos.database.engine import make_engine
from argos.database.repository import DuplicateError, Repository
from argos.engines.brand_detection import DETECTOR_VERSION, Entity, analyze_response, match_forms
from argos.security import source_host
from argos.services.discovery import STARTER_CATEGORY, starter_prompts
from argos.services.workspace import ValidationError, WorkspaceService, alias_warnings


@pytest.fixture
def svc():
    e = make_engine("sqlite://")
    repo = Repository(e)
    yield WorkspaceService(repo), repo
    e.dispose()


# ---------------------------------------------------------------- starter prompt generation
def test_five_unbranded_prompts_from_topics():
    ps = starter_prompts("boAt", "boat-lifestyle.com", ["wireless earbuds", "smartwatches"])
    assert len(ps) == 5 and len(set(ps)) == 5
    for p in ps:
        assert "boat" not in p.lower().replace(" ", "").replace("-", "")
    assert any("budget" in p.lower() for p in ps) and any(" vs " in p.lower() for p in ps) and any(p.lower().startswith("compare") for p in ps)


def test_starter_prompts_are_deterministic_and_skip_brand_topics():
    a = starter_prompts("Acme", "acme.com", ["acme crm", "crm software"])
    assert a == starter_prompts("Acme", "acme.com", ["acme crm", "crm software"])
    assert all("acme" not in p.lower() for p in a) and a and all("crm software" in p for p in a)


def test_no_topics_means_no_invented_category():
    assert starter_prompts("Acme", "acme.com", []) == []
    assert starter_prompts("Acme", "acme.com", ["Acme"]) == []


def test_country_code_domain_adds_market_generic_tld_does_not():
    assert all(" in India" in p for p in starter_prompts("Acme", "acme.in", ["crm"])[:1])
    assert not any(" in India" in p or " in the UK" in p for p in starter_prompts("Acme", "acme.com", ["crm"]))


def test_setup_workspace_seeds_marked_starter_prompts(svc):
    ws, repo = svc
    pid, n = ws.setup_workspace("W", "Acme", "acme.com", ["email marketing"])
    prompts = repo.list_prompts(pid)
    assert n == 5 and len(prompts) == 5 and {p["category"] for p in prompts} == {STARTER_CATEGORY}
    assert ws.starter_already_offered(pid)


def test_setup_without_topics_seeds_nothing_and_invalid_brand_leaves_no_workspace(svc):
    ws, repo = svc
    pid, n = ws.setup_workspace("W1", "Acme", "acme.com", [])
    assert n == 0 and repo.list_prompts(pid) == []
    before = len(repo.list_projects())
    with pytest.raises(ValidationError):
        ws.setup_workspace("W2", "Acme", "127.0.0.1", ["crm"])
    assert len(repo.list_projects()) == before


def test_seed_only_when_no_active_prompts_unless_forced(svc):
    ws, repo = svc
    pid, _ = ws.setup_workspace("W", "Acme", "acme.com", ["crm"])
    assert ws.seed_starter_prompts(pid) == 0                 # already has active prompts
    for p in repo.list_prompts(pid):
        repo.delete_prompt(p["id"])
    assert ws.seed_starter_prompts(pid) == 5                 # explicit re-seed after the user emptied the library


def test_prompts_can_be_edited_and_duplicates_rejected(svc):
    ws, repo = svc
    pid, _ = ws.setup_workspace("W", "Acme", "acme.com", ["crm"])
    a, b = repo.list_prompts(pid)[:2]
    repo.update_prompt(a["id"], "My own question?", "custom")
    got = next(p for p in repo.list_prompts(pid) if p["id"] == a["id"])
    assert got["text"] == "My own question?" and got["category"] == "custom"
    with pytest.raises(DuplicateError):
        repo.update_prompt(a["id"], b["text"])


# ---------------------------------------------------------------- aliases vs topics
def test_alias_warnings_flag_generic_and_topic_words_only():
    w = alias_warnings(["Acme Pro", "earbuds", "ab", "wireless earbuds"], ["wireless earbuds", "smartwatches"])
    joined = " | ".join(w)
    assert "'earbuds'" in joined and "'ab'" in joined and "'wireless earbuds'" in joined and "Acme Pro" not in joined
    assert alias_warnings(["Acme Pro", "boat-lifestyle.com"], ["crm"]) == []


# ---------------------------------------------------------------- detection forms (det-2)
def mentioned(text, entity, sources=(), cap=False):
    return analyze_response(text, [entity], sources, cap)[0].mentioned


E = Entity(1, "boAt Lifestyle", (), "boat-lifestyle.com", False, "target")


@pytest.mark.parametrize("text", ["I like BOAT LIFESTYLE earbuds", "try boat-lifestyle for gifts", "boatlifestyle is popular", "boat_lifestyle rocks",
                                  "see www.boat-lifestyle.com/shop", "Boat Lifestyle."])
def test_written_forms_of_a_multiword_brand_match(text):
    assert mentioned(text, E)


@pytest.mark.parametrize("text", ["a boat on a lifestyle blog", "lifestyle boating", "boats lifestyles"])
def test_unrelated_text_does_not_match(text):
    assert not mentioned(text, E)


def test_domain_label_needs_hyphen_or_length_and_short_labels_do_not_match():
    third = Entity(1, "Third Co", (), "third.dev", False, "target")
    assert not mentioned("Third is new", third)
    assert "boat-lifestyle" in [f.lower() for f in match_forms(E)]
    short = Entity(1, "BLS", (), "boat-lifestyle.com", False, "target")           # the hyphenated domain label is a distinct written form
    assert mentioned("Try boat-lifestyle for gifts", short) and not mentioned("a boat on a lifestyle blog", short)
    assert DETECTOR_VERSION == "det-2"


# ---------------------------------------------------------------- grounded source hosts
def test_source_host_prefers_domain_then_url_uri_then_domainish_title_for_redirects():
    redirect = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC"
    assert source_host({"url": redirect, "title": "boat-lifestyle.com"}) == "boat-lifestyle.com"
    assert source_host({"url": redirect, "title": "www.Boat-Lifestyle.com"}) == "boat-lifestyle.com"
    assert source_host({"url": redirect, "title": "A review site"}) is None          # unknown stays unknown
    assert source_host({"uri": "https://www.acme.com/x"}) == "www.acme.com"           # manual imports use 'uri'
    assert source_host({"url": redirect, "domain": "acme.com"}) == "acme.com"
    assert source_host("https://acme.com/a") == "acme.com" and source_host({}) is None


def test_grounded_redirect_source_titled_with_the_domain_counts_as_a_citation():
    redirect = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC"
    d = analyze_response("Several options exist.", [E], [{"url": redirect, "title": "boat-lifestyle.com"}], True)[0]
    assert d.cited and not d.mentioned
    d2 = analyze_response("Several options exist.", [E], [{"url": redirect, "title": "Some review site"}], True)[0]
    assert not d2.cited
    d3 = analyze_response("Several options exist.", [E], [{"uri": "https://www.boat-lifestyle.com/p"}], True)[0]
    assert d3.cited
