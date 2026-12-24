"""Score Drop Diff Engine: two real, stored runs (deterministic fake provider) compared end to end and as pure data."""
import pytest

from argos.ai import base
from argos.ai.base import LLMResult
from argos.ai.gateway import AIGateway
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.engines import score_diff as sd
from argos.services.ai_visibility import AIVisibilityService
from argos.services.diagnostics import ScoreDropService
from argos.services.workspace import WorkspaceService

GOOD = ["I recommend Acme for newsletters.", "Acme and Rival are popular.", "I recommend Acme. See Acme docs.", "Acme is a fine choice."]
BAD = ["I recommend Rival for newsletters.", "Rival and Globex are popular.", "I recommend Rival.", "Acme is a fine choice."]


def provider(answers, src, name="fake", model="m1"):
    class P(base.LLMProvider):
        supports_sources = True

        def check_available(self):
            return True, "ok"

        def generate(self, req):
            i = int(req.prompt.rsplit(" ", 1)[1].rstrip("?"))
            return LLMResult(text=answers[i], provider=name, model=model, sources=[{"url": src, "title": "t", "domain": src.split("/")[2]}],
                             citation_capable=True)
    P.name, P.model = name, model
    return P()


@pytest.fixture()
def world(tmp_path):
    repo = Repository(make_engine(f"sqlite:///{tmp_path / 'd.db'}"))
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("W")
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.add_competitor(pid, "Globex", "globex.com")
    ws.add_prompts(pid, [f"Best tools {i}?" for i in range(4)], "custom")
    return repo, pid


def run(repo, pid, answers, src, **kw):
    repo.cache_purge(expired_only=False)
    AIVisibilityService(repo).run(pid, AIGateway(provider(answers, src, **kw), repo, sleep=lambda s: None))
    return repo.list_runs(pid, "ai")[0]["id"]


def test_end_to_end_drop_is_explained_with_concrete_drivers(world):
    repo, pid = world
    r1 = run(repo, pid, GOOD, "https://acme.com/a")
    r2 = run(repo, pid, BAD, "https://rival.io/a")
    rep, why = ScoreDropService(repo).diff_latest(pid)
    assert why == "" and (rep.old_run_id, rep.new_run_id) == (r1, r2) and rep.comparable
    assert rep.direction == "drop"
    m = {x.key: x for x in rep.metrics}
    assert m["mention_rate"].old > m["mention_rate"].new
    kinds = {d.kind for d in rep.drivers}
    assert {"prompts_lost", "competitors_on_lost_prompts", "target_source_lost"} <= kinds
    lost = [c for c in rep.prompt_changes if c.kind == "lost"]
    assert len(lost) == 3 and any("Rival" in c.competitors_now for c in lost)
    assert "Globex" in rep.competitors_appeared
    assert rep.target_domain_cited == (1.0, 0.0)
    assert "acme.com" in rep.lost_source_domains and "rival.io" in rep.new_source_domains
    assert "not proven causes" in rep.note


def test_gain_and_identical_runs(world):
    repo, pid = world
    run(repo, pid, BAD, "https://rival.io/a")
    run(repo, pid, GOOD, "https://acme.com/a")
    rep, _ = ScoreDropService(repo).diff_latest(pid)
    assert rep.direction == "gain" and not any(d.kind == "prompts_lost" for d in rep.drivers)
    run(repo, pid, GOOD, "https://acme.com/a")
    rep2, _ = ScoreDropService(repo).diff_latest(pid)
    assert rep2.direction in ("flat", "within_noise") and not rep2.prompt_changes


def test_different_model_is_not_silently_compared(world):
    repo, pid = world
    run(repo, pid, GOOD, "https://acme.com/a", model="m1")
    run(repo, pid, BAD, "https://rival.io/a", model="m2")
    rep, why = ScoreDropService(repo).diff_latest(pid)
    assert rep is None and "same provider and model" in why
    runs = ScoreDropService(repo).scored_runs(pid)
    forced = ScoreDropService(repo).diff(pid, runs[1]["id"], runs[0]["id"])
    assert not forced.comparable and any("model" in w for w in forced.warnings)


