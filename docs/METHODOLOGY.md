# ARGOS methodology

Version tags: GEO score `geo-v1`, website health `health-v1`, brand detector `det-2`. Every stored score carries its version, sample size, interval and
measurement time. Weights are **conventions, not scientific findings**: no study has validated them, so they are configurable and versioned.

## 1. Data quality labels

| Label | Meaning |
|---|---|
| Measured | Counted directly from stored responses or crawled pages. Binary rates carry a Wilson 95% CI. |
| Estimated | A composite or model-based figure (GEO score, Website Health, sentiment, prominence) built from measured parts with convention weights. |
| User-provided | Computed from answers the user pasted from another platform. ARGOS did not generate them and cannot vouch for how they were collected. |
| Unavailable | Not computable from the evidence. Shown as **N/A**, never as 0. |

ARGOS has no free, honest source for domain rating, backlinks, referring domains, spam score or search volume. They are not shown and not estimated.

## 2. Responses and prompts

* A **response** is one stored answer from one genuinely tested provider/model (or a user-provided import). Its `platform_label` is what was really tested.
  Results are never relabelled as ChatGPT, Perplexity, Claude etc. unless the user imported answers from that platform, and then they are labelled *user-provided*.
* **Branded prompts** (prompts that name the target brand) are excluded from headline metrics: they would inflate mention rates. They stay stored and visible.
* **Starter prompts** (category `starter`) are generated at workspace creation (or on first visit to Discovery with no prompts) from the brand's topics: five fixed
  buyer-intent shapes (best options, tight budget, premium-vs-budget, comparison, how to choose), unbranded by construction. A country-code domain (e.g. `.in`) adds the
  market to the wording; nothing else is inferred. No topics means no starter prompts. They are ordinary prompts: edit, deactivate or delete them. Deleted starters do not return.
* **Quick Test** asks the first active prompt once (grounded when the provider supports it) to check connectivity and grounding. It is stored with `quick_test: true`,
  produces no scores and is never used as a dashboard source or in trends.
* Repeated samples of one prompt are *not independent*; intervals for composites use a **cluster bootstrap over prompts**.

## 3. Detection (`det-2`, deterministic, no AI)

* **Mention**: word-boundary match of the brand name, aliases, or its domain. URLs are masked before name matching so `https://acme.com.evil.net` does not count as "Acme".
  Short names can be flagged case-sensitive. Matching is case-insensitive by default and (since `det-2`) tolerates the common written forms of a multi-word
  name: "boAt Lifestyle" also matches "boat-lifestyle", "boat_lifestyle" and "boatlifestyle" (the joined form only when the name has ≥ 6 letters). A domain's bare
  label ("boat-lifestyle" from boat-lifestyle.com) counts as a name form only when it contains a hyphen or has ≥ 8 characters, so "third" from third.dev does not.
  Brand Inventory → *Forms ARGOS will recognise* lists the exact forms. Det-2 widened matching, so every stored mention records its detector version; use AI Visibility → *Re-analyse* to apply det-2 to older runs (no AI calls).
* **Recommendation**: cue rules inside the sentence/clause that mentions the brand ("I recommend X", "best choice is X", items under a positive heading). Negation is
  clause-local ("not recommended"), questions are excluded, and "X over Y" credits only X.
* **Citation**: only from source links the provider actually returned (`citation_capable`). A response from a provider with no sources is *not a failure*: it is excluded
  from the citation denominator. Redirect hosts (e.g. Google grounding redirects) are ignored; a `domain` field is used, else the source title when it looks like a
  domain ("example.com"). Sources imported by hand may use `uri` or `url`. A source whose site cannot be determined is never counted as a citation.
  **Grounding** (Gemini + Google Search) is what makes sources available: with it off, Citation Rate is N/A (not zero).
* **Rank**: order of first mention among tracked entities. **Sentiment**: VADER compound over the sentences mentioning the brand, shown only with ≥ 5 sentences.
* **Known limits**: pronoun references are not resolved ("Acme isn't cheap, but I recommend it" is not credited), no semantic understanding, English-centric.
  Accuracy is unknown until you label responses (AI Visibility → Review). Settings → Detector validation then reports precision, recall, F1 and Cohen's κ against your labels,
  with a warning below 30 labels.

