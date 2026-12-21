"""AI layer: providers (fake transports/clients only: no live Gemini/Ollama calls are made), limiter, cache, gateway."""
import json
import threading
import time
from types import SimpleNamespace as NS

import httpx
import pytest

from argos.ai import base
from argos.ai.base import AIError, LLMRequest, source_host
from argos.ai.gateway import AIGateway, RunBudget, cache_key
from argos.ai.gemini_provider import GeminiProvider
from argos.ai.ollama_provider import OllamaProvider
from argos.ai.providers import build_providers
from argos.ai.rate_limit import SlidingWindowLimiter, limiter_for
from argos.config import Settings
from argos.database.engine import make_engine
from argos.database.repository import Repository


# ------------------------------------------------------------------ source_host
@pytest.mark.parametrize("src,expected", [
    ({"url": "https://www.Acme.com/a"}, "www.acme.com"),
    ("https://blog.acme.com/x", "blog.acme.com"),
    ({"url": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc", "domain": "acme.com"}, "acme.com"),
    ({"url": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"}, None),     # redirect host is never "the site"
    ({"url": "https://vertexaisearch.cloud.google.com/x", "domain": "not a domain"}, None),
    ({"url": "not a url"}, None), ({}, None), (None, None), ({"url": None}, None), (42, None),
])
def test_source_host(src, expected):
    assert source_host(src) == expected


# ------------------------------------------------------------------ limiter
class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_limiter_blocks_exactly_when_window_full():
    c = Clock()
    lim = SlidingWindowLimiter(3, 60, clock=c.now, sleep=c.sleep)
    for _ in range(3):
        assert lim.acquire() == 0
    c.t = 10
    assert lim.acquire() == pytest.approx(50)            # 4th call must wait until the first leaves the window (t=60)
    assert c.slept == [pytest.approx(50)]
    assert lim.in_window() == 1                          # the three t=0 calls have all left the window; only the new one remains


def test_limiter_refuses_waits_longer_than_allowed_and_validates_args():
    c = Clock()
    lim = SlidingWindowLimiter(1, 60, clock=c.now, sleep=c.sleep)
    lim.acquire()
    with pytest.raises(AIError) as e:
        lim.acquire(max_wait_s=10)
    assert e.value.kind == base.RATE_LIMIT and c.slept == []
    for bad in ((0, 60), (1, 0)):
        with pytest.raises(ValueError):
            SlidingWindowLimiter(*bad)


def test_limiter_is_thread_safe_real_clock():
    lim = SlidingWindowLimiter(3, 0.3)
    stamps, lock = [], threading.Lock()

    def worker():
        lim.acquire()
        with lock:
            stamps.append(time.monotonic())
    ts = [threading.Thread(target=worker) for _ in range(9)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    stamps.sort()
    assert len(stamps) == 9
    for i in range(len(stamps) - 3):                     # never more than 3 calls inside any 0.3 s window
        assert stamps[i + 3] - stamps[i] >= 0.27


def test_limiter_registry_returns_same_instance():
    assert limiter_for("p", 5) is limiter_for("p", 5) and limiter_for("p", 5) is not limiter_for("p", 6)


# ------------------------------------------------------------------ Ollama (mock transport)
def ollama(handler, model="llama3.2"):
    return OllamaProvider("http://127.0.0.1:11434", model, transport=httpx.MockTransport(handler))


def test_ollama_success_tokens_and_request_shape():
    seen = {}

    def h(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"message": {"content": "Hello"}, "prompt_eval_count": 12, "eval_count": 5, "done_reason": "stop"})
    r = ollama(h).generate(LLMRequest("hi", system="be brief", temperature=0.2, max_output_tokens=50))
    assert (r.text, r.provider, r.model, r.tokens_in, r.tokens_out, r.cost_usd) == ("Hello", "ollama", "llama3.2", 12, 5, 0.0)
    assert r.citation_capable is False and r.sources == []
    assert seen["messages"] == [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]
    assert seen["stream"] is False and seen["options"] == {"temperature": 0.2, "num_predict": 50}


@pytest.mark.parametrize("handler,kind", [
    (lambda r: httpx.Response(404), base.CONFIG),
    (lambda r: httpx.Response(401), base.AUTH),
    (lambda r: httpx.Response(503), base.SERVER),
    (lambda r: httpx.Response(400), base.BAD_RESPONSE),
    (lambda r: httpx.Response(200, text="not json"), base.BAD_RESPONSE),
    (lambda r: httpx.Response(200, json={"nope": 1}), base.BAD_RESPONSE),
])
def test_ollama_error_mapping(handler, kind):
    with pytest.raises(AIError) as e:
        ollama(handler).generate(LLMRequest("x"))
    assert e.value.kind == kind


def test_ollama_network_and_timeout_errors():
    def boom(kind):
        def h(req):
            raise kind("x")
        return h
    with pytest.raises(AIError) as e:
        ollama(boom(httpx.ConnectError)).generate(LLMRequest("x"))
    assert e.value.kind == base.NETWORK and e.value.retryable
    with pytest.raises(AIError) as e:
        ollama(boom(httpx.ReadTimeout)).generate(LLMRequest("x"))
    assert e.value.kind == base.TIMEOUT


def test_ollama_availability_checks_server_and_model():
    ok = ollama(lambda r: httpx.Response(200, json={"models": [{"name": "llama3.2:latest"}]}))
    assert ok.check_available() == (True, "ready")
    missing = ollama(lambda r: httpx.Response(200, json={"models": [{"name": "mistral:7b"}]}))
    assert missing.check_available()[0] is False and "ollama pull llama3.2" in missing.check_available()[1]
    down = ollama(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x")))
    assert down.check_available()[0] is False and "not reachable" in down.check_available()[1]


@pytest.mark.parametrize("host", ["ftp://x", "http://user:pw@host", "file:///etc/passwd", "localhost", ""])
def test_ollama_rejects_unsafe_hosts(host):
    with pytest.raises(AIError):
        OllamaProvider(host, "m")


# ------------------------------------------------------------------ Gemini (fake SDK client)
class FakeGenAI:
    def __init__(self, response=None, exc=None):
        self.response, self.exc, self.calls = response, exc, []
        self.models = NS(generate_content=self._gen)

    def _gen(self, model, contents, config=None):
        self.calls.append(dict(model=model, contents=contents, config=config))
        if self.exc:
            raise self.exc
        return self.response


def gresp(text="Answer", chunks=(), tin=10, tout=20, finish="STOP"):
    gm = NS(grounding_chunks=[NS(web=NS(**c)) for c in chunks]) if chunks else None
    return NS(text=text, candidates=[NS(finish_reason=finish, grounding_metadata=gm)], usage_metadata=NS(prompt_token_count=tin, candidates_token_count=tout),
              prompt_feedback=None)


class APIErr(Exception):
    def __init__(self, code, msg="x"):
        super().__init__(msg)
        self.code = code


def test_gemini_plain_call_not_citation_capable_and_cost_unknown_without_prices():
    c = FakeGenAI(gresp())
    r = GeminiProvider("k", "gemini-x", client=c).generate(LLMRequest("q", system="sys", temperature=0.5, max_output_tokens=99))
    assert (r.text, r.provider, r.model, r.tokens_in, r.tokens_out) == ("Answer", "gemini", "gemini-x", 10, 20)
    assert r.citation_capable is False and r.sources == [] and r.cost_usd is None              # never a guessed price
    cfg = c.calls[0]["config"]
    assert cfg["temperature"] == 0.5 and cfg["max_output_tokens"] == 99 and cfg["system_instruction"] == "sys" and "tools" not in cfg


def test_gemini_cost_only_with_configured_prices():
    p = GeminiProvider("k", "m", client=FakeGenAI(gresp(tin=1_000_000, tout=500_000)), price_in_per_m=0.10, price_out_per_m=0.40)
    assert p.generate(LLMRequest("q")).cost_usd == pytest.approx(0.10 + 0.20)
    p2 = GeminiProvider("k", "m", client=FakeGenAI(gresp()), price_in_per_m=0.1)            # only one price: unknown
    assert p2.generate(LLMRequest("q")).cost_usd is None


def test_gemini_grounding_sources_and_redirect_handling():
    chunks = [dict(uri="https://vertexaisearch.cloud.google.com/grounding-api-redirect/1", title="acme.com"),
              dict(uri="https://vertexaisearch.cloud.google.com/grounding-api-redirect/2", title="Some Article Title"),
              dict(uri="https://rival.io/p", title="Rival page", domain=""),
              dict(uri="https://rival.io/p", title="Rival page", domain="")]              # duplicate
    r = GeminiProvider("k", "m", client=FakeGenAI(gresp(chunks=chunks))).generate(LLMRequest("q", grounding=True))
    assert r.citation_capable is True and len(r.sources) == 3
    assert [source_host(s) for s in r.sources] == ["acme.com", None, "rival.io"]              # title-as-domain used; unknown stays unknown


def test_gemini_grounding_without_any_sources_is_still_citation_capable_with_empty_list():
    r = GeminiProvider("k", "m", client=FakeGenAI(gresp())).generate(LLMRequest("q", grounding=True))
    assert r.citation_capable is True and r.sources == []              # capable: "cited: false" is a real measurement


@pytest.mark.parametrize("code,kind", [(429, base.RATE_LIMIT), (401, base.AUTH), (403, base.AUTH), (400, base.BAD_RESPONSE),
                                        (404, base.CONFIG), (503, base.SERVER)])
def test_gemini_error_mapping(code, kind):
    with pytest.raises(AIError) as e:
        GeminiProvider("k", "m", client=FakeGenAI(exc=APIErr(code))).generate(LLMRequest("q"))
    assert e.value.kind == kind


def test_gemini_daily_quota_and_timeout_mapping():
    with pytest.raises(AIError) as e:
        GeminiProvider("k", "m", client=FakeGenAI(exc=APIErr(429, "Quota exceeded for requests per day"))).generate(LLMRequest("q"))
    assert e.value.kind == base.QUOTA and not e.value.retryable
    with pytest.raises(AIError) as e:
        GeminiProvider("k", "m", client=FakeGenAI(exc=RuntimeError("Request timed out"))).generate(LLMRequest("q"))
    assert e.value.kind == base.TIMEOUT


def test_gemini_blocked_and_empty_responses():
    blocked = NS(text=None, candidates=[NS(finish_reason="SAFETY", grounding_metadata=None)], usage_metadata=None, prompt_feedback=None)
    with pytest.raises(AIError) as e:
        GeminiProvider("k", "m", client=FakeGenAI(blocked)).generate(LLMRequest("q"))
    assert e.value.kind == base.BLOCKED
    empty = NS(text="", candidates=[], usage_metadata=None, prompt_feedback=None)
    with pytest.raises(AIError) as e:
        GeminiProvider("k", "m", client=FakeGenAI(empty)).generate(LLMRequest("q"))
    assert e.value.kind == base.BAD_RESPONSE


def test_gemini_missing_key_is_a_clear_config_error_and_key_never_in_repr():
    p = GeminiProvider("", "m")
    assert p.check_available()[0] is False
    with pytest.raises(AIError) as e:
        p.generate(LLMRequest("q"))
    assert e.value.kind == base.CONFIG and "GEMINI_API_KEY" in str(e.value)
    assert "secret-key" not in repr(GeminiProvider("secret-key", "m")) and "secret-key" not in str(GeminiProvider("secret-key", "m").__dict__.get("model"))


# ------------------------------------------------------------------ gateway
class Fake(base.LLMProvider):
    name, model, supports_sources = "fake", "f1", False

    def __init__(self, script=None):
        self.script, self.calls = list(script or []), 0

    def check_available(self):
        return True, "ok"

    def generate(self, req):
        self.calls += 1
        item = self.script.pop(0) if self.script else None
        if isinstance(item, AIError):
            raise item
        return base.LLMResult(text=item or f"answer {self.calls}", provider=self.name, model=self.model, tokens_in=1, tokens_out=2)


@pytest.fixture
def repo():
    e = make_engine("sqlite://")
    yield Repository(e)
    e.dispose()


def gw(repo, provider=None, **kw):
    sleeps = []
    g = AIGateway(provider or Fake(), repo, sleep=sleeps.append, **kw)
    g.slept = sleeps
    return g


def test_cache_off_never_reads_or_writes(repo):
    g = gw(repo)
    a, b = g.generate(LLMRequest("q")), g.generate(LLMRequest("q"))
    assert (a.source, b.source) == ("live", "live") and g.provider.calls == 2 and repo.cache_size() == 0


def test_cache_readwrite_second_call_is_free(repo):
    g = gw(repo)
    first = g.generate(LLMRequest("q"), cache="readwrite")
    second = g.generate(LLMRequest("q"), cache="readwrite")
    assert (first.source, second.source) == ("live", "cache") and g.provider.calls == 1
    assert second.result.text == first.result.text and second.result.cost_usd == 0.0
    assert g.calls_today() == 1                                    # cache hit is not counted against the daily cap
    b = RunBudget(5)
    g.generate(LLMRequest("q"), budget=b, cache="read")
    assert b.used == 0                                              # nor against a run budget


def test_cache_read_mode_does_not_write(repo):
    g = gw(repo)
    g.generate(LLMRequest("q"), cache="read")
    assert repo.cache_size() == 0


def test_cache_key_depends_on_every_parameter():
    base_req = LLMRequest("q", system="s", temperature=0.2, max_output_tokens=10, grounding=False)
    k = cache_key("p", "m", base_req)
    variants = [cache_key("p2", "m", base_req), cache_key("p", "m2", base_req), cache_key("p", "m", LLMRequest("q2", "s", 0.2, 10, False)),
                cache_key("p", "m", LLMRequest("q", "s2", 0.2, 10, False)), cache_key("p", "m", LLMRequest("q", "s", 0.3, 10, False)),
                cache_key("p", "m", LLMRequest("q", "s", 0.2, 11, False)), cache_key("p", "m", LLMRequest("q", "s", 0.2, 10, True))]
    assert len({k, *variants}) == 8 and len(k) == 64


def test_run_budget_enforced_and_counts_calls(repo):
    g = gw(repo)
    b = RunBudget(2)
    g.generate(LLMRequest("a"), budget=b)
    g.generate(LLMRequest("b"), budget=b)
    with pytest.raises(AIError) as e:
        g.generate(LLMRequest("c"), budget=b)
    assert e.value.kind == base.BUDGET and g.provider.calls == 2 and b.used == 2


def test_daily_cap_persists_across_gateway_instances_and_resets_next_day(repo):
    from datetime import datetime, timedelta, timezone
    day1 = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
    g1 = AIGateway(Fake(), repo, max_requests_per_day=2, now=lambda: day1, sleep=lambda s: None)
    g1.generate(LLMRequest("a"))
    g1.generate(LLMRequest("b"))
    g2 = AIGateway(Fake(), repo, max_requests_per_day=2, now=lambda: day1, sleep=lambda s: None)      # "restart": new object, same DB
    assert g2.calls_today() == 2 and g2.remaining_today() == 0
    with pytest.raises(AIError) as e:
        g2.generate(LLMRequest("c"))
    assert e.value.kind == base.QUOTA and g2.provider.calls == 0
    g3 = AIGateway(Fake(), repo, max_requests_per_day=2, now=lambda: day1 + timedelta(days=1), sleep=lambda s: None)
    assert g3.calls_today() == 0
    g3.generate(LLMRequest("c"))


def test_retries_transient_errors_with_exponential_backoff(repo):
    p = Fake([AIError(base.RATE_LIMIT, "429"), AIError(base.SERVER, "500"), "finally"])
    g = gw(repo, p, backoff_base_s=2.0)
    r = g.generate(LLMRequest("q"))
    assert r.result.text == "finally" and r.attempts == 3 and g.slept == [2.0, 4.0]
    assert g.calls_today() == 3                                     # every attempt counts against the daily cap


def test_retry_after_is_honoured(repo):
    g = gw(repo, Fake([AIError(base.RATE_LIMIT, "429", retry_after=7.5), "ok"]))
    g.generate(LLMRequest("q"))
    assert g.slept == [7.5]


@pytest.mark.parametrize("kind", [base.AUTH, base.CONFIG, base.BLOCKED, base.BAD_RESPONSE, base.QUOTA])
def test_non_transient_errors_are_not_retried(repo, kind):
    p = Fake([AIError(kind, "x"), "never"])
    g = gw(repo, p)
    with pytest.raises(AIError) as e:
        g.generate(LLMRequest("q"))
    assert e.value.kind == kind and p.calls == 1 and g.slept == []


def test_retries_are_bounded(repo):
    p = Fake([AIError(base.TIMEOUT, "t")] * 10)
    g = gw(repo, p, max_retries=2)
    with pytest.raises(AIError):
        g.generate(LLMRequest("q"))
    assert p.calls == 3


def test_retries_stop_when_budget_or_daily_cap_would_be_exceeded(repo):
    p = Fake([AIError(base.TIMEOUT, "t")] * 5)
    g = gw(repo, p, max_requests_per_day=2)
    with pytest.raises(AIError):
        g.generate(LLMRequest("q"))
    assert p.calls == 2
    p2 = Fake([AIError(base.TIMEOUT, "t")] * 5)
    b = RunBudget(1)
    with pytest.raises(AIError):
        gw(repo, p2).generate(LLMRequest("q"), budget=b)
    assert p2.calls == 1


def test_limiter_is_consulted_before_every_attempt(repo):
    class L:
        n = 0

        def acquire(self):
            L.n += 1
    g = AIGateway(Fake([AIError(base.TIMEOUT, "t"), "ok"]), repo, limiter=L(), sleep=lambda s: None)
    g.generate(LLMRequest("q"))
    assert L.n == 2


def test_invalid_cache_mode_rejected(repo):
    with pytest.raises(ValueError):
        gw(repo).generate(LLMRequest("q"), cache="always")


# ------------------------------------------------------------------ provider registry
def test_build_providers_reports_availability_honestly():
    s = Settings()
    up = httpx.MockTransport(lambda r: httpx.Response(200, json={"models": [{"name": "llama3.2:latest"}]}))
    st = build_providers(s, ollama_transport=up)
    assert st["ollama"].available and st["ollama"].provider is not None
    assert not st["gemini"].available and "GEMINI_API_KEY" in st["gemini"].reason and st["gemini"].provider is None
    down = httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x")))
    st = build_providers(s, ollama_transport=down)
    assert not st["ollama"].available and "ollama serve" in st["ollama"].reason
    st = build_providers(Settings(gemini_api_key="k"), ollama_transport=down, gemini_client=object())
    assert st["gemini"].available and st["gemini"].supports_sources and not st["ollama"].supports_sources
    assert "k" not in repr(st["gemini"].reason).replace("key", "")        # reason text never contains the secret
