"""ARGOS integration tests for the crawler: robots, sitemaps, limits, SSRF at redirect time,
vendored Open SEO Crawler checks wired in, and the parsed record contract."""
import gzip
import socket

import httpx
import pytest

from argos.engines.crawler import CrawlConfig, SiteCrawler
from argos.engines.http_client import SafeFetcher
from argos.engines.page_parser import normalize_url, parse_html_page
from argos.engines.robots import ai_crawler_report, parse_robots, ua_token
from argos.engines.sitemap import discover_sitemaps, parse_sitemap_xml
from argos.security import UnsafeURLError

PUBLIC = "93.184.216.34"
UA = "ARGOSBot/1.0 (+test)"


def page(title="Page", body="", extra_head="", h1="Heading", words=120, canonical=None, links=()):
    text = " ".join(["lorem"] * 0) + " ".join(f"word{i}" for i in range(words))
    can = f'<link rel="canonical" href="{canonical}">' if canonical else ""
    ls = "".join(f'<a href="{l}">link</a>' for l in links)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
            f'<meta name="description" content="A description for {title} that is long enough to be useful in results."><meta name="viewport" content="width=device-width">'
            f'{can}{extra_head}</head><body><h1>{h1}</h1><p>{text}</p>{ls}{body}</body></html>')


class Site:
    """A tiny in-memory website served through httpx.MockTransport."""
    def __init__(self, routes, robots=None, robots_status=200, sitemap=None):
        self.routes = routes
        self.robots = robots
        self.robots_status = robots_status
        self.sitemap = sitemap
        self.requests = []

    def __call__(self, req: httpx.Request):
        self.requests.append((req.headers["host"], req.url.path))
        path = req.url.path
        if path == "/robots.txt":
            if self.robots is None:
                return httpx.Response(404 if self.robots_status == 200 else self.robots_status)
            return httpx.Response(self.robots_status, text=self.robots, headers={"content-type": "text/plain"})
        if path == "/sitemap.xml" and self.sitemap is not None:
            return httpx.Response(200, content=self.sitemap.encode(), headers={"content-type": "application/xml"})
        r = self.routes.get(path + (("?" + req.url.query.decode()) if req.url.query else ""), self.routes.get(path))
        if r is None:
            return httpx.Response(404, text="<html><title>Not found</title><body>nope</body></html>", headers={"content-type": "text/html"})
        if isinstance(r, httpx.Response):
            return r
        return httpx.Response(200, text=r, headers={"content-type": "text/html; charset=utf-8"})

    def fetched_paths(self):
        return [p for _, p in self.requests]


def crawler_for(site, cfg_kwargs=None, mapping=None, **fkw):
    mapping = mapping or {"example.com": [PUBLIC], "www.example.com": [PUBLIC], "evil.test": ["10.0.0.9"], "other.com": ["1.1.1.1"]}

    def resolver(host, port):
        if host not in mapping:
            raise socket.gaierror("nx")
        return mapping[host]
    f = SafeFetcher(user_agent=UA, min_delay=0, sleep=lambda s: None, resolver=resolver,
                    transport=httpx.MockTransport(site), **fkw)
    cfg = CrawlConfig(start_url="https://example.com/", **(cfg_kwargs or {}))
    return SiteCrawler(f, cfg, user_agent=UA)


BASIC = {
    "/": page("Home", links=["/a", "/b", "https://other.com/x", "/private/secret"]),
    "/a": page("About us page here", links=["/", "/b", "/missing"]),
    "/b": page("Contact us today here", links=["/"]),
    "/private/secret": page("Secret"),
    "/orphan": page("Orphan page title"),
}


def test_basic_crawl_follows_internal_links_only():
    site = Site(BASIC)
    out = crawler_for(site).run()
    urls = {p["url"] for p in out.pages}
    assert {"https://example.com/", "https://example.com/a", "https://example.com/b"} <= urls
    assert not any("other.com" in u for u in urls)
    assert "/orphan" not in site.fetched_paths()          # undiscoverable without sitemap
    assert out.domain == "example.com"


