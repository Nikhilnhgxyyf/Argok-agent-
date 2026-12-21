# ARGOS audit: `argos_hardened.py` (1,018 lines) + `requirements.txt`

Audited before any rewrite. Line numbers refer to the file you attached.

## 1. Current architecture

One Streamlit script, executed top to bottom on every rerun:

| Lines | What it does |
|---|---|
| 128-214 | CSS injection (cyberpunk theme, cyan/purple, Orbitron font) |
| 216-229 | Spatial / intent weight tables, `session_state` for "learned weights" |
| 231-264 | Pydantic schemas used as Gemini structured-output schema (`GEOAnalysis`, `SIPPayload`...) |
| 267-325 | `fetch_authority_metrics`: Ahrefs call, then an MD5-of-domain fallback |
| 330-424 | Keyword coverage, embedding similarity, "completeness", visibility score, "CHI threat", fuzzy dedupe |
| 426-451 | Thread-safe sliding-window rate limiter |
| 454-574 | Google Sheets run log, "ground truth" check, ridge-regression recalibration |
| 584-683 | `run_persona_analysis`: asks Gemini to *simulate* a persona answering, and to grade its own simulation |
| 686-1017 | Header, sidebar inputs, and a single `if st.button(...)` block that runs everything and renders all results inline |

There is no database, no crawler, no website analysis, no history reading, no tests, and no charts (plotly is imported but unused).

## 2. Reusable ideas

| Idea in your code | Fate |
|---|---|
| Brand / competitors / keywords as inputs | Kept (Brand Inventory page) |
| Thread-safe sliding-window `RateLimiter` | Kept, rewritten as `ai/rate_limit.py` (injectable clock, per-provider instances that survive reruns) |
| Gemini via `google-genai` | Kept as an optional provider behind an abstraction; model name is now configurable |
| Pydantic for validation | Dropped: input validation is plain Python (`services/workspace.py`, `security.py`), so no extra dependency is needed |
| `finish_reason == MAX_TOKENS` handling | Kept, generalised in the provider layer |
| Keyword coverage idea | Kept, but pointed at real evidence (your crawled pages and real AI answers) with word-boundary matching |
| Branding / credits | Kept (Settings -> About) |

## 3. Bugs, fake calculations, and security issues

### Fabricated data (critical)

1. **L296-325: Domain Rating, backlinks, referring domains, spam score, knowledge-graph strength and topical authority are generated from `md5(domain)`** whenever Ahrefs is absent, fails silently (L289-293), or returns 0. The same domain always shows the same "metrics" and none of it is measured. A genuine DR of 0 is also replaced by a fake 20-94.
2. **L377 / L651: that fake DR is 20% of the visibility score.** One fifth of the headline number was a hash of the domain name.
3. **L713-727:** the sidebar presents the fabricated values under "GEO KNOWLEDGE GRAPH AUTHORITY" with no indication that they are synthetic.

### The measurement is not a measurement

4. **L585-602: the model is asked to *simulate* how a persona AI would answer, then to classify where it placed brands in its own simulation.** Nothing here observes ChatGPT, Gemini-as-a-user-sees-it, Perplexity or anyone. It is one model imagining answers and grading its own imagination. It cannot support the claim "your visibility in AI answers".
5. **L586-588: the target brand and competitors are written into the prompt.** The model is told the brand exists before being asked the question, which inflates mention probability and invalidates any mention rate.
6. **L368-372: `target_entity.mentioned` is never read.** `p_mention` is `INTENT_WEIGHTS[recommendation_tier]`, so "mention" and "recommendation" are the same number, and a model that returns `mentioned=False, tier="Primary Choice"` earns full credit.
7. **L370 `p_citation` is the spatial position weight** (Headline/Bullet/Body/Footer). It has nothing to do with citations.
8. **L647 keyword coverage runs on the simulated answer**, not on your website; **L336 uses substring matching** (`"ai"` matches `"maintain"`).
9. **L338-359 "semantic similarity" is cosine(query, answer)**, which measures how on-topic the answer is, independent of the brand. On exception it silently switches to a word-overlap ratio with a different scale (L354-359), so scores from different runs are not comparable.
10. **L361-364 "completeness"** counts sentences and divides by 5. It rewards verbosity and breaks on abbreviations.
11. **L217-229 / L376-381 weights (0.25/0.20/...)** are undocumented, unvalidated, and presented as a "probabilistic" score.
12. **L386 "ensemble confidence"** is a hand-weighted blend of the same inputs, shown as a gauge labelled "Consensus Certainty". It is not a confidence in any statistical sense.
13. **L843 "Disagreement Score (sigma)"** is a standard deviation over 4 persona outputs. Personas are different prompts, not repeated draws, so it is not a sampling error.
14. **L846-847 "consensus" answer** is simply the run whose score is nearest the mean. It is one persona's text presented as the consensus.
15. **L401-409 CHI threat**: arbitrary weights; `sentiment_score` is an unbounded model-supplied float (no clamp); one global `explicit_switch_recommendation` boolean is applied identically to every competitor.
16. **L949 `"Mentions (out of 4)"` is hard-coded** even when fewer personas succeeded, and **L944 sums `chi` over runs but divides by `len(runs_data)`**, so a competitor the model failed to list is silently scored as zero threat.
17. **L422-423 fuzzy dedupe at 0.85** merges real distinct names ("Columbia" vs "Colombia" scores 0.875). Competitors are user-supplied, so no fuzzy matching is needed at all.
18. **L554-572 "adaptive recalibration"** is statistically unsound:
    - uses `abs(coef)` (L557), so a feature negatively associated with the outcome *gains* weight;
    - ignores the intercept;
    - **L508-515 writes one row per persona with the same label**, so 30 rows is ~8 independent runs (pseudo-replication);
    - R^2 is in-sample with no cross-validation;
    - the "ground truth" is a single unprimed sample matched with a substring (L527), and it is a different quantity from the score being fit.
