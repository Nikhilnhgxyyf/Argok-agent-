"""Workspace validation and the AI-visibility service, driven by a scripted fake provider (no network, no real AI)."""
import pytest

from argos.ai import base
from argos.ai.base import AIError, LLMResult
from argos.ai.gateway import AIGateway
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.services.ai_visibility import AIVisibilityService
from argos.services.workspace import ValidationError, WorkspaceService, prompt_names_brand


class ScriptedProvider(base.LLMProvider):
    name, model = "fake", "fake-1"
    supports_sources = True

    def __init__(self, answers=None, sources=None, capable=False, errors=None):
        self.answers = answers or {}
        self.sources = sources or {}
        self.capable = capable
        self.errors = errors or {}
        self.seen = []

    def check_available(self):
        return True, "ok"

    def generate(self, req):
        self.seen.append(req)
        if req.prompt in self.errors:
            raise self.errors[req.prompt]
        return LLMResult(text=self.answers.get(req.prompt, "Generic answer."), provider=self.name, model=self.model, tokens_in=5, tokens_out=7,
                         sources=self.sources.get(req.prompt, []), citation_capable=self.capable, latency_ms=3, cost_usd=None)


@pytest.fixture
def env():
    e = make_engine("sqlite://")
    repo = Repository(e)
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("Test workspace")
    ws.set_target(pid, "Acme", "acme.com", ["Acme Inc"])
    ws.add_competitor(pid, "Rival", "rival.io")
    yield repo, ws, pid, AIVisibilityService(repo)
    e.dispose()


def gw(repo, provider, **kw):
    return AIGateway(provider, repo, sleep=lambda s: None, **kw)


# ------------------------------------------------------------------ workspace validation
def test_domain_normalisation_and_rejections(env):
    repo, ws, pid, _ = env
    ws.set_target(pid, "Acme", "https://WWW.Acme.com/pricing?x=1")
    assert repo.list_brands(pid, role="target")[0]["domain"] == "www.acme.com"
    for bad in ("127.0.0.1", "localhost", "http://user:pw@evil.com", "nodots", "192.168.0.1"):
        with pytest.raises(ValidationError):
            ws.add_competitor(pid, "Bad" + bad[:3], bad)


def test_names_aliases_and_limits(env):
    repo, ws, pid, _ = env
    with pytest.raises(ValidationError):
        ws.add_competitor(pid, "acme")                              # same as target, case-insensitive
    with pytest.raises(ValidationError):
        ws.add_competitor(pid, "rival")                             # duplicate competitor
    with pytest.raises(ValidationError):
        ws.add_competitor(pid, "")
    with pytest.raises(ValidationError):
        ws.add_competitor(pid, "x" * 200)
    cid = ws.add_competitor(pid, "Zed", "", ["Zed", "ZED", "Zed Corp", "z", "  ", "Zed Corp"])
    assert repo.list_brands(pid, role="competitor")[-1]["aliases"] == ["Zed Corp"] or any(b["id"] == cid and b["aliases"] == ["Zed Corp"] for b in repo.list_brands(pid))
    with pytest.raises(ValidationError):
        ws.add_competitor(pid, "Many", "", [f"alias{i}" for i in range(11)])
    for i in range(13):                                   # Rival + Zed + 13 = 15 (the limit)
        ws.add_competitor(pid, f"C{i}")
    with pytest.raises(ValidationError):
        ws.add_competitor(pid, "OneTooMany")


def test_set_target_updates_in_place_and_entity_set_order(env):
    repo, ws, pid, _ = env
    first = ws.set_target(pid, "Acme", "acme.com")
    again = ws.set_target(pid, "Acme Corp", "acme.com", ["Acme"])
    assert first == again and len(repo.list_brands(pid, role="target")) == 1
    es = ws.entity_set(pid)
    assert es.target.name == "Acme Corp" and es.entities[0].role == "target" and es.competitor_ids and es.domains[es.target.id] == "acme.com"


def test_prompts_keywords_validation(env):
    repo, ws, pid, _ = env
    assert ws.add_prompts(pid, ["best crm?", "  best   crm?  ", "Best CRM?", "other", ""]) == (2, 2)
    assert [p["text"] for p in repo.list_prompts(pid)] == ["best crm?", "other"]
    with pytest.raises(ValidationError):
        ws.add_prompts(pid, ["x" * 501])
    assert ws.set_keywords(pid, ["SSO", "sso", " api ", ""]) == ["SSO", "api"]
    with pytest.raises(ValidationError):
        ws.set_keywords(pid, [f"k{i}" for i in range(51)])
    with pytest.raises(ValidationError):
        ws.create_workspace("Test workspace")
    with pytest.raises(ValidationError):
        ws.create_workspace("   ")


