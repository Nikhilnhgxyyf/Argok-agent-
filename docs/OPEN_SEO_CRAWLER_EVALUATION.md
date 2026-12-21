# Evaluation: puneetindersingh/open-seo-crawler

Cloned and inspected at commit `73bf41a1d8e1f7d5cdd217dfe53b40de3066263b` (2026-11-30).

## Facts

| Item | Finding |
|---|---|
| License | MIT, (c) 2026 Puneet Inder Singh. Compatible with ARGOS; the notice is kept in `argos/vendor/open_seo_crawler/LICENSE` |
| Maintenance | Single author. 171 commits per GitHub; the 50 I fetched span 2026-09-24 to 2026-11-30 (13 / 24 / 13 per month). Active, but one maintainer and a very young project |
| Popularity | ~80 stars, 23 forks, 4 open issues (GitHub page) |
| Dependencies | `flask`, `requests`, `beautifulsoup4`, `lxml>=5,<6`, `openpyxl`. Optional Playwright + Chromium |
| Size / shape | `app.py` is a **5,971-line Flask monolith**. Crawler engine = `_crawl_page` (~1,130 lines, `app.py:1768-2900`) plus orchestration inside the Flask route `crawl_site` (`app.py:4180-5200`) that streams Server-Sent Events |
| Importable library? | **Only two modules are**: `page_checks.py` (1,326 lines, stdlib + BeautifulSoup, pure and offline) and `crawl_throttle.py` (142 lines, stdlib). `agent_tools.run_crawl` is a client of the running Flask server over HTTP |
| Upstream tests | `test_page_checks.py` 188/188 and `test_crawl_throttle.py` 41/41 pass on Python 3.13 / bs4 4.15 here |

## Verdict: integrate selectively, do not embed the crawler engine

### Why the engine cannot be reused as-is

1. **No SSRF protection.** There is no private-IP, loopback, link-local or metadata-address blocking anywhere in `app.py`. `session.get(url, allow_redirects=True)` follows redirects to any address. This violates the ARGOS requirement to block private ranges and validate redirects.
2. **TLS verification is silently disabled on failure.** `_http_get` retries every `SSLError` with `verify=False` (`app.py:124-143`) and the crawl loop does the same. ARGOS must not do this.
3. **It is a separate web server.** Flask on `0.0.0.0:5002`, its own UI, self-update endpoint (`/update`, `/restart`) that pulls code from git, installers that register auto-start and daily updates. You asked for no separate dashboard, and shipping a self-updating, network-exposed server inside a student project is a security liability.
4. **The engine is not separable.** The crawl loop is a 5,000-line module-level Flask handler that talks to `flask.request`/`Response`; extracting it would be a rewrite, not a reuse, and would leave ARGOS maintaining a diverged fork of 6k lines.
5. **Dependency conflict.** `lxml>=5.0,<6.0` pins against the current lxml 6.x ARGOS installs.
6. **Different storage and data model.** Results are JSON files in its own folders, not relational data.

### What is genuinely valuable, and is reused

| Upstream module | Reuse | How |
|---|---|---|
| `page_checks.py` | **Vendored verbatim** | ARGOS's crawler builds the same per-page `result` dict and calls `extra_issues()` for ~30 Google-relevant checks (canonical conflicts, hreflang, x-robots-tag, soft-404, head-order, heading outline, link faults, pagination, image/alt, mixed content...) and `crawl_issues()` for site-wide faults (duplicate/orphan/non-indexable inlinks). Writing these again would duplicate hundreds of tested edge cases. |
| `crawl_throttle.py` | **Vendored verbatim** | `parse_retry_after` and `LatencyThrottle` feed ARGOS's per-host pacing, on top of ARGOS's own robots crawl-delay handling. |
| Upstream tests | Vendored and run | `tests/test_vendor_open_seo_crawler.py` executes the 188 + 41 upstream checks against the vendored copy so any local edit or dependency drift is caught. |

### What ARGOS implements itself (and why)

`engines/crawler.py`, `engines/http_client.py`, `security.py`: SSRF-safe fetcher (DNS resolution check, redirect re-validation, peer-address check, port/scheme allowlist, size and time caps, TLS always verified), robots.txt via **Protego** (BSD-3, Scrapy's parser), sitemap discovery via `defusedxml`, BFS with depth/page limits, SQLite persistence, and the ARGOS-specific outputs (AI-crawler policy report, schema inspection, duplicate content, health index) that upstream does not have in this form.

### Provenance and updating

Vendored files are **unmodified copies** (`diff` against the upstream commit above must be empty). To update: copy the new files, update `UPSTREAM.md` with the new SHA, rerun the test-suite.

### If you later want a full crawler framework

**Scrapy** (BSD-3, maintained by Zyte, large community) is the best-maintained open-source alternative for large crawls. It brings Twisted and a heavier dependency tree, which is why it is not used for the ARGOS default of <=100 pages per audit. The `Fetcher` interface in `engines/http_client.py` is the integration seam if you ever want to swap it.
