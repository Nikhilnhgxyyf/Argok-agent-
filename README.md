# ARGOS — AI Search & GEO Intelligence

A local-first Streamlit app that measures how AI answers treat your brand (mentions, recommendations, citations, share of voice versus competitors) and audits website
technical health for search and AI crawlers. Free and open source; **no paid API is required**.

**What ARGOS deliberately does not do:** invent domain rating / backlinks / referring domains (those show N/A or are omitted), relabel one model's answers as another
platform's, scrape chatbot websites, or automate consumer chatbot accounts.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                      # optional: add a Gemini key / change Ollama model
streamlit run app.py
```

Python 3.10+ (tested on 3.11 and 3.13). Data is stored in `data/argos.db` (SQLite); delete the file to reset. Set `DATABASE_URL` (or `ARGOS_DATABASE_URL`) to use PostgreSQL, for example a free Supabase/Neon
database (tested against a real PostgreSQL server; libSQL/Turso is accepted but untested). Settings → Data exports/restores workspace backups (`.json`).
Environment variables win over Streamlit secrets, which win over defaults.

### Hosting

Streamlit needs a Python server: **Netlify and Vercel cannot host it**. See `docs/DEPLOY.md` (Streamlit Community Cloud steps, password gate `ARGOS_APP_PASSWORD`, storage caveats).

### AI providers (both optional)

* **Ollama** (local, free): install from ollama.com, `ollama pull llama3.2`, keep `ollama serve` running. The app probes `OLLAMA_HOST` and shows Ollama as ready only if it answers.
* **Gemini**: put `GEMINI_API_KEY` in `.env` (never in code). The free tier is very limited: `GEMINI_RPM`, per-run and per-day caps protect it. Default model `gemini-3.6-flash` is configurable via `GEMINI_MODEL`.
* **No provider?** Use AI Visibility → *Import answers* to paste answers you collected yourself from any platform. They are stored as *user-provided* under the platform name you type.

## Using it

1. **Brand Inventory**: your brand, aliases, domain, competitors, topics (aliases identify the brand; topics describe the category). 2. **Discovery**: five starter prompts are
created from your topics; edit, delete or generate more. In **AI Visibility**, keep *Google Search grounding* on if you want Citation Rate, and use *Quick Test* to check a provider with one prompt. 3. **AI Visibility**: run or import. 4. **Dashboard / Competitor
Intelligence / Opportunities / GEO Issues**: read the evidence. 5. **Website Intelligence**: audit a site you own (respects robots.txt, delays, size limits; private addresses blocked). 6. **Reports**: Markdown, HTML, CSV, JSON.

## Layout

```
app.py                  Streamlit entry (navigation + sidebar)
argos/config.py         env-based settings        argos/security.py   URL/SSRF validation, text sanitising
argos/database/         SQLAlchemy Core schema + repository (SQLite pragmas, transactions)
argos/engines/          deterministic: statistics, brand_detection, geo_scoring, competitor_analysis, crawler, robots, sitemap, technical_audit
argos/ai/               provider abstraction, Ollama, Gemini, gateway (cache, limits, retries, usage), rate limiter
argos/services/         workspace, ai_visibility, site_audit, history, dashboard, recommendations, discovery
argos/components/       Cream-studio theme, icons, cards, charts, sidebar    argos/views/   the ten pages
argos/reports/          escaped Markdown/HTML/CSV/JSON export
argos/vendor/open_seo_crawler/   MIT modules vendored verbatim (commit SHA + hashes in UPSTREAM.md)
docs/                   AUDIT.md, OPEN_SEO_CRAWLER_EVALUATION.md, METHODOLOGY.md      tests/   pytest suite
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

786 tests (some PostgreSQL tests are skipped unless their optional packages are available): statistics (hand-computed and published reference values), detection, scoring, database persistence across a real restart, SSRF/DNS-rebinding/redirect/size guards
(local servers and trustme TLS), crawler robots/rate-limit behaviour, vendored-module provenance and upstream suites, AI layer with fakes, services, reports (hostile-input escaping),
and Streamlit `AppTest` smoke tests for every page.

## What has and has not been verified (please read)

Verified by tests in a sandbox: everything above, plus every page rendering in headless Chromium against seeded fake data.

**Not verified:**
* **Live Gemini and Ollama calls.** The sandbox had no API key and no Ollama server. Gemini is tested through the real `google-genai` SDK with only the HTTP layer mocked; Ollama
  against real local sockets and a stand-in server. Neither is a live test. The default model name was checked against Google's documentation, not by calling it.
* **Crawling the real internet.** Crawler behaviour is tested against local servers only.
* **Supabase / Neon / Turso specifically.** PostgreSQL itself was exercised (schema, runs, backups, rollback) on an embedded real PostgreSQL server; hosted services, pgbouncer
  behaviour and libSQL were not.
* **Streamlit Community Cloud.** The app boots from a clean Python 3.11 environment, but a cloud deployment was never observed (earlier "Error running app" cause unknown: read the Logs).
* **Phones.** The mobile quick-jump and touch-sized controls are covered by CSS and AppTest, not by testing on a physical device.
* **Detector accuracy.** Rule-based detection has no measured accuracy until you label responses; scores are only as good as that.
* **Scoring weights** are conventions. Do not present the GEO score as a validated industry measure.
* The UI matches the ARGOS website (cream `#F8F7F4` canvas, ink, hairline borders, agent colour accents). Tokens live in `argos/components/theme.py`; checked by eye in a headless browser, not pixel-diffed.
* The website opens this app with `?agent=` / `?view=` links (see `argos/components/deeplink.py`); `?tier=` is deliberately ignored.
* Fonts: Inter is requested from Google Fonts; offline, the system font is used.

## Credits

Flamingo Group — Nikhil Sonar (CS, SIEM), Devashish Swami (AI, SIEM), Tushar Ahire (IT, SIEM). Crawler checks reuse MIT-licensed code from
[Open SEO Crawler](https://github.com/puneetindersingh/open-seo-crawler) by Puneet Inder Singh (pinned commit in `argos/vendor/open_seo_crawler/UPSTREAM.md`).

## Deploying (Streamlit Community Cloud)
* Commit the hidden `.streamlit/` folder together with `app.py` (it holds `config.toml`). Zip tools and some phone uploads drop dot-folders; check that `.streamlit/config.toml` is visible in the repo.
* The theme CSS (`argos/components/theme.py`) forces readable text and light form fields on its own, so the app stays legible even if that file is missing or the phone is in dark mode; the config just makes Streamlit's own widgets match.
* **Arrival animation:** `argos/components/intro.py` plays `argos/assets/argos-grow.mp4` full-screen for ~6 seconds once per session (after the password gate and after any website `?agent=` link is applied), then fades into the app on its own. Skippable, hidden for reduced-motion visitors, `ARGOS_INTRO=0` disables it.