def test_control_characters_are_stripped_from_input(env):
    repo, ws, pid, _ = env
    ws.add_prompts(pid, ["hello\x00 wor\x07ld"])
    assert repo.list_prompts(pid)[0]["text"] == "hello world"


def test_prompt_names_brand(env):
    _, ws, pid, _ = env
    t = ws.entity_set(pid).target
    assert prompt_names_brand("Is Acme good for startups?", t) and prompt_names_brand("acme.com reviews", t)
    assert not prompt_names_brand("best CRM for startups?", t)


# ------------------------------------------------------------------ end-to-end run
P1, P2, P3 = "best crm for startups?", "which crm tools should I compare?", "Is Acme a good CRM?"


def seeded(env):
    repo, ws, pid, svc = env
    ws.add_prompts(pid, [P1, P2, P3])
    prov = ScriptedProvider(answers={
        P1: "I recommend Acme over Rival for startups.",
        P2: "Top picks:\n- Rival: solid\n- Third Co: new",
        P3: "Acme is a CRM company."})
    return repo, ws, pid, svc, prov


def test_end_to_end_hand_checked_scores(env):
    repo, ws, pid, svc, prov = seeded(env)
    s = svc.run(pid, gw(repo, prov), samples_per_prompt=2, max_requests=50)
    assert (s.status, s.requested, s.ok, s.errors, s.excluded_branded) == ("completed", 6, 6, 0, 2)
    # prompts are sent exactly as stored, brand never injected into non-branded prompts
    assert sorted({r.prompt for r in prov.seen}) == sorted([P1, P2, P3]) and len(prov.seen) == 6
    assert all("Acme" not in r.prompt for r in prov.seen if r.prompt != P3)
    # raw responses stored with the true provider label
    resp = repo.list_responses(s.run_id)
    assert len(resp) == 6 and {r["platform_label"] for r in resp} == {"Fake (fake-1)"} and {r["provider"] for r in resp} == {"fake"}

    scores = {(x["metric_key"], x["scope"]): x for x in repo.list_scores(pid, run_id=s.run_id)}
    # headline metrics use the 4 non-branded responses: target mentioned in P1 x2 only
    m = scores[("mention_rate", "target")]
    assert (m["successes"], m["n"], m["value"]) == (2, 4, 0.5)
    assert scores[("recommendation_rate", "target")]["value"] == 0.5
    es = ws.entity_set(pid)
    rival = es.competitor_ids[0]
    assert scores[("mention_rate", f"competitor:{rival}")]["value"] == 1.0
    assert scores[("recommendation_rate", f"competitor:{rival}")]["value"] == 0.5      # P1: contrast rule -> not; P2: list under "Top picks" -> yes
    assert scores[("citation_rate", "target")]["value"] is None and scores[("citation_rate", "target")]["quality"] == "unavailable"
    geo = scores[("geo_score", "target")]
    # components: mention .5, rec .5, prominence (P1 rank1 x2, P2 absent x2)/4 = .5 ; citation unavailable -> renormalise
    assert geo["value"] == pytest.approx(100 * (.4 * .5 + .3 * .5 + .15 * .5) / .85) == pytest.approx(50.0)
    assert geo["quality"] == "estimated" and geo["methodology_version"] == "geo-v1"
    assert geo["components"]["used"] == ["mention", "recommendation", "prominence"]
    # branded responses are retained in the data (with detections) but excluded from the headline
    branded = [r for r in resp if r["prompt_text"] == P3]
    assert len(branded) == 2 and all(repo.list_mentions([r["id"]]) for r in branded)
    assert "2 response(s) to prompts that name your brand" in repo.get_run(s.run_id)["note"]
    assert repo.get_run(s.run_id)["status"] == "completed"


def test_progress_callback_and_stop_request(env):
    repo, ws, pid, svc, prov = seeded(env)
    seen = []
    svc.run(pid, gw(repo, prov), samples_per_prompt=1, on_progress=lambda d, t, p: seen.append((d, t)))
    assert seen == [(1, 3), (2, 3), (3, 3)]
    n = {"c": 0}

    def stop():
        n["c"] += 1
        return n["c"] > 1
    s = svc.run(pid, gw(repo, ScriptedProvider()), samples_per_prompt=2, should_stop=stop)
    assert s.status == "partial" and s.ok == 1 and s.stopped_reason == "stopped by user"


