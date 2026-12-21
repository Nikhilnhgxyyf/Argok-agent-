"""The real 'rerun_prompts' executor, driven by a deterministic fake provider (this is not a live provider test)."""
from types import SimpleNamespace

import pytest

from argos import config as C
from argos.ai.gateway import AIGateway
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.services import agents as A
from argos.services.agent_exec import build_executors
from argos.services.workspace import WorkspaceService
from tests.test_agents_spend import Clock, seed_drift
from tests.test_score_diff import GOOD, provider


@pytest.fixture()
def env(tmp_path):
    repo = Repository(make_engine(f"sqlite:///{tmp_path / 'x.db'}"))
    pid = WorkspaceService(repo).create_workspace("W")
    ws = WorkspaceService(repo)
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_prompts(pid, [f"Best tools {i}?" for i in range(3)])
    return repo, pid


def runner(repo, **caps):
    s = C.load_settings({"ARGOS_TIER": "scale", **{k: str(v) for k, v in caps.items()}}, load_env_file=False)
    prov = SimpleNamespace(available=True, supports_sources=False, label="Fake", model="m1", reason="")
    fake = {"fake": prov}
    make_gw = lambda name: AIGateway(provider(GOOD, "https://acme.com/a"), repo, sleep=lambda x: None)  # noqa: E731
    return A.AgentRunner(repo, s, executors=build_executors(repo, s, make_gw, lambda: fake, lambda: None), clock=Clock())


def test_approved_rerun_creates_a_run_and_records_actual_requests(env):
    repo, pid = env
    r = runner(repo)
    ag = r.create_agent(pid, "refresh", "prompt_refresh")
    r.run_agent(ag)
    item = repo.list_approvals(pid)[0]
    assert item["est_requests"] == 3 and repo.list_runs(pid, "ai") == []
    r.approve(item["id"])
    out = r.execute(item["id"])
    assert out.status == A.EXECUTED and out.result["ok"] == 3 and out.result["requests_used"] == 3
    assert len(repo.list_runs(pid, "ai")) == 1
    u = r.guard.usage()
    assert u["requests"] == 3 and u["runs"] == 1 and u["unknown_cost_requests"] == 3     # fake provider reports no price -> NULL, not 0


def test_cap_blocks_rerun_before_any_request_is_made(env):
    repo, pid = env
    r = runner(repo, ARGOS_MONTHLY_REQUEST_CAP=5)
    ag = r.create_agent(pid, "refresh", "prompt_refresh")
    r.run_agent(ag)
    item = repo.list_approvals(pid)[0]
    r.guard.record_request(requests=4)                                         # something else used the allowance meanwhile
    r.approve(item["id"])
    out = r.execute(item["id"])
    assert out.status == A.FAILED and "cap" in out.message.lower()
    assert repo.list_runs(pid, "ai") == [] and r.guard.usage()["requests"] == 4
