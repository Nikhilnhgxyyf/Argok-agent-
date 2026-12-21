"""SafeFetcher tests: SSRF, redirect validation, DNS-rebinding pinning, size caps, TLS, pacing."""
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from argos.engines.http_client import SafeFetcher
from argos.security import validate_url

PUBLIC = "93.184.216.34"
OTHER_PUBLIC = "1.1.1.1"


def resolver_for(mapping, calls=None):
    def _r(host, port):
        if calls is not None:
            calls.append(host)
        v = mapping.get(host)
        if v is None:
            raise socket.gaierror("nx")
        return list(v() if callable(v) else v)
    return _r


def make(handler, mapping=None, **kw):
    mapping = mapping if mapping is not None else {"example.com": [PUBLIC], "other.com": [OTHER_PUBLIC]}
    seen = []

    def wrapped(request: httpx.Request):
        seen.append(request)
        return handler(request)

    f = SafeFetcher(user_agent="TestBot/1", min_delay=0, transport=httpx.MockTransport(wrapped),
                    resolver=resolver_for(mapping, kw.pop("calls", None)), sleep=lambda s: None, **kw)
    return f, seen


def html(body="<html><title>x</title></html>", status=200, headers=None):
    h = {"content-type": "text/html; charset=utf-8"}
    h.update(headers or {})
    return httpx.Response(status, content=body.encode(), headers=h)


# ----------------------------------------------------------------------------- SSRF
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/",
    "http://[::1]/", "file:///etc/passwd", "ftp://example.com/", "http://example.com:22/", "http://user:pw@example.com/",
])
def test_blocked_targets_never_reach_transport(url):
    f, seen = make(lambda r: html())
    res = f.get(url)
    assert res.error_kind == "blocked" and res.status == 0
    assert seen == []   # no request was ever made


def test_hostname_resolving_to_private_is_blocked():
    f, seen = make(lambda r: html(), mapping={"evil.com": ["10.1.1.1"]})
    res = f.get("http://evil.com/")
    assert res.error_kind == "blocked" and not seen


def test_redirect_to_private_ip_is_blocked():
    def h(req):
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
    f, seen = make(h)
    res = f.get("http://example.com/")
    assert res.error_kind == "blocked_redirect"
    assert len(seen) == 1                      # the metadata URL was never requested
    assert res.redirects == [("http://example.com/", 302)]


def test_redirect_to_localhost_name_and_file_scheme_blocked():
    for loc in ("http://localhost:8080/admin", "file:///etc/passwd", "http://[::1]/", "gopher://example.com/"):
        f, seen = make(lambda r, loc=loc: httpx.Response(301, headers={"location": loc}))
        res = f.get("http://example.com/")
        assert res.error_kind == "blocked_redirect", loc
        assert len(seen) == 1


def test_redirect_hostname_that_resolves_private_blocked():
    f, seen = make(lambda r: httpx.Response(302, headers={"location": "http://internal.corp/"}),
                   mapping={"example.com": [PUBLIC], "internal.corp": ["192.168.0.10"]})
    res = f.get("http://example.com/")
    assert res.error_kind == "blocked_redirect" and len(seen) == 1


def test_valid_redirects_followed_and_recorded():
    def h(req):
        host = req.headers["host"]
        if req.url.path == "/a":
            return httpx.Response(301, headers={"location": "https://other.com/b"})
        return html(f"<html>{host}</html>")
    f, seen = make(h)
    res = f.get("http://example.com/a")
    assert res.status == 200 and res.final_url == "https://other.com/b"
    assert res.redirects == [("http://example.com/a", 301)]
    assert "other.com" in res.text


def test_redirect_loop_and_chain_limit():
    f, seen = make(lambda r: httpx.Response(302, headers={"location": "/again"}), max_redirects=5)
    res = f.get("http://example.com/")
    assert res.error_kind == "too_many_redirects"
    assert len(seen) == 6


def test_relative_redirect_and_fragment_removed():
    def h(req):
        if req.url.path == "/start":
            return httpx.Response(302, headers={"location": "/next#frag"})
        return html()
    f, _ = make(h)
    assert f.get("http://example.com/start").final_url == "http://example.com/next"


# ----------------------------------------------------------------------------- DNS rebinding
def test_connection_is_pinned_to_validated_ip_not_reresolved():
    answers = iter([[PUBLIC], ["127.0.0.1"], ["127.0.0.1"]])   # rebinding: 2nd lookup would be loopback
    calls = []
    f, seen = make(lambda r: html(), mapping={"example.com": lambda: next(answers)}, calls=calls)
    res = f.get("http://example.com/")
    assert res.status == 200
    assert seen[0].url.host == PUBLIC                     # connected to the validated IP
    assert seen[0].headers["host"] == "example.com"        # virtual host preserved
    assert calls == ["example.com"]                        # resolved exactly once for the hop