def test_round_robin_so_partial_runs_cover_every_prompt(env):
    repo, ws, pid, svc, prov = seeded(env)
    s = svc.run(pid, gw(repo, prov), samples_per_prompt=3, max_requests=3)
    ok_prompts = [r["prompt_text"] for r in repo.list_responses(s.run_id, only_ok=True)]
    assert sorted(ok_prompts) == sorted([P1, P2, P3])                       # one sample of each, not three of the first
    assert s.status == "partial" and "budget" in s.stopped_reason
    assert s.errors == 1                                                    # the refused request is recorded, not hidden


def test_hard_errors_stop_the_run_and_failed_runs_have_no_scores(env):
    repo, ws, pid, svc, prov = seeded(env)
    prov.errors = {P1: AIError(base.AUTH, "bad key"), }
    s = svc.run(pid, gw(repo, prov))
    assert s.status == "failed" and s.ok == 0 and "auth" in s.stopped_reason and len(prov.seen) == 1
    assert repo.list_scores(pid, run_id=s.run_id) == []
    row = repo.list_responses(s.run_id)[0]
    assert row["status"] == "error" and row["error"].startswith("auth:") and row["text"] == ""


def test_per_prompt_errors_do_not_stop_the_run(env):
    repo, ws, pid, svc, prov = seeded(env)
    prov.errors = {P2: AIError(base.BLOCKED, "safety")}
    s = svc.run(pid, gw(repo, prov))
    assert (s.status, s.ok, s.errors) == ("partial", 2, 1)
    assert repo.list_scores(pid, run_id=s.run_id)                           # scored from the successful responses


def test_citation_rate_with_capable_provider(env):
    repo, ws, pid, svc, prov = seeded(env)
    prov.capable = True
    prov.sources = {P1: [{"url": "https://www.acme.com/x"}], P2: [{"url": "https://rival.io/y"}]}
    s = svc.run(pid, gw(repo, prov), samples_per_prompt=1)
    sc = {(x["metric_key"], x["scope"]): x for x in repo.list_scores(pid, run_id=s.run_id)}
    c = sc[("citation_rate", "target")]
    assert (c["successes"], c["n"]) == (1, 2)                                # non-branded P1 cited, P2 not
    assert sc[("geo_score", "target")]["components"]["used"] == ["mention", "recommendation", "citation", "prominence"]


def test_requires_target_and_prompts(env):
    repo, ws, pid, svc = env
    with pytest.raises(ValidationError):
        svc.run(pid, gw(repo, ScriptedProvider()))                          # no prompts yet
    other = ws.create_workspace("empty")
    ws.add_prompts(other, ["q"])
    with pytest.raises(ValidationError):
        svc.run(other, gw(repo, ScriptedProvider()))                        # no brand


# ------------------------------------------------------------------ manual import
def test_manual_import_is_labelled_with_the_platform_the_user_really_tested(env):
    repo, ws, pid, svc = env
    s = svc.import_manual(pid, "ChatGPT web", [{"prompt": P1, "text": "I recommend Acme."}, {"prompt": P2, "text": "Try Rival."}])
    run = repo.get_run(s.run_id)
    assert (run["provider"], run["model"]) == ("manual", "chatgpt-web")
    r = repo.list_responses(s.run_id)[0]
    assert r["platform_label"] == "ChatGPT web (user-provided)" and r["source"] == "manual" and r["citation_capable"] is False
    sc = {(x["metric_key"], x["scope"]): x for x in repo.list_scores(pid, run_id=s.run_id)}
    assert sc[("mention_rate", "target")]["quality"] == "user_provided" and sc[("mention_rate", "target")]["value"] == 0.5
    assert sc[("geo_score", "target")]["quality"] == "estimated"
    assert sc[("citation_rate", "target")]["value"] is None
    assert not [x for x in repo.list_scores(pid) if x["provider"] in ("gemini", "openai", "chatgpt")]


