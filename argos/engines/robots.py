"""robots.txt handling and the AI-crawler *policy* report.

IMPORTANT, and repeated in the UI: a robots.txt rule states what a site *asks* crawlers to do.
It does not prove that any crawler visited the site, nor that a crawler is technically able to
fetch it (a WAF/CDN rule can block a bot that robots.txt allows, and some bots ignore robots.txt).
ARGOS therefore reports AI-crawler results as "robots.txt permits / disallows", never as "is
crawled" or "is indexed".

Status semantics follow RFC 9309:
  * 2xx            -> rules parsed and applied
  * other 4xx      -> no robots.txt: everything allowed
  * 5xx / network  -> unreachable: ARGOS assumes *complete disallow* and does not crawl
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlsplit

from protego import Protego

from .http_client import FetchResult, SafeFetcher

ROBOTS_MAX_BYTES = 512_000
AI_CRAWLER_DISCLAIMER = (
    "robots.txt policy only. This shows what the site asks each crawler to do. It does not prove that "
    "the crawler has visited the site, that the content is indexed, or that a firewall/CDN lets the bot "
    "through. Vendor token names and purposes change; verify against each vendor's documentation."
)

# (user-agent token, vendor, purpose, note)
AI_CRAWLERS: tuple[tuple[str, str, str, str], ...] = (
    ("GPTBot", "OpenAI", "training", "Vendor-documented token for crawling content that may be used to train models."),
    ("OAI-SearchBot", "OpenAI", "search", "Vendor-documented token for surfacing sites in ChatGPT search."),
    ("ChatGPT-User", "OpenAI", "user_fetch", "Fetches a page when a ChatGPT user asks for it."),
    ("ClaudeBot", "Anthropic", "training", "Vendor-documented token for crawling content that may be used for training."),
    ("Claude-SearchBot", "Anthropic", "search", "Vendor-documented token for search result quality."),
    ("Claude-User", "Anthropic", "user_fetch", "Fetches a page when a Claude user asks for it."),
    ("anthropic-ai", "Anthropic", "training", "Legacy token; may be ignored by current crawlers."),
    ("PerplexityBot", "Perplexity", "search", "Vendor-documented token for Perplexity search indexing."),
    ("Perplexity-User", "Perplexity", "user_fetch", "Fetches a page when a Perplexity user asks for it."),
    ("Google-Extended", "Google", "training", "Control token (not a separate crawler) governing use of content for Gemini; Googlebot does the fetching."),
    ("Googlebot", "Google", "search", "Classic Google search crawler."),
    ("Bingbot", "Microsoft", "search", "Bing crawler; Bing index also feeds other assistants."),
    ("Applebot-Extended", "Apple", "training", "Control token governing use of content for Apple AI models."),
    ("Amazonbot", "Amazon", "search", "Amazon crawler."),
    ("meta-externalagent", "Meta", "training", "Meta crawler for AI training."),
    ("CCBot", "Common Crawl", "training", "Common Crawl dataset crawler, widely used in model training."),
    ("Bytespider", "ByteDance", "training", "ByteDance crawler."),
)


@dataclass
class RobotsPolicy:
    status: str                     # ok | not_found | unreachable | blocked
    http_status: int = 0
    url: str = ""
    text: str = ""
    crawl_delay: Optional[float] = None
    sitemaps: list[str] = field(default_factory=list)
    note: str = ""
    _proto: Optional[Protego] = None

    @property
    def deny_all(self) -> bool:
        return self.status in ("unreachable", "blocked")

    def can_fetch(self, url: str, token: str) -> bool:
        if self.deny_all:
            return False
        if self._proto is None:
            return True
        return bool(self._proto.can_fetch(url, token))

    def has_explicit_group(self, token: str) -> bool:
        if not self.text:
            return False
        return bool(re.search(rf"(?im)^\s*user-agent\s*:\s*{re.escape(token)}\s*$", self.text))

    def to_dict(self) -> dict:
        return {
            "status": self.status, "http_status": self.http_status, "url": self.url,
            "crawl_delay": self.crawl_delay, "sitemaps": self.sitemaps, "note": self.note,
            "size_bytes": len(self.text.encode()),
            "has_wildcard_group": bool(re.search(r"(?im)^\s*user-agent\s*:\s*\*\s*$", self.text)),
        }


def ua_token(user_agent: str) -> str:
    """'ARGOSBot/1.0 (+...)' -> 'ARGOSBot'"""
    return re.split(r"[/\s]", user_agent.strip(), maxsplit=1)[0] or "*"


def parse_robots(text: str, *, url: str = "", http_status: int = 200, token: str = "*") -> RobotsPolicy:
    proto = Protego.parse(text)
    delay = None
    try:
        d = proto.crawl_delay(token)
        delay = float(d) if d is not None else None
    except Exception:
        delay = None
    return RobotsPolicy(status="ok", http_status=http_status, url=url, text=text, crawl_delay=delay,
                        sitemaps=list(proto.sitemaps), _proto=proto)


def fetch_robots(fetcher: SafeFetcher, origin: str, token: str) -> RobotsPolicy:
    url = origin.rstrip("/") + "/robots.txt"
    res: FetchResult = fetcher.get(url, max_bytes=ROBOTS_MAX_BYTES)
    if res.error_kind in ("blocked", "blocked_redirect"):
        return RobotsPolicy(status="blocked", url=url, note=res.error)
    if res.error:
        return RobotsPolicy(status="unreachable", url=url, note=f"robots.txt could not be fetched: {res.error}. "
                                                              "Crawling is skipped to be safe (RFC 9309).")
    if res.status == 429 or res.status >= 500:
        return RobotsPolicy(status="unreachable", http_status=res.status, url=url,
                            note=f"robots.txt returned HTTP {res.status}. Crawling is skipped to be safe (RFC 9309).")
    if 400 <= res.status < 500:
        return RobotsPolicy(status="not_found", http_status=res.status, url=url,
                            note=f"No robots.txt (HTTP {res.status}): nothing restricts crawling.")
    if res.status >= 300:
        return RobotsPolicy(status="not_found", http_status=res.status, url=url, note="robots.txt redirect could not be followed.")
    return parse_robots(res.text, url=res.final_url, http_status=res.status, token=token)


def ai_crawler_report(policy: RobotsPolicy, target_url: str) -> list[dict]:
    """Per-bot robots.txt policy for ``target_url``. ``allowed`` is None when unknown (robots unreachable)."""
    root = f"{urlsplit(target_url).scheme}://{urlsplit(target_url).netloc}/"
    rows = []
    for token, vendor, purpose, note in AI_CRAWLERS:
        if policy.status in ("unreachable", "blocked"):
            allowed: Optional[bool] = None
            basis = "unknown"
        elif policy.status == "not_found":
            allowed, basis = True, "no_robots_txt"
        else:
            allowed = policy.can_fetch(root, token)
            basis = "explicit_rule" if policy.has_explicit_group(token) else "wildcard_or_default"
        rows.append({"token": token, "vendor": vendor, "purpose": purpose, "allowed": allowed, "basis": basis,
                     "note": note})
    return rows
