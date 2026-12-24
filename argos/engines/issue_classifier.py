"""Severity / category for issue strings produced by the vendored Open SEO Crawler checks.

The severity patterns are ported from Open SEO Crawler's ``agent_tools.py`` (MIT,
https://github.com/puneetindersingh/open-seo-crawler @ 73bf41a) so that ARGOS grades the vendored
checks the way upstream does. Messages that match neither pattern are ``info``.
"""
from __future__ import annotations

import re

from ..models import Issue

_ERR = re.compile(
    r'^(title|canonical|meta robots) outside head|^unavailable_after|^canonical is malformed|'
    r'^multiple conflicting canonicals|^canonical conflict|^soft 404|^noindex in the x-robots-tag|'
    r'^conflicting robots directives|^robots "none"|^lorem ipsum placeholder|'
    r'^\d+ link\(s\) to a local or staging host|^\d+ form\(s\) submit over http|^no <head> element|'
    r'^canonical points to a non-200|^canonical points to a non-indexable|'
    r'^(search|ai search|ai assistant) bot (blocked|challenged):|^noindex only for |'
    r'^noindex in the html is removed by javascript|^http version does not redirect to https|'
    r'^bot challenge served|^redirect loop', re.I)

_WARN = re.compile(
    r'^multiple (title tags|canonical tags|meta descriptions|viewport tags|head elements|body elements)|'
    r'^canonical (points to http|is a relative url|points to another host|only in the http header)|'
    r'^noindex plus a canonical|^meta description outside head|^no compression|^paginated page|hreflang|'
    r'^no lang attribute|^invalid lang attribute|^html lang|^h1 too long|may truncate in results|'
    r'point to http|on-page anchor\(s\) point to nothing|^no doctype|^no charset declared|^charset is |'
    r'^nosnippet|^canonical contains a fragment|^canonical points to a url that redirects|'
    r'^no <body> element|^html document over 2mb|^no internal outlinks|^inbound internal links come only|'
    r'pagination url\(s\) declared by rel|'
    r'^(search|ai search|ai assistant|training) bot (sees different content|sees a thinner page|redirected elsewhere):|'
    r'^content needs javascript|^mobile page has less content|^mobile and desktop pages differ|'
    r'^host variant redirect is temporary|^www and non-www both answer', re.I)

_CATEGORIES = (
    ("ai_access", re.compile(r"\bbot\b|ai (search|assistant)", re.I)),
    ("indexing", re.compile(r"canonical|noindex|robots|soft 404|hreflang|redirect|indexab|pagination|nosnippet", re.I)),
    ("links", re.compile(r"link|anchor|outlink|inbound", re.I)),
    ("structured_data", re.compile(r"schema|structured|json-ld", re.I)),
    ("content", re.compile(r"title|meta description|h1|heading|lorem|placeholder|alt|image|truncate|content", re.I)),
)


def classify_vendor_issue(message: str) -> tuple[str, str]:
    sev = "error" if _ERR.search(message) else "warning" if _WARN.search(message) else "info"
    cat = "technical"
    for name, rx in _CATEGORIES:
        if rx.search(message):
            cat = name
            break
    return sev, cat


def vendor_issue_to_issue(message: str, url: str) -> Issue:
    sev, cat = classify_vendor_issue(message)
    slug = re.sub(r"[^a-z0-9]+", "_", re.sub(r"\d+", "N", message.lower()))[:48].strip("_")
    return Issue(code=f"osc.{slug}", severity=sev, message=message, url=url, category=cat)