def test_robots_disallow_is_respected_and_reported():
    site = Site(BASIC, robots="User-agent: *\nDisallow: /private\n")
    out = crawler_for(site).run()
    assert "/private/secret" not in site.fetched_paths()
    assert any("private/secret" in u for u in out.skipped_robots)
    assert out.robots["status"] == "ok"


def test_robots_rules_for_our_own_token_win_over_wildcard():
    site = Site(BASIC, robots="User-agent: *\nAllow: /\nUser-agent: ARGOSBot\nDisallow: /a\n")
    out = crawler_for(site).run()
    assert "/a" not in site.fetched_paths() and "/b" in site.fetched_paths()


def test_robots_disallow_all_crawls_nothing():
    site = Site(BASIC, robots="User-agent: *\nDisallow: /\n")
    out = crawler_for(site).run()
    assert out.pages == [] and "/" not in site.fetched_paths()
    assert out.skipped_robots


def test_robots_5xx_means_do_not_crawl():
    site = Site(BASIC, robots="x", robots_status=503)
    out = crawler_for(site).run()
    assert out.pages == [] and out.stopped_reason == "robots_unavailable"
    assert site.fetched_paths() == ["/robots.txt"]


def test_robots_404_means_allowed():
    site = Site(BASIC, robots=None)
    out = crawler_for(site).run()
    assert out.robots["status"] == "not_found" and len(out.pages) >= 3


def test_crawl_delay_is_passed_to_pacing_and_capped():
    sleeps = []
    site = Site(BASIC, robots="User-agent: *\nCrawl-delay: 4\n")
    mapping = {"example.com": [PUBLIC], "other.com": ["1.1.1.1"]}
    now = {"t": 0.0}
    f = SafeFetcher(user_agent=UA, min_delay=0.5, sleep=lambda s: (sleeps.append(s), now.__setitem__("t", now["t"] + s)),
                    clock=lambda: now["t"], resolver=lambda h, p: mapping[h], transport=httpx.MockTransport(site))
    SiteCrawler(f, CrawlConfig(start_url="https://example.com/", max_pages=4, use_sitemap_seeds=False), user_agent=UA, clock=lambda: now["t"]).run()
    assert sleeps and all(s >= 3.99 for s in sleeps[:3])      # waits ~4s between requests, not 0.5s

    site2 = Site(BASIC, robots="User-agent: *\nCrawl-delay: 9999\n")
    out = crawler_for(site2).run()
    assert any("capped" in n for n in out.notes)


def test_max_pages_and_truncation_flag():
    out = crawler_for(Site(BASIC), {"max_pages": 2}).run()
    assert len(out.pages) == 2 and out.truncated and out.stopped_reason == "max_pages"


def test_max_depth_limits_discovery():
    routes = {"/": page("Home", links=["/l1"]), "/l1": page("Level one", links=["/l2"]), "/l2": page("Level two", links=["/l3"]), "/l3": page("Level three")}
    out = crawler_for(Site(routes), {"max_depth": 1, "use_sitemap_seeds": False}).run()
    assert {urlsplit_path(p["url"]) for p in out.pages} == {"/", "/l1"}
    out = crawler_for(Site(routes), {"max_depth": 0, "use_sitemap_seeds": False}).run()
    assert [urlsplit_path(p["url"]) for p in out.pages] == ["/"]


def urlsplit_path(u):
    from urllib.parse import urlsplit
    return urlsplit(u).path


def test_sitemap_urls_seed_the_crawl_and_are_same_site_only():
    sm = ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
          '<url><loc>https://example.com/orphan</loc></url><url><loc>https://other.com/zzz</loc></url></urlset>')
    site = Site(BASIC, sitemap=sm)
    out = crawler_for(site).run()
    assert "/orphan" in site.fetched_paths()
    assert out.sitemap["found"] and out.sitemap["offsite_urls_ignored"] == 1
    assert "/zzz" not in site.fetched_paths()