def test_needs_two_runs_and_ignores_quick_tests(world):
    repo, pid = world
    assert ScoreDropService(repo).diff_latest(pid)[0] is None
    run(repo, pid, GOOD, "https://acme.com/a")
    ids = [p["id"] for p in repo.list_prompts(pid)][:1]
    repo.cache_purge(expired_only=False)
    AIVisibilityService(repo).run(pid, AIGateway(provider(BAD, "https://rival.io/a"), repo, sleep=lambda s: None), prompt_ids=ids)
    rep, why = ScoreDropService(repo).diff_latest(pid)
    assert rep is None and "at least two" in why


def test_snapshot_rejects_run_from_another_workspace(world):
    repo, pid = world
    rid = run(repo, pid, GOOD, "https://acme.com/a")
    other = WorkspaceService(repo).create_workspace("Other")
    with pytest.raises(ValueError):
        ScoreDropService(repo).snapshot(other, rid)


# ---- pure-data cases (no database)
def snap(run_id, mentions_by_prompt, *, errors=0, params=None, scores=None, sources=()):
    responses, mentions, rid = [], [], 0
    for p, (t, comp) in mentions_by_prompt.items():
        rid += 1
        responses.append({"id": rid, "status": "ok", "prompt_text": p, "sources": [{"url": u} for u in sources], "citation_capable": True})
        mentions.append({"response_id": rid, "brand_id": 1, "mentioned": int(t), "recommended": 0})
        mentions.append({"response_id": rid, "brand_id": 2, "mentioned": int(comp), "recommended": 0})
    for _ in range(errors):
        rid += 1
        responses.append({"id": rid, "status": "error", "prompt_text": "x", "sources": []})
    return sd.RunSnapshot({"id": run_id, "provider": "g", "model": "m", "params": params or {}}, responses, mentions, scores or [],
                          {1: {"name": "Acme", "role": "target", "domain": "acme.com"}, 2: {"name": "Rival", "role": "competitor", "domain": "rival.io"}})


def sc(v, lo, hi, key="mention_rate"):
    return {"metric_key": key, "value": v, "ci_low": lo, "ci_high": hi, "unit": "rate"}


def test_overlapping_intervals_are_called_noise():
    old = snap(1, {"p1": (1, 0), "p2": (1, 0)}, scores=[sc(0.6, 0.3, 0.85)])
    new = snap(2, {"p1": (1, 0), "p2": (0, 1)}, scores=[sc(0.4, 0.15, 0.7)])
    rep = sd.diff_runs(old, new)
    assert rep.direction == "within_noise" and rep.headline.verdict == "within_noise"
    assert any(d.kind == "noise" for d in rep.drivers)


def test_disjoint_intervals_are_a_likely_change():
    rep = sd.diff_runs(snap(1, {"p": (1, 0)}, scores=[sc(0.9, 0.8, 0.95)]), snap(2, {"p": (0, 0)}, scores=[sc(0.1, 0.05, 0.2)]))
    assert rep.direction == "drop" and rep.headline.verdict == "likely_change"


def test_prompt_set_change_errors_and_grounding_flags():
    old = snap(1, {"a": (1, 0), "b": (1, 0)}, params={"grounding": True}, scores=[sc(0.8, None, None)])
    new = snap(2, {"a": (1, 0), "c": (0, 0)}, errors=2, params={"grounding": False}, scores=[sc(0.5, None, None)])
    rep = sd.diff_runs(old, new)
    kinds = {d.kind for d in rep.drivers}
    assert {"prompt_set", "errors"} <= kinds and rep.only_old_prompts == ["b"] and rep.only_new_prompts == ["c"]
    assert any("grounding" in w.lower() for w in rep.warnings)
    assert rep.headline.verdict == "unknown_noise" and rep.errors == (0, 2)
    assert rep.drivers[0].severity == "high"


def test_competitor_surge_ignores_prompts_only_in_one_run():
    old = snap(1, {"a": (1, 0)})
    new = snap(2, {"a": (1, 0), "brand new prompt": (0, 1)})
    assert sd.diff_runs(old, new).competitors_appeared == []


def test_no_scores_means_unknown_direction_not_invented():
    rep = sd.diff_runs(snap(1, {"a": (1, 0)}), snap(2, {"a": (0, 0)}))
    assert rep.direction == "unknown" and rep.headline is None and rep.prompt_changes[0].kind == "lost"