19. **L1000-1010 "Exhaustive Platform Audit Trail"**: the model is asked what is "missing" on Reddit, G2, Wikipedia, etc. pages it has never fetched. The output is fabricated by construction.

### Security

20. **L957: model output is inserted into `st.markdown(..., unsafe_allow_html=True)` unescaped.** Also L977-992 interpolate model strings into markdown (`f"- \`{kw}\`"`, `st.info(faq)`), which allows link and image injection (phishing links, tracking pixels, CSS overlays).
21. **L586-588 prompt injection:** brand, competitor and query strings are concatenated into the prompt with no length cap, delimiting or parsing. `c_names` is never even split.
22. **L464-468 `st.cache_resource` shares one Google service-account client across all sessions**; every user's data is logged to the owner's sheet, and the ridge fit (L539) reads all users' data.
23. **L836 / L482 raw exception text** is rendered to the user and may leak request details.
24. **No SSRF-relevant code exists** (there is no crawler), but the Ahrefs call (L284) passes an unvalidated, un-normalised user string as `target`.
25. **Dependencies are unpinned** (`requirements.txt`), and `scikit-learn` + `gspread` + `google-auth` are heavy dependencies pulled in for one broken regression and one log sink.

### Streamlit / reliability

26. **L794-1017 all results live inside `if st.button(...)`.** Any later widget interaction reruns the script, `st.button` returns `False`, and the entire result disappears. Nothing is stored.
27. **L451 `gemini_rate_limiter = RateLimiter(...)` is re-created on every script rerun**, so its call history resets and a second click within a minute can exceed quota.
28. **Each persona makes 2 Gemini calls** (generation + embedding) plus one ground-truth call, so a run needs ~9 calls against a 4-per-62s limiter (>2 minutes) while the comments assume 4.
29. **L7-18** `plotly.graph_objects`, `hashlib`/`requests` (partly) are unused or only serve the fabricated path.
30. **L229, L755 hard-coded `gemini-3.6-flash`** in two places; not configurable.

## 4. Decisions: preserved, replaced, removed

| Feature | Decision | Replacement |
|---|---|---|
| Ahrefs + MD5 fallback (DR, backlinks, ref domains, spam, KG, topical authority) | **Removed** | Local crawl metrics (measured), optional Search Console import (user-provided), everything else `N/A` |
| Persona simulation + self-grading | **Replaced** | Real prompts sent to real providers, raw answers stored, analysed by deterministic detectors |
| Visibility score (6 weights incl. authority/semantic/completeness) | **Replaced** | `geo-v1`: mention, recommendation, citation, prominence with Wilson/bootstrap CIs; weights configurable and versioned; website health kept separate |
| "Ensemble confidence" gauge, sigma "stability" | **Removed** | Sample size, CI, successes, failures, last measured |
| CHI threat | **Replaced** | Competitor mention/recommendation rates with CIs, share of voice, evidence-based advantages |
| Fuzzy competitor dedupe | **Removed** | Explicit competitor list with aliases |
| SIP payload / platform audit trail (LLM guesses) | **Replaced** | Evidence-driven opportunities (prompts where competitors appear and you do not, sources actually cited, crawl findings); optional AI-drafted content brief |
| Ridge recalibration + Google Sheets | **Replaced** | SQLite history; human-review labels with precision/recall/kappa for validating the detectors |
| Gemini integration | **Kept (optional)** | `ai/gemini_provider.py` |
| Cyberpunk UI | **Replaced** | Orca-style design system |
| Rate limiter | **Kept, improved** | `ai/rate_limit.py` |
