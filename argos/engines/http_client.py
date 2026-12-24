"""SSRF-safe HTTP fetcher built on httpx.

Safety properties (each covered by tests in tests/test_http_client.py):

* every request, **including every redirect hop**, is validated by ``security.validate_url``
  (scheme, port, credentials, DNS resolution -> all addresses must be public);
* **DNS-rebinding protection by IP pinning**: after validation the TCP connection is made to the
  validated IP address itself (URL host = IP, ``Host`` header and TLS SNI = real hostname), so a
  second DNS answer can never change where the connection goes;
* **TLS certificate verification is always on** and there is no parameter to turn it off. A
  certificate failure is reported as a finding (error_kind="tls"), never retried insecurely;
* redirects are followed manually (max 5) and never by httpx;
* response bodies are streamed and capped on the **decoded** size (also defeats compression bombs);
  an over-long ``Content-Length`` skips the body entirely; an overall wall-clock deadline applies;
* per-host pacing: a minimum delay, the robots.txt crawl-delay (passed by the caller), and the
  vendored Open SEO Crawler ``LatencyThrottle`` that widens the gap for slow hosts;
* ``Retry-After`` on 429/503 is honoured (one bounded retry) and exposed to the caller;
* ``trust_env=False``: proxy environment variables are ignored so the checks above are meaningful.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import ssl
import time
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence
from urllib.parse import urljoin, urlsplit

import httpx

from ..security import Resolver, SafeTarget, UnsafeURLError, default_resolver, validate_url
from ..vendor.open_seo_crawler.crawl_throttle import LatencyThrottle, parse_retry_after

log = logging.getLogger("argos.http")

_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_\-:.]+)""", re.I)


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int = 0
    headers: dict[str, str] = field(default_factory=dict)   # lower-case keys
    body: bytes = b""
    text: str = ""
    content_type: str = ""
    elapsed_ms: int = 0
    redirects: list[tuple[str, int]] = field(default_factory=list)
    truncated: bool = False
    body_skipped: str = ""          # "", "content_type", "content_length"
    retry_after: Optional[float] = None
    error: str = ""
    error_kind: str = ""            # blocked | blocked_redirect | disallowed | tls | timeout | network | too_many_redirects

    @property
    def ok(self) -> bool:
        return not self.error and 200 <= self.status < 400