def test_sitemap_declared_in_robots_is_used():
    sm = '<urlset><url><loc>https://example.com/orphan</loc></url></urlset>'

    class S(Site):
        def __call__(self, req):
            if req.url.path == "/custom-map.xml":
                return httpx.Response(200, content=sm.encode(), headers={"content-type": "application/xml"})
            return super().__call__(req)
    site = S(BASIC, robots="User-agent: *\nSitemap: https://example.com/custom-map.xml\n")
    out = crawler_for(site).run()
    assert out.sitemap["declared_in_robots"] and "/orphan" in site.fetched_paths()


def test_sitemap_index_gzip_and_xxe_are_handled_safely():
    kind, locs = parse_sitemap_xml(gzip.compress(b'<sitemapindex><sitemap><loc>https://example.com/s1.xml</loc></sitemap></sitemapindex>'))
    assert kind == "index" and locs == ["https://example.com/s1.xml"]
    xxe = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><urlset><url><loc>&e;</loc></url></urlset>'
    with pytest.raises(ValueError):
        parse_sitemap_xml(xxe)
    bomb = gzip.compress(b"<urlset>" + b"<url><loc>https://example.com/x</loc></url>" * 300_000 + b"</urlset>")
    with pytest.raises(ValueError):
        parse_sitemap_xml(bomb)
    with pytest.raises(ValueError):
        parse_sitemap_xml(b"<html></html>")


def test_redirect_to_private_ip_or_other_host_is_never_followed():
    routes = {"/": page("Home", links=["/go-internal", "/go-meta", "/go-off"]),
              "/go-internal": httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"}),
              "/go-meta": httpx.Response(302, headers={"location": "http://evil.test/"}),
              "/go-off": httpx.Response(301, headers={"location": "https://other.com/landing"})}
    site = Site(routes)
    out = crawler_for(site).run()
    assert all(h != "169.254.169.254" and h != "evil.test" for h, _ in site.requests)
    assert not any(h == "other.com" and p != "/robots.txt" for h, p in site.requests)   # off-site redirect not fetched
    kinds = {p["url"]: p.get("error_kind") for p in out.pages}
    assert any(v in ("blocked_redirect", "disallowed") for v in kinds.values())


def test_redirect_target_disallowed_by_robots_is_not_requested():
    routes = {"/": page("Home", links=["/old"]), "/old": httpx.Response(301, headers={"location": "/private/secret"}),
              "/private/secret": page("Secret")}
    site = Site(routes, robots="User-agent: *\nDisallow: /private\n")
    out = crawler_for(site).run()
    assert "/private/secret" not in site.fetched_paths()
    assert any("private/secret" in u for u in out.skipped_robots)


def test_oversized_page_is_not_loaded():
    big = page("Big", body="<p>" + "x" * 3_000_000 + "</p>")          # Content-Length announces > limit
    out = crawler_for(Site({"/": big}), {"use_sitemap_seeds": False}, max_bytes=100_000).run()
    p = out.pages[0]
    assert p["error_kind"] == "too_large" and p["extra"]["truncated_body"] is True and p["title"] == ""


def test_streamed_oversized_page_is_truncated_while_reading():
    def chunks():
        yield page("Big").encode()
        for _ in range(500):
            yield b"<p>" + b"x" * 5000 + b"</p>"
    site = Site({"/": httpx.Response(200, content=chunks(), headers={"content-type": "text/html"})})
    out = crawler_for(site, {"use_sitemap_seeds": False}, max_bytes=100_000).run()
    assert out.pages[0]["extra"]["truncated_body"] is True and out.pages[0]["title"] == "Big"


