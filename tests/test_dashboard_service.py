"""Dashboard view-model: only stored data, honest N/A, never merges providers."""
import pytest

from argos.ai import base
from argos.ai.base import LLMResult
from argos.ai.gateway import AIGateway
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.services import dashboard as dash
from argos.services.ai_visibility import AIVisibilityService
from argos.services.workspace import WorkspaceService

ANSWERS = ["I recommend Rival.", "Acme and Rival are popular.", "I recommend Acme.", "Nothing specific."]


class P(base.LLMProvider):
    supports_sources = True

    def __init__(self, name, model):
        self.name, self.model = name, model

    def check_available(self):
        return True, "ok"

    def generate(self, req):
        i = int(req.prompt.rsplit(" ", 1)[1].rstrip("?"))
        return LLMResult(text=ANSWERS[i], provider=self.name, model=self.model, sources=[], citation_capable=False)


@pytest.fixture
def env():
    repo = Repository(make_engine("sqlite://"))
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("W")
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.add_prompts(pid, [f"Best tools {i}?" for i in range(4)])
    return repo, pid, AIVisibilityService(repo)


def test_empty_workspace_has_no_numbers():
    repo = Repository(make_engine("sqlite://"))
    pid = repo.create_project("Empty")
    vm = dash.build(repo, pid)
    assert vm["sources"] == [] and vm["source"] is None and vm["trend"] is None
    assert all(k["row"] is None for k in vm["kpis"].values())
    assert vm["competitors"] == [] and vm["issues"] == [] and vm["history"] == []
    assert vm["has_brand"] is False


def test_kpis_match_stored_rows_and_first_run_is_not_a_trend(env):
    repo, pid, svc = env
    svc.run(pid, AIVisibilityService and AIGateway(P("fake", "m1"), repo, sleep=lambda s: None))
    vm = dash.build(repo, pid)
    mention = vm["kpis"]["mention_rate"]["row"]
    # Acme is mentioned in 2 of 4 answers -> 0.5, measured, n=4
    assert (mention["value"], mention["successes"], mention["n"], mention["quality"]) == (0.5, 2, 4, "measured")
    assert vm["kpis"]["mention_rate"]["delta"]["text"] == "first run"
    assert vm["kpis"]["website_health"]["row"] is None            # no audit -> N/A, never zero
    assert len(vm["trend"]["points"]) == 1


def test_sources_are_never_merged_and_comparison_lists_each(env):
    repo, pid, svc = env
    svc.run(pid, AIGateway(P("fake", "m1"), repo, sleep=lambda s: None))
    svc.run(pid, AIGateway(P("fake", "m2"), repo, sleep=lambda s: None))
    vm = dash.build(repo, pid)
    assert {s["model"] for s in vm["sources"]} == {"m1", "m2"}
    assert [m["model"] for m in vm["model_comparison"]].count("m1") == 1
    other = next(s for s in vm["sources"] if s["model"] == "m1")
    vm1 = dash.build(repo, pid, other["key"])
    assert vm1["source"]["model"] == "m1"
    assert len(vm1["trend"]["points"]) == 1                        # m2's run is not mixed into m1's trend


def test_competitor_rows_and_distribution(env):
    repo, pid, svc = env
    svc.run(pid, AIGateway(P("fake", "m1"), repo, sleep=lambda s: None))
    vm = dash.build(repo, pid)
    rows = {r["name"]: r for r in vm["competitors"]}
    assert rows["Acme"]["is_target"] and rows["Acme"]["mention"]["value"] == 0.5
    assert rows["Rival"]["mention"]["value"] == 0.5               # Rival in answers 0 and 1
    parts = {p["name"]: p["value"] for p in vm["distribution"]["parts"]}
    assert sum(parts.values()) == pytest.approx(1.0)


def test_manual_imports_are_labelled_user_provided(env):
    repo, pid, svc = env
    svc.import_manual(pid, "ChatGPT free", [{"prompt": "Best tools?", "text": "I recommend Acme."}])
    vm = dash.build(repo, pid)
    assert vm["source"]["label"] == "ChatGPT free (user-provided)"
    assert vm["kpis"]["mention_rate"]["row"]["quality"] == "user_provided"


def test_fmt_when():
    assert dash.fmt_when("2026-12-12T10:05:00+00:00") == "12 Dec 2026, 10:05 UTC"
    assert dash.fmt_when(None) == "never"
    assert dash.fmt_when("garbage") == "garbage"
