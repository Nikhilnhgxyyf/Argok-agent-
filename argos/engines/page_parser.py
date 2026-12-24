"""Turn one fetched HTML page into a flat, JSON-serialisable record.

The record deliberately follows the ``result`` contract expected by the vendored Open SEO Crawler
``page_checks`` module (url, title, h1, canonical, canonical_kind, indexable, hreflang, ...), so
those ~30 tested checks can run on it unchanged. ARGOS-specific fields (schema.org types, content
hash, text excerpt) are added alongside.

Everything here is deterministic and offline.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ..security import same_site_host
from ..vendor.open_seo_crawler import page_checks as pc

try:  # optional: better main-content extraction
    import trafilatura  # type: ignore
except Exception:  # pragma: no cover - exercised only when absent
    trafilatura = None

_WS = re.compile(r"\s+")
_WORD = re.compile(r"\w+", re.UNICODE)
MAX_JSONLD_BYTES = 200_000
MAX_JSONLD_BLOCKS = 25
BODY_TEXT_CAP = 8000


def normalize_url(url: str) -> str:
    """Canonical form used for de-duplication: no fragment, lower-case scheme/host, no default port."""
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url
    scheme = p.scheme.lower()
    host = (p.hostname or "").lower()
    port = p.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = p.path or "/"
    return urlunsplit((scheme, netloc, path, p.query, ""))


def _text(el) -> str:
    return _WS.sub(" ", el.get_text(" ", strip=True)).strip() if el is not None else ""


def _collect_types(node: Any, out: set[str], depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(node, list):
        for n in node:
            _collect_types(n, out, depth + 1)
    elif isinstance(node, dict):
        t = node.get("@type")
        if isinstance(t, str):
            out.add(t.rsplit("/", 1)[-1])
        elif isinstance(t, list):
            out.update(str(x).rsplit("/", 1)[-1] for x in t if isinstance(x, (str,)))
        for k, v in node.items():
            if k in ("@graph",) or isinstance(v, (dict, list)):
                _collect_types(v, out, depth + 1)


def extract_structured_data(soup: BeautifulSoup) -> dict[str, Any]:
    """JSON-LD + microdata types. Invalid JSON-LD is counted, never trusted or executed."""
    types: set[str] = set()
    blocks = invalid = 0
    org: dict[str, Any] = {}
    for tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)})[:MAX_JSONLD_BLOCKS]:
        raw = tag.string or tag.get_text() or ""
        if len(raw) > MAX_JSONLD_BYTES:
            invalid += 1
            continue
        blocks += 1
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            invalid += 1
            continue
        _collect_types(data, types)
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for n in nodes:
            if isinstance(n, dict):
                t = n.get("@type")
                tl = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
                if any(str(x).endswith(("Organization", "Corporation", "LocalBusiness", "OnlineStore", "Brand")) for x in tl):
                    same_as = n.get("sameAs")
                    org = {
                        "name": str(n.get("name", ""))[:120],
                        "has_logo": bool(n.get("logo")),
                        "same_as": len(same_as) if isinstance(same_as, list) else (1 if same_as else 0),
                    }
    micro = 0
    for el in soup.find_all(attrs={"itemtype": True})[:200]:
        it = el.get("itemtype") or ""
        if "schema.org" in it:
            types.add(it.rstrip("/").rsplit("/", 1)[-1])
            micro += 1
    return {
        "types": sorted(types), "jsonld_blocks": blocks, "jsonld_invalid": invalid,
        "microdata_items": micro, "organization": org,
    }


def _main_text(raw_html: str, soup: BeautifulSoup) -> str:
    if trafilatura is not None:
        try:
            t = trafilatura.extract(raw_html, include_comments=False, include_tables=False, favor_precision=True)
            if t and len(t.split()) >= 5:
                return _WS.sub(" ", t).strip()
        except Exception:
            pass
    clone = BeautifulSoup(str(soup.body or soup), "html.parser")
    for t in clone(["script", "style", "noscript", "template", "svg", "nav", "footer", "header", "aside", "form"]):
        t.decompose()
    return _text(clone)


def parse_html_page(
    *, url: str, final_url: str, status: int, headers: dict[str, str], raw_html: str, depth: int, domain: str,
    response_ms: int = 0, requested_url: Optional[str] = None, redirect_chain: Optional[list] = None,
) -> tuple[dict[str, Any], BeautifulSoup]:
    """Return (record, soup). ``record`` is the vendored-check ``result`` dict plus ARGOS fields."""
    soup = BeautifulSoup(raw_html, "html.parser")  # same parser the vendored checks were written against
    base_url = final_url
    # <base href> is honoured for relative links
    base_tag = soup.find("base", href=True)
    if base_tag:
        base_url = urljoin(final_url, base_tag["href"])

    title = _text(soup.title) if soup.title else ""
    meta_desc_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    meta_desc = _WS.sub(" ", (meta_desc_tag.get("content") or "")).strip() if meta_desc_tag else ""
    h1s = [_text(h) for h in soup.find_all("h1", limit=50)]      # limits: unclosed tags nest, and reading each is then quadratic
    headings = [(int(h.name[1]), _text(h)[:160]) for h in soup.find_all(re.compile(r"^h[1-6]$"), limit=80)]

    canon_tag = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]), href=True)
    canonical = urljoin(final_url, canon_tag["href"].strip()) if canon_tag else ""
    if not canonical:
        canonical_kind = "missing"
    elif normalize_url(canonical) == normalize_url(final_url):
        canonical_kind = "self"
    else:
        canonical_kind = "canonicalised"

    robots_meta = ""
    for m in soup.find_all("meta", attrs={"name": re.compile(r"^(robots|googlebot)$", re.I)}):
        robots_meta += " " + (m.get("content") or "").lower()
    x_robots = headers.get("x-robots-tag", "")
    xr = pc.x_robots_for(x_robots, crawler="googlebot") if x_robots else set()   # set of directives
    noindex = "noindex" in robots_meta or "none" in robots_meta.replace(",", " ").split() or "noindex" in xr or "none" in xr

    html_tag = soup.find("html")
    lang = (html_tag.get("lang") or "").strip() if html_tag else ""
    hreflang = []
    for l in soup.find_all("link", rel=lambda v: v and "alternate" in (v if isinstance(v, list) else [v]), hreflang=True):
        if l.get("href"):
            hreflang.append({"lang": l["hreflang"].strip(), "href": urljoin(final_url, l["href"].strip())})

    viewport = bool(soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)}))
    og = {m.get("property", "").lower(): (m.get("content") or "")[:300] for m in soup.find_all("meta", property=re.compile(r"^og:", re.I))}

    # links
    internal: dict[str, None] = {}
    external: dict[str, None] = {}
    nofollow_internal = 0
    for a in soup.find_all("a", href=True):
        href = (a["href"] or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:", "sms:")):
            continue
        absu = urljoin(base_url, href).split("#", 1)[0]
        sp = urlsplit(absu)
        if sp.scheme not in ("http", "https") or not sp.hostname:
            continue
        n = normalize_url(absu)
        if same_site_host(sp.hostname, domain):
            if "nofollow" in (a.get("rel") or []):
                nofollow_internal += 1
            internal[n] = None
        else:
            external[n] = None

    images = soup.find_all("img")
    images_data = [{"src": (i.get("src") or "")[:300], "alt": i.get("alt")} for i in images[:100]]
    img_no_alt = sum(1 for i in images if i.get("alt") is None)
    img_empty_alt = sum(1 for i in images if i.get("alt") is not None and not i.get("alt").strip())

    mixed = 0
    if final_url.startswith("https://"):
        for tag, attr in (("img", "src"), ("script", "src"), ("link", "href"), ("iframe", "src")):
            for el in soup.find_all(tag, **{attr: True}):
                if str(el[attr]).strip().lower().startswith("http://"):
                    mixed += 1

    text = _main_text(raw_html, soup)
    norm_text = _WS.sub(" ", text.lower()).strip()
    word_count = len(_WORD.findall(text))
    body_hash = hashlib.sha256(norm_text.encode()).hexdigest() if norm_text else ""

    sd = extract_structured_data(soup)
    path = urlsplit(final_url).path
    is_pagination = bool(
        soup.find("link", rel=lambda v: v and any(x in ("prev", "next") for x in (v if isinstance(v, list) else [v])))
        or re.search(r"[?&](page|p|paged)=\d+", final_url) or re.search(r"/page/\d+/?$", path)
    )

    rec: dict[str, Any] = {
        "url": final_url,
        "original_url": requested_url if requested_url and normalize_url(requested_url) != normalize_url(final_url) else "",
        "chain": [{"url": u, "status": s} for u, s in (redirect_chain or [])],
        "status_code": status,
        "content_type": headers.get("content-type", ""),
        "depth": depth,
        "title": title,
        "meta_description": meta_desc,
        "h1": h1s[0] if h1s else "",
        "h1_count": len(h1s),
        "headings": headings,
        "canonical": canonical,
        "canonical_kind": canonical_kind,
        "indexable": not noindex and 200 <= status < 300,
        "noindex": noindex,
        "robots_meta": robots_meta.strip(),
        "x_robots_tag": x_robots,
        "html_lang": lang,
        "hreflang": hreflang,
        "viewport": viewport,
        "og_tags": og,
        "security": {"is_https": final_url.startswith("https://"), "mixed_content": mixed},
        "is_pagination": is_pagination,
        "internal_link_urls": list(internal),
        "internal_links": len(internal),
        "external_links": len(external),
        "external_link_urls": list(external)[:200],
        "nofollow_internal": nofollow_internal,
        "images_all_data": images_data,
        "images_total": len(images),
        "images_missing_alt": img_no_alt,
        "images_empty_alt": img_empty_alt,
        "word_count": word_count,
        "body_text": text[:BODY_TEXT_CAP],
        "body_hash": body_hash,
        "schema_types": sd["types"],
        "structured_data": sd,
        "response_ms": response_ms,
        "error": "",
        "issues": [],
    }
    return rec, soup


MAX_HEADINGS = 1000


def run_vendor_checks(rec: dict[str, Any], soup: BeautifulSoup, raw_html: str, headers: dict[str, str], domain: str) -> list[str]:
    """Run the vendored Open SEO Crawler per-page checks and return their issue strings."""
    content_checks = bool(rec["indexable"]) and rec["canonical_kind"] != "canonicalised" \
        and not rec["is_pagination"] and not rec.get("original_url")
    # Unclosed tags nest inside each other; the vendored checks read every heading's whole subtree, which then takes minutes.
    # No real page has this many headings, so such a page is reported instead of analysed further.
    if len(soup.find_all(re.compile(r"^h[1-6]$"), limit=MAX_HEADINGS + 1)) > MAX_HEADINGS:
        return [f"More than {MAX_HEADINGS} headings (broken markup?): detailed page checks skipped"]
    issues = pc.extra_issues(raw_html, soup, headers, rec, rec["url"], domain, content_checks=content_checks)
    try:
        issues = list(issues) + list(pc.url_shape_issues(rec["url"]) or [])
    except Exception:
        pass
    seen: list[str] = []
    for i in issues:
        if i not in seen:
            seen.append(i)
    return seen