def test_non_html_is_recorded_without_parsing():
    routes = {"/": page("Home", links=["/doc"]), "/doc": httpx.Response(200, content=b"%PDF-1.4" * 10, headers={"content-type": "application/pdf"})}
    out = crawler_for(Site(routes), {"use_sitemap_seeds": False}).run()
    doc = [p for p in out.pages if p["url"].endswith("/doc")][0]
    assert doc["html"] is False and doc["status_code"] == 200 and doc["title"] == ""


def test_stops_politely_after_repeated_throttling():
    routes = {"/": page("Home", links=["/a", "/b", "/c", "/d", "/e"])}
    for p in "abcde":
        routes["/" + p] = httpx.Response(429, headers={"retry-after": "9999"})
    out = crawler_for(Site(routes), {"use_sitemap_seeds": False}).run()
    assert out.stopped_reason == "server_throttling" and out.truncated


def test_broken_internal_links_found_among_crawled_pages():
    out = crawler_for(Site(BASIC)).run()
    assert any(b["target"].endswith("/missing") and b["status"] == 404 for b in out.broken_links)


def test_invalid_start_urls_raise_before_any_request():
    site = Site(BASIC)
    f = SafeFetcher(user_agent=UA, min_delay=0, transport=httpx.MockTransport(site), resolver=lambda h, p: ["10.0.0.1"])
    for bad in ("http://127.0.0.1/", "file:///etc/passwd", "http://example.com/"):   # last resolves private
        with pytest.raises(UnsafeURLError):
            SiteCrawler(f, CrawlConfig(start_url=bad), user_agent=UA).run()
    assert site.requests == []


def test_external_link_checks_are_opt_in_and_respect_remote_robots():
    routes = {"/": page("Home", links=["https://other.com/ok", "https://other.com/blocked"])}

    class S(Site):
        def __call__(self, req):
            if req.headers["host"] == "other.com":
                self.requests.append(("other.com", req.url.path))
                if req.url.path == "/robots.txt":
                    return httpx.Response(200, text="User-agent: *\nDisallow: /blocked\n")
                return httpx.Response(200, text="ok", headers={"content-type": "text/html"})
            return super().__call__(req)
    site = S(routes)
    out = crawler_for(site, {"check_external_links": False, "use_sitemap_seeds": False}).run()
    assert out.external_checks == [] and not any(h == "other.com" for h, _ in site.requests)
    site = S(routes)
    out = crawler_for(site, {"check_external_links": True, "use_sitemap_seeds": False}).run()
    status = {c["url"]: c for c in out.external_checks}
    assert status["https://other.com/ok"]["status"] == 200
    assert status["https://other.com/blocked"]["status"] is None
    assert ("other.com", "/blocked") not in site.requests


# ----------------------------------------------------------------------------- vendored checks wired in
def test_vendored_open_seo_crawler_checks_run_on_crawled_pages():
    bad = page("Dup", canonical="https://example.com/other", extra_head='<meta name="robots" content="noindex">')
    out = crawler_for(Site({"/": bad}), {"use_sitemap_seeds": False}).run()
    msgs = " | ".join(out.pages[0]["issues"]).lower()
    assert "noindex plus a canonical" in msgs or "canonical" in msgs   # produced by vendored page_checks


def test_vendored_site_wide_checks_return_structure():
    routes = {"/": page("Same title", links=["/a"]), "/a": page("Same title")}
    out = crawler_for(Site(routes), {"use_sitemap_seeds": False}).run()
    assert isinstance(out.site_vendor_issues, dict)


