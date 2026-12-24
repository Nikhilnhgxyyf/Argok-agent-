# ARGOS test report

Honest status, split the way it was requested. "Live" means a real request to a real service; nothing below is called live unless it was.

## Passed automated tests
* 608 tests pass on Python 3.11 with PostgreSQL support installed; a plain install runs 604 and skips the PostgreSQL module (1 skip). Also run on Python 3.13.
* Statistics, detection (`det-2`), scoring, persistence across restart, SSRF / redirect / size guards, crawler, reports, AI layer, backups, config and `st.secrets` fallback.
* New in this release: starter prompt generation, alias warnings, editable prompts, detection written forms, grounded source host handling, Quick Test isolation,
  per-response error surfacing, Gemini finish reasons, bot-block classification and crawl behaviour, `app1.py` entry point, database-unavailable message,
  score read cache invalidation, sidebar arrow-button CSS.
* Gemini is exercised through the real `google-genai` SDK with only HTTP mocked. Ollama is exercised against real local sockets and a stand-in server. These are contract tests, not live tests.

## Passed live integration tests
* **PostgreSQL (embedded real server, not a hosted service):** schema creation, a full AI-run workflow, the dashboard, unique-violation mapping, SQLite to PostgreSQL backup round trip, atomic rollback.
* **Browser (headless Chromium, desktop 1300px and a 390px phone viewport):** the arrow buttons open and close the sidebar, the sidebar closes after a page tap on the phone,
  the grounding toggle flips the ON/OFF state, and every page rendered against seeded data. Seeded data is fake; this is not a real-device test.

## Failed tests
* None in the automated suite at the time of writing.
* Earlier scratch end-to-end script (`import answers` step) failed once and was never diagnosed or re-run. It is not part of the suite and is not claimed as passing.

## Not tested
* Live Gemini (no API key in the sandbox) and live Ollama (no server).
* A live crawl of a real public site (the sandbox network blocks it). 403/429/challenge handling is tested against local mock sites only.
* Supabase, Neon, pgbouncer and libSQL/Turso as hosted services.
* Streamlit Community Cloud deployment (the earlier "Error running app" cause is unknown; the Logs are needed). The zip boots from a clean Python 3.11 environment.
* Physical phones. Mobile behaviour was checked in an emulated viewport only.
* Detector accuracy against human labels.

## Known limitations
* GEO weights are conventions, not a validated measure. Wilson / bootstrap intervals describe sampling noise only.
* Grounded Gemini sources are redirect links; a source counts as a citation only when its site can be read from a `domain` field or a domain-like title.
* Websites that block cloud servers cannot be audited from a hosted ARGOS; ARGOS reports the block and does not try to bypass it.
* The 8-second score-read cache means a second browser tab may show a score up to 8 seconds late after another process writes.
* No user accounts: use `ARGOS_APP_PASSWORD` or a private Streamlit app.