def _decode(body: bytes, content_type: str) -> str:
    m = re.search(r"charset\s*=\s*([\w\-]+)", content_type or "", re.I)
    enc = m.group(1) if m else None
    if not enc:
        if body.startswith(b"\xef\xbb\xbf"):
            return body[3:].decode("utf-8", errors="replace")
        mm = _META_CHARSET.search(body[:4096])
        enc = mm.group(1).decode("ascii", "ignore") if mm else "utf-8"
    try:
        return body.decode(enc, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


class SafeFetcher:
    def __init__(
        self,
        *,
        user_agent: str,
        timeout: float = 15.0,
        total_timeout: float = 45.0,
        max_bytes: int = 2_000_000,
        min_delay: float = 1.0,
        max_redirects: int = 5,
        allow_private: bool = False,
        resolver: Resolver = default_resolver,
        transport: Optional[httpx.BaseTransport] = None,
        ca_bundle: Optional[str] = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        max_retry_after: float = 10.0,
        throttle: Optional[LatencyThrottle] = None,
    ):
        self.user_agent = user_agent
        self.total_timeout = total_timeout
        self.max_bytes = max_bytes
        self.min_delay = max(0.0, min_delay)
        self.max_redirects = max_redirects
        self.allow_private = allow_private
        self.resolver = resolver
        self.max_retry_after = max_retry_after
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self.throttle = throttle or LatencyThrottle()
        # NOTE: there is intentionally no way to disable certificate verification.
        verify: object = ssl.create_default_context(cafile=ca_bundle) if ca_bundle else True
        self._client = httpx.Client(
            transport=transport,
            verify=verify if transport is None else True,
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 10.0)),
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            headers={"User-Agent": user_agent, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5"},
        )

    # ------------------------------------------------------------------ lifecycle
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "SafeFetcher":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ pacing
    def _pace(self, host: str, extra_delay: float) -> None:
        gap = max(self.min_delay, extra_delay, self.throttle.gap(host))
        last = self._last.get(host)
        if last is not None and gap > 0:
            wait = last + gap - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last[host] = self._clock()

    # ------------------------------------------------------------------ one hop
    def _hop(self, target: SafeTarget, deadline: float, max_bytes: int,
             allowed_types: Optional[Sequence[str]]) -> tuple[httpx.Headers, int, bytes, bool, str]:
        """Connect to a *validated IP* of ``target``; returns (headers, status, body, truncated, skipped)."""
        default_port = 443 if target.scheme == "https" else 80
        try:
            ipaddress.ip_address(target.host)
            host_is_ip = True
        except ValueError:
            host_is_ip = False
        host_hdr = f"[{target.host}]" if ":" in target.host else target.host
        if target.port != default_port:
            host_hdr = f"{host_hdr}:{target.port}"
        parts = urlsplit(target.url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        last_exc: Optional[Exception] = None
        for ip in target.ips:
            netloc = f"[{ip}]:{target.port}" if ":" in ip else f"{ip}:{target.port}"
            pinned = f"{target.scheme}://{netloc}{path}"
            ext = {} if host_is_ip else {"sni_hostname": target.host}
            try:
                with self._client.stream("GET", pinned, headers={"Host": host_hdr}, extensions=ext) as resp:
                    status = resp.status_code
                    if status in _REDIRECT_STATUSES:
                        return resp.headers, status, b"", False, ""
                    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if allowed_types is not None and ctype and not any(ctype.startswith(t) for t in allowed_types):
                        return resp.headers, status, b"", False, "content_type"
                    cl = resp.headers.get("content-length", "")
                    if cl.isdigit() and int(cl) > max_bytes and "content-encoding" not in resp.headers:
                        return resp.headers, status, b"", True, "content_length"
                    buf = bytearray()
                    truncated = False
                    for chunk in resp.iter_bytes(chunk_size=16384):
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            del buf[max_bytes:]
                            truncated = True
                            break
                        if self._clock() > deadline:
                            truncated = True
                            break
                    return resp.headers, status, bytes(buf), truncated, ""
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                if _is_tls_error(e):
                    raise
                last_exc = e
                continue
        assert last_exc is not None
        raise last_exc

    # ------------------------------------------------------------------ public API
    def get(self, url: str, *, allowed_types: Optional[Sequence[str]] = None, max_bytes: Optional[int] = None,
            extra_delay: float = 0.0, guard: Optional[Callable[[str], Optional[str]]] = None) -> FetchResult:
        """Fetch ``url``. Never raises for expected failures; inspect ``result.error_kind``.

        ``guard(url)`` is called for the first URL *and every redirect hop* before any request is sent;
        returning a reason string blocks the hop (error_kind="disallowed"). The crawler uses it to apply
        robots.txt to redirect targets.
        """
        cap = max_bytes or self.max_bytes
        res = FetchResult(url=url, final_url=url)
        started = self._clock()
        deadline = started + self.total_timeout
        current = url
        retried = False
        hops = 0
        while True:
            try:
                target = validate_url(current, resolver=self.resolver, allow_private=self.allow_private)
            except UnsafeURLError as e:
                res.error = str(e)
                res.error_kind = "blocked" if hops == 0 else "blocked_redirect"
                res.final_url = current
                log.warning("blocked %s (%s): %s", url, res.error_kind, e)
                return res
            if guard is not None:
                reason = guard(target.url)
                if reason:
                    res.error, res.error_kind, res.final_url = reason, "disallowed", target.url
                    return res
            self._pace(target.host, extra_delay)
            t0 = self._clock()
            try:
                headers, status, body, truncated, skipped = self._hop(target, deadline, cap, allowed_types)
            except httpx.TimeoutException:
                res.error, res.error_kind = "Request timed out", "timeout"
                res.final_url = target.url
                return res
            except httpx.HTTPError as e:
                if _is_tls_error(e):
                    res.error = "TLS certificate verification failed"
                    res.error_kind = "tls"
                else:
                    res.error = f"Network error ({type(e).__name__})"
                    res.error_kind = "network"
                res.final_url = target.url
                return res
            elapsed = self._clock() - t0
            res.elapsed_ms = int(elapsed * 1000)
            res.final_url = target.url
            hmap = {k.lower(): v for k, v in _flatten(headers).items()}
            if status in (429, 503):
                ra = parse_retry_after(hmap.get("retry-after"))
                res.retry_after = ra
                if ra is not None and ra <= self.max_retry_after and not retried:
                    retried = True
                    self._sleep(ra)
                    continue
            else:
                self.throttle.record(target.host, max(elapsed, 0.001))
            if status in _REDIRECT_STATUSES and hmap.get("location"):
                res.redirects.append((target.url, status))
                hops += 1
                if hops > self.max_redirects:
                    res.error, res.error_kind = "Too many redirects", "too_many_redirects"
                    res.status = status
                    return res
                current = urljoin(target.url, hmap["location"]).split("#", 1)[0]
                continue
            res.status = status
            res.headers = hmap
            res.content_type = hmap.get("content-type", "")
            res.body = body
            res.truncated = truncated
            res.body_skipped = skipped
            if body:
                res.text = _decode(body, res.content_type)
            return res


def _flatten(headers: httpx.Headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in headers.multi_items():
        k = k.lower()
        out[k] = f"{out[k]}, {v}" if k in out else v
    return out


def _is_tls_error(exc: BaseException) -> bool:
    cur: Optional[BaseException] = exc
    depth = 0
    while cur is not None and depth < 6:
        if isinstance(cur, ssl.SSLError):
            return True
        if "CERTIFICATE_VERIFY_FAILED" in str(cur) or "certificate verify failed" in str(cur):
            return True
        cur = cur.__cause__ or cur.__context__
        depth += 1
    return False
