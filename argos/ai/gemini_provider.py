"""Google Gemini via the official ``google-genai`` SDK (optional dependency, imported lazily).

* The API key comes from the environment; it is never logged or stored.
* ``grounding=True`` enables Google Search grounding, which is what makes source links available. Without it the
  call is marked ``citation_capable=False`` so citation rate is N/A rather than a false zero.
* Grounding URLs are often redirect links on a Google host. ARGOS never treats that host as the cited site; it uses
  the chunk's ``domain`` (or a domain-looking ``title``) when present, and otherwise leaves the site unknown.
* Cost is computed only if the user configured per-million-token prices; otherwise it is None (unknown).
* Live behaviour could not be tested in the development sandbox (no key/network): the SDK boundary is covered with
  fakes. See README "What is and is not verified".
"""
from __future__ import annotations

import re
import time
from typing import Any, Optional

from .base import (AUTH, BAD_RESPONSE, BLOCKED, CONFIG, NETWORK, QUOTA, RATE_LIMIT, SERVER, TIMEOUT, AIError, LLMProvider, LLMRequest,
                   LLMResult)


_KEY_RX = re.compile(r"AIza[0-9A-Za-z_\-]{20,}|(?i:key|token|bearer)[=:\s]+[0-9A-Za-z_\-.]{24,}")


def _redact(msg: str) -> str:
    """Never let anything key-shaped reach the UI, the logs or the database."""
    return _KEY_RX.sub("[redacted]", msg)


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str, *, price_in_per_m: Optional[float] = None, price_out_per_m: Optional[float] = None,
                 timeout_s: float = 120.0, client: Any = None):
        self.model = model
        self._key = api_key
        self._client = client
        self.price_in, self.price_out = price_in_per_m, price_out_per_m
        self.timeout_s = timeout_s
        self.supports_sources = True

    def _get_client(self):
        if self._client is None:
            if not self._key:
                raise AIError(CONFIG, "GEMINI_API_KEY is not set")
            try:
                from google import genai
            except ImportError as e:
                raise AIError(CONFIG, "The 'google-genai' package is not installed (pip install google-genai)") from e
            self._client = genai.Client(api_key=self._key)
        return self._client

    def check_available(self) -> tuple[bool, str]:
        if not self._key and self._client is None:
            return False, "GEMINI_API_KEY is not set."
        try:
            import google.genai  # noqa: F401
        except ImportError:
            if self._client is None:
                return False, "Package 'google-genai' is not installed."
        return True, "configured (key present; not verified without a request)"

    def _cost(self, tin: Optional[int], tout: Optional[int]) -> Optional[float]:
        if self.price_in is None or self.price_out is None or tin is None or tout is None:
            return None
        return (tin * self.price_in + tout * self.price_out) / 1_000_000

    @staticmethod
    def _map_error(e: Exception) -> AIError:
        code = getattr(e, "code", None) or getattr(e, "status_code", None)
        msg = _redact(str(e))[:300]
        low = msg.lower()
        if code == 429 or "resource_exhausted" in low or "quota" in low:
            kind = QUOTA if "quota" in low and "per day" in low else RATE_LIMIT
            return AIError(kind, "Gemini rate limit or quota reached. " + ("Free-tier daily quota may be exhausted." if kind == QUOTA else "Try again shortly."))
        if code in (401, 403) or "api key" in low or "permission" in low:
            return AIError(AUTH, "Gemini rejected the API key or permissions")
        if code == 400:
            return AIError(BAD_RESPONSE, "Gemini rejected the request: " + msg)
        if code == 404:
            return AIError(CONFIG, "Gemini model not found; check GEMINI_MODEL")
        if isinstance(code, int) and code >= 500:
            return AIError(SERVER, f"Gemini server error {code}")
        if "timeout" in low or "timed out" in low:
            return AIError(TIMEOUT, "Gemini request timed out")
        return AIError(NETWORK, "Gemini request failed: " + msg)

    def generate(self, req: LLMRequest) -> LLMResult:
        client = self._get_client()
        cfg: dict = {}
        if req.temperature is not None:
            cfg["temperature"] = req.temperature
        if req.max_output_tokens:
            cfg["max_output_tokens"] = req.max_output_tokens
        if req.system:
            cfg["system_instruction"] = req.system
        if req.grounding:
            try:
                from google.genai import types
                cfg["tools"] = [types.Tool(google_search=types.GoogleSearch())]
            except ImportError:
                cfg["tools"] = [{"google_search": {}}]
        t0 = time.monotonic()
        try:
            resp = client.models.generate_content(model=self.model, contents=req.prompt, config=cfg or None)
        except Exception as e:  # SDK raises its own error types; map them
            raise self._map_error(e) from e
        latency = int((time.monotonic() - t0) * 1000)

        try:
            text = getattr(resp, "text", None)
        except Exception:               # some SDK versions raise when a candidate has no text parts
            text = None
        cands = getattr(resp, "candidates", None) or []
        finish = str(getattr(cands[0], "finish_reason", "")) if cands else ""
        if not text:
            blocked = getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)
            fu = finish.upper()
            if blocked or any(k in fu for k in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII", "RECITATION")):
                raise AIError(BLOCKED, "Gemini declined to answer this prompt (safety filter)")
            if "MAX_TOKENS" in fu:
                raise AIError(BAD_RESPONSE, "Gemini used the whole output limit before writing an answer (thinking models spend it too). Raise the output limit and retry.")
            raise AIError(BAD_RESPONSE, "Gemini returned an empty answer")
        sources = self._sources(cands) if req.grounding else []
        um = getattr(resp, "usage_metadata", None)
        tin = getattr(um, "prompt_token_count", None)
        tout = getattr(um, "candidates_token_count", None)
        return LLMResult(text=text, provider=self.name, model=self.model, tokens_in=tin, tokens_out=tout, latency_ms=latency,
                         sources=sources, citation_capable=bool(req.grounding), cost_usd=self._cost(tin, tout), finish_reason=finish)

    @staticmethod
    def _sources(cands) -> list[dict]:
        out, seen = [], set()
        gm = getattr(cands[0], "grounding_metadata", None) if cands else None
        for ch in (getattr(gm, "grounding_chunks", None) or []):
            web = getattr(ch, "web", None)
            if web is None:
                continue
            uri = getattr(web, "uri", "") or ""
            title = getattr(web, "title", "") or ""
            dom = getattr(web, "domain", "") or (title if "." in title and " " not in title else "")
            key = (uri, dom)
            if key in seen or not (uri or dom):
                continue
            seen.add(key)
            out.append({"url": uri, "title": title, "domain": dom})
        return out
