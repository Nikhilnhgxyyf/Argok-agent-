"""Technical audit: issues, duplicate detection and the Website Health index.

The health tests use hand-calculated expectations (not the implementation's own arithmetic).
"""
import os
import subprocess
import sys
import textwrap

import pytest

from argos.engines import technical_audit as ta
from argos.engines.technical_audit import audit_crawl, compute_health, duplicate_groups, jaccard, page_issues

from tests.test_crawler import BASIC, Site, crawler_for, page


def good_page(url="https://example.com/", **kw):
    p = {
        "url": url, "status_code": 200, "html": True, "depth": 0, "indexable": True, "canonical": url, "canonical_kind": "self",
        "title": "A perfectly reasonable page title", "meta_description": "x" * 100, "h1_count": 1, "viewport": True, "html_lang": "en",
        "security": {"is_https": True, "mixed_content": 0}, "schema_types": ["Organization", "WebSite"], "structured_data": {"organization": {"same_as": 2}},
        "word_count": 400, "images_total": 2, "images_missing_alt": 0, "response_ms": 300, "og_tags": {"og:title": "x"},
        "body_hash": url, "body_text": "", "error": "", "error_kind": "", "extra": {}, "issues": [],
    }
    p.update(kw)
    return p


ROBOTS_OK = {"status": "ok"}
SITEMAP_OK = {"found": True, "declared_in_robots": True, "files": []}


def zero_except(pages, keep: dict, **kw):
    """Run compute_health with every weight 0 except those in ``keep``."""
    base = compute_health(pages, robots=kw.get("robots", {}), sitemap=kw.get("sitemap", {}), ai_access=kw.get("ai_access", []), dups=kw.get("dups", {}))
    override = {c["id"]: 0.0 for c in base["checks"]}
    override.update(keep)
    return compute_health(pages, robots=kw.get("robots", {}), sitemap=kw.get("sitemap", {}), ai_access=kw.get("ai_access", []), dups=kw.get("dups", {}),
                          weights_override=override)


# ---------------------------------------------------------------- health maths
def test_health_all_compliant_is_100():
    pages = [good_page(f"https://example.com/{i}") for i in range(3)]
    h = compute_health(pages, robots=ROBOTS_OK, sitemap=SITEMAP_OK,
                       ai_access=[{"token": "OAI-SearchBot", "purpose": "search", "allowed": True}], dups={})
    assert h["score"] == 100.0
    assert h["quality"] == "estimated"
    assert h["version"] == ta.HEALTH_VERSION


def test_health_hand_calculated_weighted_rate():
    # 4 pages: title present on 3/4 (w=3), meta present on 2/4 (w=1)
    pages = [good_page(f"https://example.com/{i}") for i in range(4)]
    pages[0]["title"] = ""
    pages[0]["meta_description"] = ""
    pages[1]["meta_description"] = ""
    h = zero_except(pages, {"title_present": 3.0, "meta_present": 1.0})
    # 100 * (3*0.75 + 1*0.5) / (3+1) = 68.75
    assert h["score"] == pytest.approx(68.75)


def test_health_single_check_equals_its_pass_rate():
    pages = [good_page(f"https://example.com/{i}") for i in range(5)]
    for p in pages[:2]:
        p["viewport"] = False
    h = zero_except(pages, {"viewport": 2.0})
    assert h["score"] == pytest.approx(60.0)      # 3 of 5 pass


def test_health_weights_are_normalised_scale_invariant():
    pages = [good_page(f"https://example.com/{i}") for i in range(4)]
    pages[0]["title"] = ""
    a = zero_except(pages, {"title_present": 3.0, "viewport": 1.0})["score"]
    b = zero_except(pages, {"title_present": 30.0, "viewport": 10.0})["score"]
    assert a == pytest.approx(b) == pytest.approx(100 * (3 * 0.75 + 1 * 1.0) / 4)


def test_health_na_when_no_html_pages():
    pages = [{"url": "https://example.com/", "status_code": 0, "html": False, "error": "timeout", "error_kind": "timeout"}]
    h = compute_health(pages, robots=ROBOTS_OK, sitemap={}, ai_access=[], dups={})
    assert h["score"] is None and h["quality"] == "unavailable"
    h2 = compute_health([], robots={}, sitemap={}, ai_access=[], dups={})
    assert h2["score"] is None


