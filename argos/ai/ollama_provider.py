"""Ollama (local, free). The host is configured by the user and trusted, so private/loopback addresses are expected here;
only http/https without credentials is accepted."""
from __future__ import annotations

import time
from typing import Optional
from urllib.parse import urlsplit

import httpx

from .base import AUTH, BAD_RESPONSE, CONFIG, NETWORK, SERVER, TIMEOUT, AIError, LLMProvider, LLMRequest, LLMResult


class OllamaProvider(LLMProvider):
    name = "ollama"
    supports_sources = False

    def __init__(self, host: str, model: str, *, timeout_s: float = 120.0, transport: Optional[httpx.BaseTransport] = None):
        sp = urlsplit(host)
        if sp.scheme not in ("http", "https") or not sp.hostname or sp.username or sp.password:
            raise AIError(CONFIG, "OLLAMA_HOST must be an http(s) URL without credentials, e.g. http://127.0.0.1:11434")
        self.host = f"{sp.scheme}://{sp.netloc}"
        self.model = model
        self.timeout_s = timeout_s
        self._client = httpx.Client(base_url=self.host, timeout=timeout_s, transport=transport, trust_env=False)

    def list_models(self) -> list[str]:
        """Model discovery: names installed on the server (GET /api/tags). Raises AIError(NETWORK) if the server is unreachable."""
        try:
            r = self._client.get("/api/tags", timeout=3.0)
            r.raise_for_status()
            return sorted(str(m.get("name", "")) for m in r.json().get("models", []) if m.get("name"))
        except (httpx.HTTPError, ValueError, AttributeError, TypeError) as e:
            raise AIError(NETWORK, f"Ollama is not reachable at {self.host}. Start it with `ollama serve`.") from e

    def check_available(self) -> tuple[bool, str]:
        try:
            names = self.list_models()
        except AIError as e:
            return False, str(e)
        if not any(n == self.model or n.split(":")[0] == self.model.split(":")[0] and ":" not in self.model for n in names):
            have = f" Installed: {', '.join(names[:6])}. Set OLLAMA_MODEL to one of them, or" if names else ""
            return False, f"Model '{self.model}' is not installed.{have} Run `ollama pull {self.model}`."
        return True, "ready"

    def generate(self, req: LLMRequest) -> LLMResult:
        messages = ([{"role": "system", "content": req.system}] if req.system else []) + [{"role": "user", "content": req.prompt}]
        options: dict = {}
        if req.temperature is not None:
            options["temperature"] = req.temperature
        if req.max_output_tokens:
            options["num_predict"] = req.max_output_tokens
        t0 = time.monotonic()
        try:
            r = self._client.post("/api/chat", json={"model": self.model, "messages": messages, "stream": False, "options": options})
        except httpx.TimeoutException as e:
            raise AIError(TIMEOUT, f"Ollama did not answer within {self.timeout_s:g}s") from e
        except httpx.HTTPError as e:
            raise AIError(NETWORK, f"Ollama is not reachable at {self.host}. Start it with `ollama serve`.") from e
        if r.status_code == 404:
            raise AIError(CONFIG, f"Model '{self.model}' not found. Run `ollama pull {self.model}`.")
        if r.status_code in (401, 403):
            raise AIError(AUTH, "Ollama rejected the request")
        if r.status_code >= 500:
            raise AIError(SERVER, f"Ollama server error {r.status_code}")
        if r.status_code >= 400:
            raise AIError(BAD_RESPONSE, f"Ollama returned HTTP {r.status_code}")
        try:
            data = r.json()
            text = data["message"]["content"]
        except (ValueError, KeyError, TypeError) as e:
            raise AIError(BAD_RESPONSE, "Unexpected response format from Ollama") from e
        return LLMResult(text=text or "", provider=self.name, model=self.model, tokens_in=data.get("prompt_eval_count"),
                         tokens_out=data.get("eval_count"), latency_ms=int((time.monotonic() - t0) * 1000), sources=[],
                         citation_capable=False, cost_usd=0.0, finish_reason=str(data.get("done_reason", "")))