def test_each_hop_pins_its_own_validated_ip():
    def h(req):
        if req.headers["host"] == "example.com":
            return httpx.Response(302, headers={"location": "http://other.com/"})
        return html()
    f, seen = make(h)
    f.get("http://example.com/")
    assert [r.url.host for r in seen] == [PUBLIC, OTHER_PUBLIC]


def test_ipv6_pinning_uses_bracketed_ip():
    f, seen = make(lambda r: html(), mapping={"example.com": ["2606:4700:4700::1111"]})
    f.get("http://example.com/")
    assert seen[0].url.host == "2606:4700:4700::1111"


def test_falls_back_to_next_validated_ip_on_connect_error():
    attempts = []

    def h(req):
        attempts.append(req.url.host)
        if req.url.host == PUBLIC:
            raise httpx.ConnectError("refused")
        return html()
    f, _ = make(h, mapping={"example.com": [PUBLIC, OTHER_PUBLIC]})
    assert f.get("http://example.com/").status == 200
    assert attempts == [PUBLIC, OTHER_PUBLIC]


# ----------------------------------------------------------------------------- size / time limits
def test_body_truncated_at_max_bytes():
    def chunks():
        for _ in range(100):
            yield b"a" * 1000
    # streamed body: no Content-Length header, so the cap must be enforced while reading
    f, _ = make(lambda r: httpx.Response(200, content=chunks(), headers={"content-type": "text/html"}), max_bytes=10_000)
    res = f.get("http://example.com/")
    assert res.truncated and len(res.body) == 10_000 and res.body_skipped == ""


def test_large_content_length_skips_body():
    f, _ = make(lambda r: httpx.Response(200, headers={"content-type": "text/html", "content-length": "99999999"},
                                         content=b"x" * 10), max_bytes=1000)
    res = f.get("http://example.com/")
    assert res.body_skipped == "content_length" and res.body == b"" and res.truncated


def test_decoded_size_is_capped_against_compression_bombs():
    import gzip
    bomb = gzip.compress(b"A" * 5_000_000)
    assert len(bomb) < 10_000
    f, _ = make(lambda r: httpx.Response(200, content=bomb, headers={"content-type": "text/html", "content-encoding": "gzip"}),
                max_bytes=50_000)
    res = f.get("http://example.com/")
    assert res.truncated and len(res.body) == 50_000


def test_content_type_filter_skips_binary_bodies():
    f, _ = make(lambda r: httpx.Response(200, content=b"%PDF" * 10, headers={"content-type": "application/pdf"}))
    res = f.get("http://example.com/x.pdf", allowed_types=("text/html", "application/xhtml+xml"))
    assert res.body == b"" and res.body_skipped == "content_type" and res.status == 200


def test_timeout_reported():
    def h(req):
        raise httpx.ReadTimeout("slow")
    f, _ = make(h)
    assert f.get("http://example.com/").error_kind == "timeout"


def test_overall_deadline_stops_streaming():
    t = {"now": 0.0}

    def clock():
        t["now"] += 10.0
        return t["now"]
    f = SafeFetcher(user_agent="x", min_delay=0, total_timeout=25, max_bytes=10**7, clock=clock, sleep=lambda s: None,
                    transport=httpx.MockTransport(lambda r: html("a" * 200_000)),
                    resolver=resolver_for({"example.com": [PUBLIC]}))
    res = f.get("http://example.com/")
    assert res.truncated


def test_charset_decoding():
    f, _ = make(lambda r: httpx.Response(200, content="Café".encode("latin-1"), headers={"content-type": "text/html; charset=iso-8859-1"}))
    assert f.get("http://example.com/").text == "Café"
    f, _ = make(lambda r: httpx.Response(200, content="Café".encode("utf-8"), headers={"content-type": "text/html"}))
    assert f.get("http://example.com/").text == "Café"


# ----------------------------------------------------------------------------- pacing / rate limits
def test_min_delay_between_requests_to_same_host():
    sleeps = []
    now = {"t": 100.0}
    f = SafeFetcher(user_agent="x", min_delay=2.0, clock=lambda: now["t"], sleep=lambda s: (sleeps.append(s), now.__setitem__("t", now["t"] + s)),
                    transport=httpx.MockTransport(lambda r: html()), resolver=resolver_for({"example.com": [PUBLIC]}))
    f.get("http://example.com/1")
    f.get("http://example.com/2")
    assert sleeps and abs(sleeps[0] - 2.0) < 1e-6


