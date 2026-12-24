"""Gemini provider against the REAL google-genai SDK with only the HTTP transport replaced by httpx.MockTransport.

This is NOT a live test: no request reaches Google. It proves that (a) our provider works with the installed SDK's real request
building / response parsing / exception classes, using REST bodies shaped like Google's documented generateContent responses, and
(b) the API key is sent only as a header and never appears in messages, repr or logs.
"""
import json
import logging

import httpx
import pytest

genai = pytest.importorskip("google.genai")
from google.genai import errors, types  # noqa: E402

from argos.ai import base  # noqa: E402
from argos.ai.base import AIError, LLMRequest  # noqa: E402
from argos.ai.gemini_provider import GeminiProvider  # noqa: E402

KEY = "TEST-KEY-sentinel-9f8e7d"


def make(handler, **kw):
    client = genai.Client(api_key=KEY, http_options=types.HttpOptions(httpx_client=httpx.Client(transport=httpx.MockTransport(handler))))
    return GeminiProvider(KEY, "gemini-3.6-flash", client=client, **kw)


def ok_body(text="Acme is a good choice.", grounded=False):
    cand = {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
    if grounded:
        cand["groundingMetadata"] = {
            "webSearchQueries": ["best email tools"],
            "groundingChunks": [{"web": {"uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC", "title": "acme.com"}},
                                {"web": {"uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/XyZ", "title": "Review site"}}],
            "groundingSupports": [{"segment": {"startIndex": 0, "endIndex": 10}, "groundingChunkIndices": [0]}]}
    return {"candidates": [cand], "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 7, "totalTokenCount": 18}}


def test_request_shape_key_header_and_response_parsing():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["headers"], seen["body"] = str(req.url), dict(req.headers), json.loads(req.content)
        return httpx.Response(200, json=ok_body())
    p = make(handler, price_in_per_m=1.0, price_out_per_m=2.0)
    res = p.generate(LLMRequest("What is best?", system="Be brief.", temperature=0.2, max_output_tokens=50))
    assert "models/gemini-3.6-flash:generateContent" in seen["url"]
    assert KEY not in seen["url"] and seen["headers"].get("x-goog-api-key") == KEY      # header only, never in the URL
    assert seen["body"]["generationConfig"]["maxOutputTokens"] == 50 and seen["body"]["generationConfig"]["temperature"] == 0.2
    assert "systemInstruction" in seen["body"] and "tools" not in seen["body"]
    assert (res.text, res.tokens_in, res.tokens_out, res.citation_capable, res.sources) == ("Acme is a good choice.", 11, 7, False, [])
    assert res.cost_usd == pytest.approx((11 * 1.0 + 7 * 2.0) / 1e6)


def test_grounding_tool_sent_and_citations_parsed():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=ok_body(grounded=True))
    res = make(handler).generate(LLMRequest("q", grounding=True))
    assert seen["body"]["tools"] == [{"googleSearch": {}}]
    assert res.citation_capable is True and len(res.sources) == 2
    assert res.sources[0]["domain"] == "" or res.sources[0]["domain"] == "acme.com"
    from argos.security import source_host
    assert source_host(res.sources[0]) == "acme.com"                  # redirect host is not mistaken for the cited site
    assert source_host(res.sources[1]) in (None, "")                  # "Review site" is not domain-like -> unknown, not invented


@pytest.mark.parametrize("status,payload,kind", [
    (429, {"error": {"code": 429, "message": "Resource has been exhausted (e.g. check quota).", "status": "RESOURCE_EXHAUSTED"}}, base.RATE_LIMIT),
    (403, {"error": {"code": 403, "message": "API key not valid. Please pass a valid API key.", "status": "PERMISSION_DENIED"}}, base.AUTH),
    (400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}}, base.AUTH),
    (404, {"error": {"code": 404, "message": "models/nope is not found for API version v1beta", "status": "NOT_FOUND"}}, base.CONFIG),
    (500, {"error": {"code": 500, "message": "Internal error", "status": "INTERNAL"}}, base.SERVER),
    (503, {"error": {"code": 503, "message": "The model is overloaded.", "status": "UNAVAILABLE"}}, base.SERVER),
])
def test_real_sdk_exceptions_map_to_typed_errors_without_leaking_key(status, payload, kind, caplog):
    p = make(lambda req: httpx.Response(status, json=payload))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AIError) as ei:
            p.generate(LLMRequest("q"))
    assert ei.value.kind == kind, (status, ei.value.kind, str(ei.value))
    assert KEY not in str(ei.value) and KEY not in caplog.text and KEY not in repr(p) and KEY not in repr(ei.value)


def test_empty_and_blocked_answers():
    blocked = {"promptFeedback": {"blockReason": "SAFETY"}, "candidates": []}
    with pytest.raises(AIError) as ei:
        make(lambda r: httpx.Response(200, json=blocked)).generate(LLMRequest("q"))
    assert ei.value.kind == base.BLOCKED
    empty = {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "STOP"}]}
    with pytest.raises(AIError) as ei:
        make(lambda r: httpx.Response(200, json=empty)).generate(LLMRequest("q"))
    assert ei.value.kind == base.BAD_RESPONSE


def test_network_failure_maps_without_leaking_key():
    def boom(req):
        raise httpx.ConnectError("connection refused")
    with pytest.raises(AIError) as ei:
        make(boom).generate(LLMRequest("q"))
    assert ei.value.kind in (base.NETWORK, base.TIMEOUT) and KEY not in str(ei.value)
