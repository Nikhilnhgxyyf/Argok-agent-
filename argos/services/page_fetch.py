"""Fetch ONE public page for the Draft Simulator, with the same guards as the crawler: SSRF validation, robots.txt, size limit, no TLS bypass."""
from __future__ import annotations

from typing import Callable, Optional
from urllib.parse import urlsplit

from ..config import Settings
from ..engines.http_client import SafeFetcher
from ..engines.robots import fetch_robots
from ..security import UnsafeURLError, validate_url
from .workspace import ValidationError


def fetch_page_html(url: str, settings: Settings, *, fetcher_factory: Optional[Callable[[], SafeFetcher]] = None) -> str:
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise ValidationError("Enter a full URL starting with https://")
    fetcher = fetcher_factory() if fetcher_factory else SafeFetcher(
        user_agent=settings.crawl_user_agent, timeout=settings.crawl_timeout_s, max_bytes=settings.crawl_max_page_bytes,
        min_delay=0.0, allow_private=settings.allow_private_networks)
    try:
        try:
            validate_url(url, resolver=fetcher.resolver, allow_private=fetcher.allow_private)
        except UnsafeURLError as e:
            raise ValidationError(f"This URL cannot be fetched: {e}") from e
        u = urlsplit(url)
        policy = fetch_robots(fetcher, f"{u.scheme}://{u.netloc}", settings.crawl_user_agent)
        if policy.status in ("unreachable", "blocked"):
            raise ValidationError(policy.note or "robots.txt could not be checked, so the page was not fetched.")
        if not policy.can_fetch(url, settings.crawl_user_agent):
            raise ValidationError("robots.txt asks crawlers not to fetch this page, so ARGOS did not. Paste the text instead.")
        res = fetcher.get(url)
    finally:
        fetcher.close()
    if res.error:
        raise ValidationError(f"Could not fetch the page: {res.error}")
    if not (200 <= res.status < 300):
        raise ValidationError(f"The page returned HTTP {res.status}.")
    if res.body_skipped or "html" not in (res.content_type or "").lower() and "<" not in (res.text or "")[:200]:
        raise ValidationError("That URL is not an HTML page.")
    return res.text
