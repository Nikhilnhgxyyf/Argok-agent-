"""URL / network safety and input validation.

This module is the single place that decides whether ARGOS may talk to a host.

Threats handled
---------------
* SSRF to loopback / private / link-local / carrier-grade NAT / multicast / reserved space,
  including cloud metadata (169.254.169.254), IPv6 loopback, IPv4-mapped (``::ffff:127.0.0.1``),
  6to4 and NAT64 forms that embed a private IPv4 address.
* Obfuscated IP literals (decimal ``2130706433``, octal ``0177.0.0.1``, hex ``0x7f.1``): these are
  resolved by the OS resolver to their real address and then rejected by the same check.
* Hostnames that resolve to *any* non-public address (all A/AAAA records must be public).
* Non-HTTP(S) schemes (``file:``, ``ftp:``, ``gopher:``...), embedded credentials, unusual ports.
* DNS rebinding: ``http_client.SafeFetcher`` connects to the exact IPs validated here, so a second
  DNS answer can never redirect the connection.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Callable, Optional, Sequence
from urllib.parse import urlsplit, urlunsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({80, 443, 8080, 8443})
MAX_URL_LENGTH = 2048

Resolver = Callable[[str, int], Sequence[str]]


class UnsafeURLError(ValueError):
    """The URL must not be requested. The message is safe to show to users."""


# ----------------------------------------------------------------------------- IP checks
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _embedded_v4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    out: list[ipaddress.IPv4Address] = []
    if ip.ipv4_mapped:
        out.append(ip.ipv4_mapped)
    if ip.sixtofour:
        out.append(ip.sixtofour)
    if ip.teredo:
        server, client = ip.teredo
        out.extend([server, client])
    if ip in _NAT64:
        out.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return out


def is_public_ip(value: str) -> bool:
    """True only for globally routable unicast addresses (and embedded IPv4 that is also public)."""
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        for v4 in _embedded_v4(ip):
            if not is_public_ip(str(v4)):
                return False
    if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local or ip.is_private or ip.is_reserved:
        return False
    return bool(ip.is_global)


def default_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    seen: list[str] = []
    for info in infos:
        ip = info[4][0].split("%", 1)[0]
        if ip not in seen:
            seen.append(ip)
    return seen


# ----------------------------------------------------------------------------- URL validation
@dataclass(frozen=True)
class SafeTarget:
    url: str            # normalised URL (IDNA host, no fragment)
    scheme: str
    host: str           # ASCII (punycode) hostname
    port: int
    ips: tuple[str, ...]  # validated public addresses to connect to, in preference order


def _idna(host: str) -> str:
    try:
        return host.encode("idna").decode("ascii").lower()
    except UnicodeError as e:
        raise UnsafeURLError("Invalid hostname") from e


def validate_url(
    url: str,
    *,
    resolver: Resolver = default_resolver,
    allow_private: bool = False,
    allowed_ports: frozenset[int] = ALLOWED_PORTS,
) -> SafeTarget:
    """Validate ``url`` and return the addresses that may be connected to. Raises UnsafeURLError."""
    if not isinstance(url, str) or not url.strip():
        raise UnsafeURLError("URL is empty")
    url = url.strip()
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeURLError("URL is too long")
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in url):
        raise UnsafeURLError("URL contains whitespace or control characters")
    try:
        parts = urlsplit(url)
        port_val = parts.port
    except ValueError as e:
        raise UnsafeURLError("URL is malformed") from e
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError("Only http:// and https:// URLs are allowed")
    if parts.username is not None or parts.password is not None or "@" in (parts.netloc or ""):
        raise UnsafeURLError("URLs with embedded credentials are not allowed")
    raw_host = parts.hostname
    if not raw_host:
        raise UnsafeURLError("URL has no hostname")
    host = _idna(raw_host.rstrip("."))
    port = port_val if port_val is not None else (443 if scheme == "https" else 80)
    if port not in allowed_ports and not allow_private:
        raise UnsafeURLError(f"Port {port} is not allowed (allowed: {sorted(allowed_ports)})")
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal", ".localdomain")):
        if not allow_private:
            raise UnsafeURLError("Local hostnames are not allowed")

    # IP literal?
    literal: Optional[str] = None
    try:
        literal = str(ipaddress.ip_address(host))
    except ValueError:
        literal = None

    if literal is not None:
        ips = [literal]
    else:
        try:
            ips = list(resolver(host, port))
        except (socket.gaierror, UnicodeError, OSError) as e:
            raise UnsafeURLError("Hostname could not be resolved") from e
        if not ips:
            raise UnsafeURLError("Hostname did not resolve to any address")

    if not allow_private:
        for ip in ips:
            if not is_public_ip(ip):
                raise UnsafeURLError("Target resolves to a private, local or otherwise non-public address")

    # prefer IPv4 first (broadest connectivity), stable order otherwise
    ips.sort(key=lambda s: (":" in s,))
    netloc_host = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    netloc = netloc_host if port == default_port else f"{netloc_host}:{port}"
    clean = urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))
    return SafeTarget(url=clean, scheme=scheme, host=host, port=port, ips=tuple(ips))


# ----------------------------------------------------------------------------- domain input
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def normalize_domain(value: str) -> str:
    """Normalise user input like ``https://WWW.Example.com/path`` to ``www.example.com``.

    Raises ValueError for anything that is not a plausible public DNS name (IP literals,
    single labels, localhost, junk).
    """
    if not isinstance(value, str):
        raise ValueError("Domain must be text")
    v = value.strip().lower()
    if not v:
        raise ValueError("Domain is empty")
    v = re.sub(r"^[a-z][a-z0-9+.-]*://", "", v)
    v = v.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in v:
        raise ValueError("Domain must not contain credentials")
    v = re.sub(r":\d+$", "", v).rstrip(".")
    if not v:
        raise ValueError("Domain is empty")
    try:
        ipaddress.ip_address(v.strip("[]"))
        raise ValueError("Enter a domain name, not an IP address")
    except ValueError as e:
        if "IP address" in str(e):
            raise
    try:
        v = v.encode("idna").decode("ascii")
    except UnicodeError as e:
        raise ValueError("Invalid domain name") from e
    labels = v.split(".")
    if len(labels) < 2 or len(v) > 253 or not all(_LABEL.match(lbl) for lbl in labels):
        raise ValueError("Invalid domain name (example: example.com)")
    if v in {"localhost"} or v.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Local domains are not allowed")
    if labels[-1].isdigit():
        raise ValueError("Invalid domain name")
    return v


def strip_www(host: str) -> str:
    h = (host or "").lower().rstrip(".")
    return h[4:] if h.startswith("www.") else h


def host_matches_domain(host: str, domain: str) -> bool:
    """True when ``host`` is ``domain`` or a subdomain of it (ignoring a leading www.)."""
    h, d = strip_www(host), strip_www(domain)
    return bool(h) and bool(d) and (h == d or h.endswith("." + d))


def same_site_host(host: str, domain: str) -> bool:
    """Crawl scope: the exact host, treating www/non-www as the same site (no other subdomains)."""
    return strip_www(host) == strip_www(domain)


# ----------------------------------------------------------------------------- text input
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: str, *, max_len: int, field: str = "Value", allow_empty: bool = False, single_line: bool = True) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    v = _CTRL.sub("", value).strip()
    if single_line:
        v = re.sub(r"\s+", " ", v)
    if not v and not allow_empty:
        raise ValueError(f"{field} is required")
    if len(v) > max_len:
        raise ValueError(f"{field} is too long (max {max_len} characters)")
    return v


_DOMAINISH = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}$", re.IGNORECASE)
_REDIRECT_HOSTS = ("vertexaisearch.cloud.google.com",)


def _title_domain(title: str) -> str:
    """Grounded-search sources often carry the site's domain as their title ('example.com', 'www.example.com')."""
    t = (title or "").strip().lower()
    t = re.sub(r"^https?://", "", t).split("/", 1)[0]
    t = t[4:] if t.startswith("www.") else t
    return t if _DOMAINISH.match(t) else ""


def source_host(src) -> Optional[str]:
    """The site a source belongs to, or None when it cannot be determined.

    Prefers an explicit ``domain`` (some providers return the real site separately from a redirect URL), then the URL's
    host (``url`` or ``uri`` key), and for redirect/tracking hosts a domain-looking ``title``. Redirect hosts are never
    treated as the cited site. Deterministic; unknown stays unknown.
    """
    if isinstance(src, str):
        src = {"url": src}
    if not isinstance(src, dict):
        return None
    dom = (src.get("domain") or "").strip().lower()
    if dom and _DOMAINISH.match(dom):
        return dom
    raw = src.get("url") or src.get("uri") or ""
    try:
        host = (urlsplit(raw).hostname or "").lower()
    except ValueError:
        return _title_domain(src.get("title") or "") or None
    if not host or host.endswith(_REDIRECT_HOSTS):
        return _title_domain(src.get("title") or "") or None
    return host