def test_inapplicable_checks_are_excluded_not_counted_as_pass():
    pages = [good_page("https://example.com/", images_total=0, images_missing_alt=0)]
    h = compute_health(pages, robots={}, sitemap={}, ai_access=[], dups={})
    alt = next(c for c in h["checks"] if c["id"] == "image_alt")
    assert alt["applicable"] == 0 and alt["rate"] is None
    # excluded checks must not shift the score: with only image_alt weighted the index is N/A
    only_alt = zero_except(pages, {"image_alt": 5.0})
    assert only_alt["score"] is None


def test_failed_fetches_count_against_crawl_success():
    pages = [good_page("https://example.com/"), {"url": "https://example.com/x", "status_code": 404, "html": True, "error": "", "error_kind": ""},
             {"url": "https://example.com/y", "status_code": 0, "html": False, "error": "timeout", "error_kind": "timeout"}]
    h = zero_except(pages, {"crawl_success": 1.0})
    assert h["score"] == pytest.approx(100 / 3)


def test_ai_policy_check_uses_only_search_and_user_fetch_bots():
    ai = [{"token": "OAI-SearchBot", "purpose": "search", "allowed": False},
          {"token": "ChatGPT-User", "purpose": "user_fetch", "allowed": True},
          {"token": "GPTBot", "purpose": "training", "allowed": False},     # training is a legitimate choice: excluded
          {"token": "X", "purpose": "search", "allowed": None}]             # unknown: excluded
    h = zero_except([good_page()], {"ai_search_access": 1.0, "title_present": 0.0}, ai_access=ai, robots={"status": "ok"})
    assert h["score"] == pytest.approx(50.0)


# ---------------------------------------------------------------- page issues
def codes(p):
    return {i.code for i in page_issues(p)}


def test_good_page_has_no_error_or_warning():
    assert not [i for i in page_issues(good_page()) if i.severity in ("error", "warning")]


@pytest.mark.parametrize("change,code", [
    ({"title": ""}, "title.missing"),
    ({"title": "Hi"}, "title.length"),
    ({"meta_description": ""}, "meta.missing"),
    ({"h1_count": 0}, "h1.missing"),
    ({"h1_count": 3}, "h1.multiple"),
    ({"canonical": ""}, "canonical.missing"),
    ({"noindex": True}, "indexing.noindex"),
    ({"viewport": False}, "viewport.missing"),
    ({"schema_types": []}, "schema.missing"),
    ({"word_count": 50}, "content.thin"),
    ({"images_missing_alt": 2}, "images.alt_missing"),
    ({"response_ms": 9000}, "speed.slow"),
    ({"og_tags": {}}, "social.og_missing"),
    ({"security": {"is_https": True, "mixed_content": 2}}, "https.mixed_content"),
])
def test_page_issue_codes(change, code):
    assert code in codes(good_page(**change))


def test_fetch_errors_and_http_errors():
    assert codes({"url": "u", "status_code": 0, "error": "timeout", "error_kind": "timeout"}) == {"fetch.error"}
    assert codes({"url": "u", "status_code": 500, "html": True, "error": ""}) == {"http.error"}
    assert codes({"url": "u", "status_code": 200, "error": "big", "error_kind": "too_large"}) == {"page.too_large"}


def test_thin_content_not_reported_for_noindex():
    p = good_page(word_count=10, indexable=False, noindex=True)
    assert "content.thin" not in codes(p)


# ---------------------------------------------------------------- duplicates
def words(n, tag="w"):
    return " ".join(f"{tag}{i}" for i in range(n))


def test_jaccard_hand_values():
    assert jaccard({1, 2, 3}, {2, 3, 4}) == pytest.approx(0.5)
    assert jaccard({1}, {1}) == 1.0
    assert jaccard(set(), {1}) == 0.0
    assert jaccard({1, 2}, {3, 4}) == 0.0


def test_exact_and_title_duplicates():
    a = good_page("https://example.com/a", title="Same title here", body_hash="h1", word_count=100)
    b = good_page("https://example.com/b", title="same TITLE here", body_hash="h1", word_count=100)
    c = good_page("https://example.com/c", title="Unique one", body_hash="h2", word_count=100)
    d = duplicate_groups([a, b, c])
    assert d["title"] == [["https://example.com/a", "https://example.com/b"]]
    assert d["content_exact"] == [["https://example.com/a", "https://example.com/b"]]


