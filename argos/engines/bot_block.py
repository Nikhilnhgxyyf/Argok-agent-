"""Recognise "this site is refusing automated requests" responses (deterministic, no network).

A crawler running in a cloud data centre is often blocked by a site's firewall/CDN (HTTP 401/403, or a 200/503 page that is
really a JavaScript or CAPTCHA challenge). Those pages carry no information about the site's real content, so the crawler
keeps them out of the audited page set and reports the block instead of scoring a "403 page".

ARGOS never tries to get around a block (no user-agent spoofing, no challenge solving): it reports it and suggests honest options.
"""
from __future__ import annotations

from typing import Mapping, Optional

BLOCK_STATUSES = {401: "http_401", 403: "http_403"}
_STRONG = ("just a moment...", "cf-chl", "attention required! | cloudflare", "checking your browser before accessing",
           "pardon our interruption", "px-captcha", "request unsuccessful. incapsula", "enable javascript and cookies to continue",
           "verify you are human", "verifying you are human")
_WEAK = ("access denied", "captcha", "are you a robot", "unusual traffic", "bot detection", "automated access")
MAX_SCAN = 20_000
SMALL_PAGE = 15_000


def classify_block(status: int, headers: Optional[Mapping[str, str]] = None, text: str = "") -> Optional[str]:
    """Return a reason code when the response is a bot block, else None.

    Codes: ``http_401``, ``http_403``, ``challenge`` (a challenge/CAPTCHA page served with 200/403/503).
    A 429 is *not* classified here: it is rate limiting, handled by the crawler's polite back-off.
    """
    h = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
    if h.get("cf-mitigated") == "challenge":
        return "challenge"
    body = (text or "")[:MAX_SCAN].lower()
    if status in (200, 403, 503) and body and any(m in body for m in _STRONG) and len(text or "") < SMALL_PAGE * 3:
        return "challenge"
    if status in (403, 503) and body and len(text or "") < SMALL_PAGE and any(m in body for m in _WEAK):
        return "challenge"
    return BLOCK_STATUSES.get(status)


REASON_TEXT = {
    "http_401": "HTTP 401 (authentication required)",
    "http_403": "HTTP 403 (forbidden)",
    "challenge": "a bot-check / CAPTCHA page",
    "rate_limited": "HTTP 429/503 (rate limited)",
}


def explain(blocked: list[dict], *, domain: str, pages_ok: int, throttled: bool = False) -> str:
    """One actionable paragraph for the UI. Empty when nothing was blocked."""
    if not blocked and not throttled:
        return ""
    reasons = sorted({REASON_TEXT.get(b.get("reason", ""), b.get("reason", "")) for b in blocked})
    what = f"{domain} answered {len(blocked)} request(s) with " + " / ".join(reasons) + "." if blocked else f"{domain} kept rate-limiting requests."
    scope = ("No pages could be read, so no Website Health score was computed." if pages_ok == 0
             else f"The audit covers only the {pages_ok} page(s) that could be read, so treat it as a partial sample.")
    tips = ("This usually means the site's firewall/CDN blocks automated traffic from cloud servers. Options: audit a domain you own and "
            "can allow-list (user-agent shown in the audit settings); review the site's robots.txt and terms; run ARGOS locally from your "
            "own network; or try a different site. ARGOS does not try to bypass blocks.")
    return f"{what} {scope} {tips}"
