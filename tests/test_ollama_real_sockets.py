"""Ollama provider over REAL TCP sockets (no httpx mock transport).

These are not live-Ollama tests: the 'server' is a tiny local socket server that I wrote. They prove the unavailable-server and
timeout behaviour of the real network stack. Nothing here claims that a real Ollama server was exercised.
"""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from argos.ai import base
from argos.ai.base import AIError, LLMRequest
from argos.ai.ollama_provider import OllamaProvider


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class BlackHole:
    """Accepts TCP connections and never answers (a hung server)."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.conns = []
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        while True:
            try:
                c, _ = self.sock.accept()
                self.conns.append(c)
            except OSError:
                return

    def close(self):
        self.sock.close()
        for c in self.conns:
            c.close()


def test_connection_refused_is_network_error_and_unavailable():
    p = OllamaProvider(f"http://127.0.0.1:{closed_port()}", "llama3.2", timeout_s=5)
    with pytest.raises(AIError) as ei:
        p.generate(LLMRequest("hi"))
    assert ei.value.kind == base.NETWORK and "ollama serve" in str(ei.value)
    ok, why = p.check_available()
    assert ok is False and "not reachable" in why and "ollama serve" in why
    with pytest.raises(AIError):
        p.list_models()


def test_hung_server_times_out_within_the_configured_time():
    bh = BlackHole()
    try:
        p = OllamaProvider(f"http://127.0.0.1:{bh.port}", "llama3.2", timeout_s=1.0)
        t0 = time.monotonic()
        with pytest.raises(AIError) as ei:
            p.generate(LLMRequest("hi"))
        elapsed = time.monotonic() - t0
        assert ei.value.kind == base.TIMEOUT and "1s" in str(ei.value)
        assert 0.8 <= elapsed < 4.0, elapsed
        t0 = time.monotonic()
        ok, _ = p.check_available()                            # the availability probe has its own 3 s cap
        assert ok is False and time.monotonic() - t0 < 5.0
    finally:
        bh.close()


class _Api(BaseHTTPRequestHandler):
    """Speaks the documented Ollama REST shape. A local stand-in, NOT Ollama."""
    models = ["mistral:7b", "llama3.2:latest"]

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/api/tags":
            body = json.dumps({"models": [{"name": n} for n in self.models]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n))
        if req["model"] not in self.models and req["model"] + ":latest" not in self.models:
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps({"message": {"role": "assistant", "content": "Acme is great."}, "done": True, "done_reason": "stop",
                           "prompt_eval_count": 9, "eval_count": 4}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def api():
    srv = HTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_model_discovery_and_generate_over_real_http(api):
    p = OllamaProvider(api, "llama3.2")
    assert p.list_models() == ["llama3.2:latest", "mistral:7b"]
    assert p.check_available() == (True, "ready")
    r = p.generate(LLMRequest("hi"))
    assert (r.text, r.tokens_in, r.tokens_out, r.cost_usd) == ("Acme is great.", 9, 4, 0.0)


def test_missing_model_message_lists_installed_models(api):
    ok, why = OllamaProvider(api, "qwen3").check_available()
    assert ok is False and "qwen3" in why and "mistral:7b" in why and "ollama pull qwen3" in why
    with pytest.raises(AIError) as ei:
        OllamaProvider(api, "qwen3").generate(LLMRequest("hi"))
    assert ei.value.kind == base.CONFIG