def test_manual_import_sources_only_count_when_platform_shows_sources(env):
    repo, ws, pid, svc = env
    items = [{"prompt": P1, "text": "Try Acme.", "sources": [{"url": "https://acme.com"}]}, {"prompt": P2, "text": "Try Rival.", "sources": []}]
    s = svc.import_manual(pid, "Perplexity web", items, platform_shows_sources=True)
    c = {(x["metric_key"], x["scope"]): x for x in repo.list_scores(pid, run_id=s.run_id)}[("citation_rate", "target")]
    assert (c["successes"], c["n"]) == (1, 2)


def test_manual_import_validation(env):
    repo, ws, pid, svc = env
    for items in ([], [{"prompt": P1, "text": "  "}], [{"prompt": "", "text": "x"}], [{"prompt": P1, "text": "x" * 50_001}]):
        with pytest.raises(ValidationError if items else ValidationError):
            svc.import_manual(pid, "ChatGPT", items)
    with pytest.raises(ValidationError):
        svc.import_manual(pid, "", [{"prompt": P1, "text": "x"}])


# ------------------------------------------------------------------ re-analysis, persistence
def test_reanalyze_after_adding_competitor_replaces_scores_not_duplicates(env):
    repo, ws, pid, svc, prov = seeded(env)
    prov.answers[P2] = "Top picks:\n- Rival\n- Third Co"
    s = svc.run(pid, gw(repo, prov), samples_per_prompt=1)
    third = ws.add_competitor(pid, "Third Co", "third.dev")
    before = [x for x in repo.list_scores(pid, run_id=s.run_id) if x["scope"] == f"competitor:{third}"]
    svc.score_run(pid, s.run_id)
    mid = {x["metric_key"]: x for x in repo.list_scores(pid, run_id=s.run_id) if x["scope"] == f"competitor:{third}"}
    assert before == [] and mid["mention_rate"]["value"] is None and mid["mention_rate"]["n"] == 0        # not analysed yet -> N/A, not 0
    assert svc.reanalyze(pid, s.run_id) == 3
    svc.score_run(pid, s.run_id)
    after = {x["metric_key"]: x for x in repo.list_scores(pid, run_id=s.run_id) if x["scope"] == f"competitor:{third}"}
    assert after["mention_rate"]["successes"] == 1 and after["mention_rate"]["n"] == 2          # P1, P2 (branded P3 excluded)
    assert len([x for x in repo.list_scores(pid, run_id=s.run_id, metric_key="geo_score")]) == 1


def test_results_survive_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'argos.db'}"
    e1 = make_engine(url)
    repo = Repository(e1)
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("W")
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival")
    ws.add_prompts(pid, [P1])
    s = AIVisibilityService(repo).run(pid, gw(repo, ScriptedProvider({P1: "I recommend Acme."})))
    e1.dispose()
    r2 = Repository(make_engine(url))
    assert r2.get_run(s.run_id)["status"] == "completed"
    assert r2.list_responses(s.run_id)[0]["text"] == "I recommend Acme."
    assert {x["metric_key"] for x in r2.list_scores(pid)} >= {"mention_rate", "geo_score"}
    assert r2.get_setting(next(k for k in ["ai_calls:" + __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m-%d") + ":fake"])) == "1"


def test_run_produces_evidence_based_recommendations_and_replaces_them_on_rerun(env):
    repo, ws, pid, svc, prov = seeded(env)
    ws.set_keywords(pid, ["SSO"])
    svc.run(pid, gw(repo, prov), samples_per_prompt=1)
    recs = {r["rule_id"]: r for r in repo.list_recommendations(pid, area="ai_visibility")}
    gap = recs["ai.prompt_gap"]
    assert P2 in gap["title"] and P1 not in gap["title"] and P3 not in gap["title"]       # P2: only competitors appear; P3 is branded, so excluded
    assert gap["evidence"]["prompt"] == P2 and "ai.citation_unmeasurable" in recs
    assert "ai.low_sample" in recs                                                          # n=2 non-branded responses
    # after a rerun in which the gap is closed, the old gap recommendation goes stale instead of lingering as open
    prov2 = ScriptedProvider(answers={P1: "I recommend Acme.", P2: "I recommend Acme.", P3: "x"})
    svc.run(pid, gw(repo, prov2), samples_per_prompt=1)
    assert "ai.prompt_gap" not in {r["rule_id"] for r in repo.list_recommendations(pid, area="ai_visibility")}
    assert "ai.prompt_gap" in {r["rule_id"] for r in repo.list_recommendations(pid, area="ai_visibility", statuses=("stale",))}