# ----------------------------------------------------------------------------- parser contract
def test_parser_extracts_core_fields_and_structured_data():
    html = ('<html lang="en"><head><title> Hello  World </title><meta name="description" content="Desc here">'
            '<link rel="canonical" href="/x"><meta name="robots" content="noindex,follow">'
            '<link rel="alternate" hreflang="fr" href="/fr">'
            '<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Organization","name":"Acme","sameAs":["a","b"],"logo":"l"},{"@type":["WebSite","Thing"]}]}</script>'
            '<script type="application/ld+json">{bad json</script></head>'
            '<body><h1>One</h1><h1>Two</h1><h2>Sub</h2><img src="a.png"><img src="b.png" alt="">'
            '<a href="/in">in</a><a href="https://www.example.com/www">www</a><a href="https://x.com/o">out</a><a href="mailto:a@b.c">m</a>'
            '<div itemscope itemtype="https://schema.org/Product"></div></body></html>')
    rec, _ = parse_html_page(url="https://example.com/x", final_url="https://example.com/x", status=200,
                             headers={}, raw_html=html, depth=2, domain="example.com")
    assert rec["title"] == "Hello World" and rec["meta_description"] == "Desc here"
    assert rec["h1_count"] == 2 and rec["h1"] == "One"
    assert rec["canonical"] == "https://example.com/x" and rec["canonical_kind"] == "self"
    assert rec["noindex"] and not rec["indexable"]
    assert rec["hreflang"] == [{"lang": "fr", "href": "https://example.com/fr"}]
    assert set(rec["schema_types"]) >= {"Organization", "WebSite", "Thing", "Product"}
    assert rec["structured_data"]["jsonld_invalid"] == 1
    assert rec["structured_data"]["organization"] == {"name": "Acme", "has_logo": True, "same_as": 2}
    assert rec["images_total"] == 2 and rec["images_missing_alt"] == 1 and rec["images_empty_alt"] == 1
    assert rec["internal_links"] == 2 and rec["external_links"] == 1       # www counts as internal; mailto ignored
    assert rec["html_lang"] == "en" and rec["depth"] == 2


def test_x_robots_header_marks_noindex():
    rec, _ = parse_html_page(url="https://example.com/", final_url="https://example.com/", status=200,
                             headers={"x-robots-tag": "noindex"}, raw_html="<html><title>t</title><body>x</body></html>", depth=0, domain="example.com")
    assert rec["noindex"] and not rec["indexable"]


def test_normalize_url():
    assert normalize_url("HTTPS://Example.com:443/a#frag") == "https://example.com/a"
    assert normalize_url("http://example.com") == "http://example.com/"


def test_ai_crawler_policy_reporting():
    pol = parse_robots("User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n")
    rows = {r["token"]: r for r in ai_crawler_report(pol, "https://example.com/")}
    assert rows["GPTBot"]["allowed"] is False and rows["GPTBot"]["basis"] == "explicit_rule"
    assert rows["ClaudeBot"]["allowed"] is True and rows["ClaudeBot"]["basis"] == "wildcard_or_default"
    from argos.engines.robots import RobotsPolicy
    unk = {r["token"]: r for r in ai_crawler_report(RobotsPolicy(status="unreachable"), "https://example.com/")}
    assert unk["GPTBot"]["allowed"] is None
    nf = {r["token"]: r for r in ai_crawler_report(RobotsPolicy(status="not_found"), "https://example.com/")}
    assert nf["GPTBot"]["allowed"] is True and nf["GPTBot"]["basis"] == "no_robots_txt"


def test_ua_token():
    assert ua_token("ARGOSBot/1.0 (+x)") == "ARGOSBot"


def test_sitemap_is_not_fetched_when_robots_disallows_it():
    site = Site(BASIC, robots="User-agent: *\nDisallow: /sitemap.xml\nSitemap: https://example.com/sitemap.xml\n",
                sitemap='<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/orphan</loc></url></urlset>')
    out = crawler_for(site, {"max_pages": 20}).run()
    assert "/sitemap.xml" not in site.fetched_paths()
    assert "https://example.com/orphan" not in {p["url"] for p in out.pages}          # seeds from a disallowed sitemap are not used
    assert out.sitemap["files"][0]["error"] == "not fetched: disallowed by robots.txt"
