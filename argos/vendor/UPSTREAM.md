# Upstream provenance

- Project: Open SEO Crawler, https://github.com/puneetindersingh/open-seo-crawler
- License: MIT (see `LICENSE` in this directory)
- Commit: `73bf41a1d8e1f7d5cdd217dfe53b40de3066263b` (2026-11-30)
- Files copied **verbatim** (do not edit; wrap them in `argos/engines/` instead):
  - `page_checks.py`
  - `crawl_throttle.py`
  - `tests/test_page_checks.py`, `tests/test_crawl_throttle.py`
- Not used: `app.py` (Flask crawler/UI), `agent_tools.py`, `mcp_server.py`, `osc.py`, installers, auto-updater.
- Runtime requirement of the vendored modules: Python stdlib and `beautifulsoup4`.
- Review notes: no network, subprocess, file, `eval`/`exec` or dynamic import calls in the vendored modules (grep-verified at the commit above).

## SHA-256 of the vendored files (verified by `tests/test_vendor_open_seo_crawler.py`)

```
f2ef1c1e055b6b0b7a917ab494ea25f95a5fba3bff780f399c92ab2a4ae56717  page_checks.py
db7726d79d73db2065c82e67a8192b9ec577e348feeb814b4c72c77daa1a22d4  crawl_throttle.py
bf2706f79c9670560cbf70f15b43842911c5b52c6f8b8dab33761e4ef7a734de  LICENSE
d904a6eb3969745d7aa3a397a8531e4628c97549f01e81140636a65c2fda1742  tests/test_page_checks.py
cdf8256d833608da40d570b8e7db3b8887393ecd3ef2121903ac76885d921cdd  tests/test_crawl_throttle.py
```
