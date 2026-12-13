"""Sitemap discovery and parsing.

Discovery: ``Sitemap:`` lines from robots.txt, otherwise ``/sitemap.xml``. Index files are followed
(bounded depth and file count). XML is parsed with defusedxml (no entity expansion / XXE), gzip is
decompressed with a hard output cap, and every fetch goes through the SSRF-safe fetcher.
"""
from __future__ import annotations

import zlib
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

from ..security import same_site_host
from .http_client import SafeFetcher

MAX_SITEMAP_BYTES = 5_000_000
MAX_SITEMAP_FILES = 6
MAX_SITEMAP_URLS = 5000
MAX_DEPTH = 2


def _gunzip_capped(data: bytes, cap: int) -> bytes:
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(data, cap + 1)
    if len(out) > cap:
        raise ValueError("decompressed sitemap exceeds size limit")
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_sitemap_xml(data: bytes) -> tuple[str, list[str]]:
    """Return (kind, locs) where kind is 'urlset' or 'index'. Raises ValueError on invalid XML."""
    if data[:2] == b"\x1f\x8b":
        data = _gunzip_capped(data, MAX_SITEMAP_BYTES)
    try:
        root = SafeET.fromstring(data)
    except (ParseError, DefusedXmlException, ValueError) as e:
        raise ValueError(f"not valid sitemap XML ({type(e).__name__})") from e
    kind = _local(root.tag)
    if kind not in ("urlset", "sitemapindex"):
        raise ValueError("XML root is not <urlset> or <sitemapindex>")
    locs: list[str] = []
    for child in root:
        for el in child:
            if _local(el.tag) == "loc" and el.text and el.text.strip():
                locs.append(el.text.strip())
    return ("index" if kind == "sitemapindex" else "urlset"), locs


def discover_sitemaps(fetcher: SafeFetcher, origin: str, robots_sitemaps: list[str], domain: str,
                      max_urls: int = MAX_SITEMAP_URLS, allow: Optional[Callable[[str], bool]] = None) -> dict[str, Any]:
    """``allow(url)`` lets the caller enforce robots.txt: a sitemap URL it rejects is recorded but never fetched."""
    candidates = list(dict.fromkeys(robots_sitemaps)) or [origin.rstrip("/") + "/sitemap.xml"]
    declared_in_robots = bool(robots_sitemaps)
    files: list[dict] = []
    urls: list[str] = []
    seen_files: set[str] = set()
    offsite = 0
    truncated = False
    queue: list[tuple[str, int]] = [(c, 0) for c in candidates]
    while queue and len(files) < MAX_SITEMAP_FILES:
        url, depth = queue.pop(0)
        if url in seen_files:
            continue
        seen_files.add(url)
        if allow is not None and not allow(url):
            files.append({"url": url, "http_status": 0, "kind": "error", "urls": 0, "error": "not fetched: disallowed by robots.txt"})
            continue
        res = fetcher.get(url, max_bytes=MAX_SITEMAP_BYTES)
        entry: dict[str, Any] = {"url": url, "http_status": res.status, "kind": "error", "urls": 0, "error": ""}
        if res.error:
            entry["error"] = res.error
        elif res.status != 200:
            entry["error"] = f"HTTP {res.status}"
        elif res.truncated:
            entry["error"] = "sitemap exceeds the size limit"
        else:
            try:
                kind, locs = parse_sitemap_xml(res.body)
                entry["kind"] = kind
                entry["urls"] = len(locs)
                if kind == "index":
                    if depth < MAX_DEPTH:
                        queue.extend((u, depth + 1) for u in locs[:MAX_SITEMAP_FILES])
                else:
                    for u in locs:
                        try:
                            host = urlsplit(u).hostname or ""
                        except ValueError:
                            continue
                        if not same_site_host(host, domain):
                            offsite += 1
                            continue
                        if len(urls) >= max_urls:
                            truncated = True
                            break
                        urls.append(u)
            except ValueError as e:
                entry["error"] = str(e)
        files.append(entry)
    if queue:
        truncated = True
    urls = list(dict.fromkeys(urls))
    found = any(f["kind"] in ("urlset", "index") for f in files)
    return {
        "found": found, "declared_in_robots": declared_in_robots, "files": files, "url_count": len(urls),
        "urls": urls, "offsite_urls_ignored": offsite, "truncated": truncated,
    }