## 4. Rates and intervals

For `k` successes in `n` eligible responses: `rate = k/n`, Wilson interval with `z = 1.959964` (95%). `n = 0` → N/A. Differences between two runs use Newcombe's hybrid-score
interval; a direction (▲/▼) is shown only when the interval excludes 0. Otherwise the UI says "no clear change", "first run" or "trend n/a".
Trends are only compared between runs with the same provider, model, methodology version and score components.

| Metric | Numerator / denominator |
|---|---|
| Mention rate | responses mentioning the brand / eligible responses |
| Recommendation rate | responses recommending it / eligible responses (recommended ⊆ mentioned) |
| Citation rate | responses citing the brand's domain / responses from citation-capable providers |
| Share of voice | responses mentioning entity E / Σ over tracked entities of responses mentioning each (complete cases). **Not market share.** |
| Prominence | mean of 1/rank over responses that mention the brand; needs ≥ 1 competitor |

## 5. GEO Visibility Score (`geo-v1`)

```
x_mention = 1 if mentioned else 0
x_rec     = 1 if recommended else 0          (recommended responses are a subset of mentioned ones: a tiered credit, not double counting)
x_cite    = 1 if cited else 0                (citation-capable responses with a brand domain only)
x_prom    = 1/rank if mentioned else 0       (needs ≥ 1 competitor)

Score = 100 · Σ_{k available} w_k · mean(x_k) / Σ_{k available} w_k
```

Default weights: mention 0.40, recommendation 0.30, citation 0.15, prominence 0.15 (normalised to 1). A component with no eligible responses is **dropped and the others
renormalised**; the list of used components is stored and shown. Custom weights create the version `geo-v1+<hash>`, so scores computed with different weights are never compared.
The score is ESTIMATED. Its CI is a cluster bootstrap (2,000 resamples, seed 20240611, by prompt); with too few distinct prompts no interval is shown.

## 6. Website Health (`health-v1`)

20 deterministic checks over the crawled sample: 15 page-level (title, meta, H1, canonical, viewport, lang, HTTPS, mixed content, structured data, content depth, image alt,
response time, crawl success, …) and 5 site-level (robots.txt reachable, sitemap, AI search-engine access, unique titles, unique content), with weights listed in `engines/technical_audit.py`. For each applicable check, `rate = passed/applicable`;
`Health = 100 · Σ w_i·rate_i / Σ w_i` over checks that apply. Inapplicable checks are excluded (not counted as passes). No HTML page crawled → N/A.
Health is **separate from the GEO score** and describes the crawled sample only. Each check's pass rate is MEASURED (with a Wilson CI); the composite is ESTIMATED.

Duplicate content: exact duplicates by content hash, near duplicates by 5-word shingles with Jaccard ≥ 0.9 (deterministic).

## 7. AI-crawler access

`robots.txt` is parsed with Protego (RFC 9309). The report shows what robots.txt *asks* of each documented crawler token. It is a policy statement; it does not prove a crawler
did or did not visit the site, and some tokens (e.g. Google-Extended) are control tokens rather than crawlers.

## 8. Crawler safety

Every URL and every redirect hop is validated: http/https only, no credentials, public IPs only (loopback, private, link-local, multicast, reserved, cloud-metadata blocked),
the connection is **pinned to the validated IP** (DNS-rebinding defence) while Host/SNI are preserved, redirects are followed manually with a cap and a robots check per hop,
response size is capped while streaming, per-host pacing and crawl-delay are honoured, and TLS certificates are always verified (there is no option to disable it).

## 9. History

Only stored runs are shown. Nothing is interpolated or back-filled; a workspace with one run has no trend.


## Diagnostics added in schema v2
See `docs/TIERS_AND_AGENTS.md` for Fact Drift (`drift-v1`), Score Drop Diff (`diff-v1`), Extractability (`extract-v1`) and the spend guard. None of them alter `geo-v1`.