def test_near_duplicate_detected_and_distinct_not():
    base = words(200)
    one_word_changed = base.replace("w100", "CHANGED")
    # hand check: 196 shingles each; the changed word sits in 5 shingles -> 191 shared / 201 union = 0.950 >= 0.9
    a = good_page("https://example.com/a", body_text=base, word_count=200, body_hash="1", title="t a")
    b = good_page("https://example.com/b", body_text=one_word_changed, word_count=200, body_hash="2", title="t b")
    c = good_page("https://example.com/c", body_text=words(200, "z"), word_count=200, body_hash="3", title="t c")
    d = duplicate_groups([a, b, c])
    assert d["content_near"] == [["https://example.com/a", "https://example.com/b"]]


def test_canonicalised_and_noindex_pages_are_not_duplicates():
    a = good_page("https://example.com/a", title="Same", body_hash="h", word_count=100)
    b = good_page("https://example.com/a?utm=1", title="Same", body_hash="h", word_count=100, canonical_kind="canonicalised")
    c = good_page("https://example.com/c", title="Same", body_hash="h", word_count=100, indexable=False)
    assert duplicate_groups([a, b, c])["title"] == []


def test_duplicate_detection_is_deterministic_across_hash_seeds():
    code = textwrap.dedent("""
        import json
        from argos.engines.technical_audit import duplicate_groups
        w = lambda n,t='w': ' '.join(f'{t}{i}' for i in range(n))
        base = w(200)
        pages = [dict(url=f'https://e.com/{k}', status_code=200, html=True, indexable=True, canonical_kind='self', title=f't{k}',
                      meta_description='', body_hash=str(k), word_count=200, body_text=txt)
                 for k, txt in enumerate([base, base.replace('w100','X'), base.replace('w50','Y'), w(200,'q')])]
        print(json.dumps(duplicate_groups(pages), sort_keys=True))
    """)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outs = set()
    for seed in ("0", "1", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=root, check=True)
        outs.add(r.stdout)
    assert len(outs) == 1 and "https://e.com/0" in outs.pop()


# ---------------------------------------------------------------- site issues + end-to-end
def test_site_issue_codes():
    s = ta.site_issues(robots={"status": "ok"}, sitemap={"found": False}, ai_access=[
        {"token": "OAI-SearchBot", "vendor": "OpenAI", "purpose": "search", "allowed": False},
        {"token": "Googlebot", "vendor": "Google", "purpose": "search", "allowed": False},
        {"token": "GPTBot", "vendor": "OpenAI", "purpose": "training", "allowed": False}],
        pages=[good_page(structured_data={}, schema_types=[])], dups={"title": [["a", "b"]]},
        broken_links=[{"source": "a", "target": "b", "status": 404}], truncated=True, start_url="https://example.com/")
    c = {i.code for i in s}
    assert {"sitemap.missing", "ai.search_bot_blocked", "ai.search_engine_blocked", "ai.training_blocked", "duplicate.title",
            "links.broken", "entity.no_organization_schema", "crawl.truncated"} <= c
    # training block is informational only
    assert next(i for i in s if i.code == "ai.training_blocked").severity == "info"


def test_robots_unreachable_reported_and_no_sitemap_noise():
    s = ta.site_issues(robots={"status": "unreachable", "note": "5xx"}, sitemap={"found": False}, ai_access=[], pages=[], dups={},
                       broken_links=[], truncated=False, start_url="https://example.com/")
    assert {i.code for i in s} == {"robots.unreachable"}


def test_audit_crawl_end_to_end_on_mock_site():
    site = Site(BASIC, robots="User-agent: *\nDisallow: /private/\n")
    out = crawler_for(site, {"max_pages": 20}).run()
    res = audit_crawl(out)
    h = res["health"]
    assert h["score"] is not None and 0 <= h["score"] <= 100
    assert h["quality"] == "estimated"
    assert h["n_pages"] == len([p for p in out.pages if p.get("html") and p["status_code"] == 200])
    # the broken link to /missing is found; the disallowed page was never fetched
    assert any(i["code"] == "links.broken" for i in res["site_issues"])
    assert "/private/secret" not in site.fetched_paths()
    # every page carries structured issues
    assert all("issues_struct" in p for p in out.pages)
    # re-running the audit on the same crawl output is deterministic
    assert audit_crawl(out)["health"]["score"] == h["score"]