def test_extra_delay_from_robots_crawl_delay_wins():
    sleeps = []
    now = {"t": 0.0}
    f = SafeFetcher(user_agent="x", min_delay=1.0, clock=lambda: now["t"], sleep=lambda s: (sleeps.append(s), now.__setitem__("t", now["t"] + s)),
                    transport=httpx.MockTransport(lambda r: html()), resolver=resolver_for({"example.com": [PUBLIC]}))
    f.get("http://example.com/1", extra_delay=5.0)
    f.get("http://example.com/2", extra_delay=5.0)
    assert abs(sleeps[0] - 5.0) < 1e-6


def test_retry_after_honoured_once():
    n = {"c": 0}
    sleeps = []

    def h(req):
        n["c"] += 1
        return httpx.Response(429, headers={"retry-after": "3"}) if n["c"] == 1 else html()
    f = SafeFetcher(user_agent="x", min_delay=0, sleep=sleeps.append, transport=httpx.MockTransport(h),
                    resolver=resolver_for({"example.com": [PUBLIC]}))
    res = f.get("http://example.com/")
    assert res.status == 200 and 3.0 in sleeps


def test_long_retry_after_not_waited_but_exposed():
    sleeps = []
    f = SafeFetcher(user_agent="x", min_delay=0, sleep=sleeps.append, max_retry_after=10,
                    transport=httpx.MockTransport(lambda r: httpx.Response(429, headers={"retry-after": "3600"})),
                    resolver=resolver_for({"example.com": [PUBLIC]}))
    res = f.get("http://example.com/")
    assert res.status == 429 and res.retry_after == 3600 and 3600 not in sleeps


# ----------------------------------------------------------------------------- config guarantees
def test_no_way_to_disable_tls_verification_and_env_proxy_ignored():
    import inspect
    sig = inspect.signature(SafeFetcher.__init__)
    assert "verify" not in sig.parameters
    f, _ = make(lambda r: html())
    assert f._client.follow_redirects is False
    assert f._client._trust_env is False


def test_source_never_sets_verify_false():
    import pathlib
    src = pathlib.Path("argos/engines/http_client.py").read_text()
    assert "verify=False" not in src and "CERT_NONE" not in src and "check_hostname = False" not in src


# ----------------------------------------------------------------------------- real TLS + pinning
@pytest.fixture()
def tls_server(tmp_path):
    trustme = pytest.importorskip("trustme")
    ca = trustme.CA()
    cert = ca.issue_cert("example.test")
    wrong_cert = ca.issue_cert("other.test")
    ca_pem = tmp_path / "ca.pem"
    ca.cert_pem.write_to_path(str(ca_pem))

    servers = []

    def start(c):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = f"host={self.headers.get('Host')}".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.configure_cert(ctx)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]

    yield {"start": start, "cert": cert, "wrong": wrong_cert, "ca": str(ca_pem)}
    for s in servers:
        s.shutdown()
        s.server_close()


def test_real_tls_pinned_connection_verifies_hostname(tls_server):
    port = tls_server["start"](tls_server["cert"])
    f = SafeFetcher(user_agent="x", min_delay=0, allow_private=True, ca_bundle=tls_server["ca"],
                    resolver=resolver_for({"example.test": ["127.0.0.1"]}))
    res = f.get(f"https://example.test:{port}/")
    assert res.status == 200 and res.error == ""
    assert f"host=example.test:{port}" in res.text            # Host header carries the real name
    f.close()


def test_real_tls_wrong_certificate_fails_verification(tls_server):
    port = tls_server["start"](tls_server["wrong"])           # cert for other.test, requested as example.test
    f = SafeFetcher(user_agent="x", min_delay=0, allow_private=True, ca_bundle=tls_server["ca"],
                    resolver=resolver_for({"example.test": ["127.0.0.1"]}))
    res = f.get(f"https://example.test:{port}/")
    assert res.error_kind == "tls" and res.status == 0 and res.body == b""
    f.close()


def test_real_tls_untrusted_ca_fails_without_fallback(tls_server):
    port = tls_server["start"](tls_server["cert"])
    f = SafeFetcher(user_agent="x", min_delay=0, allow_private=True,       # system CAs only: test CA unknown
                    resolver=resolver_for({"example.test": ["127.0.0.1"]}))
    res = f.get(f"https://example.test:{port}/")
    assert res.error_kind == "tls"
    f.close()
