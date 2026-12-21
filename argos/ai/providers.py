"""Builds the configured providers and reports availability honestly (never pretends a provider works)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import httpx

from ..config import Settings
from .base import AIError, LLMProvider
from .gemini_provider import GeminiProvider
from .ollama_provider import OllamaProvider


@dataclass
class ProviderStatus:
    name: str
    label: str
    model: str
    available: bool
    reason: str
    supports_sources: bool
    provider: Optional[LLMProvider] = None


def build_providers(settings: Settings, *, ollama_transport: Optional[httpx.BaseTransport] = None, gemini_client=None,
                    probe: bool = True) -> dict[str, ProviderStatus]:
    """``probe`` contacts the local Ollama server (a cheap GET, no quota). Gemini is never probed (that would spend quota)."""
    out: dict[str, ProviderStatus] = {}
    try:
        ol = OllamaProvider(settings.ollama_host, settings.ollama_model, timeout_s=settings.ai_timeout_s, transport=ollama_transport)
        ok, why = ol.check_available() if probe else (True, "not probed")
        out["ollama"] = ProviderStatus("ollama", "Ollama (local)", settings.ollama_model, ok, why, False, ol if ok else None)
    except AIError as e:
        out["ollama"] = ProviderStatus("ollama", "Ollama (local)", settings.ollama_model, False, str(e), False, None)
    gm = GeminiProvider(settings.gemini_api_key, settings.gemini_model, price_in_per_m=settings.gemini_price_in_per_m,
                        price_out_per_m=settings.gemini_price_out_per_m, timeout_s=settings.ai_timeout_s, client=gemini_client)
    ok, why = gm.check_available()
    out["gemini"] = ProviderStatus("gemini", "Google Gemini", settings.gemini_model, ok, why, True, gm if ok else None)
    return out
