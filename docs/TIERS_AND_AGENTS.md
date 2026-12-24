# Tiers, diagnostics engines and Autopilot Agents

Status: engines, schema, tests (Part 1) and Streamlit UI (Part 2) are built and covered by automated tests. No live Gemini/Ollama call, real URL fetch or billing has been exercised.

## Where things are in the UI (Part 2)

| Feature | Location |
|---|---|
| Tier selector, feature table, limits, spend caps | Settings → Plan |
| Plan chip + 🔒 on locked nav items | Sidebar |
| Fact Drift (add/edit/delete facts, "Check Fact Drift") | Brand Inventory → Ground-truth facts |
| Score Drop Diff (Run A vs Run B, plain-English explanation) | AI Visibility → Compare runs |
| Chunk scorer, FAQ blocks, pre-publish simulator | Website Intelligence → Chunk scorer & draft simulator |
| Crawl-to-Citation funnel | Website Intelligence → Crawl-to-Citation, and Reports |
| Autopilot Agents (approvals, schedules, caps, ledger, reset stuck) | Autopilot Agents |
| JSON backup / restore | Settings → Backup |

The tier selector is a **demo toggle, not billing**. The chosen tier is stored in the DB setting `tier_override`. Set `ARGOS_LOCK_TIER=1` to ignore it so only `ARGOS_TIER` applies (use this on a public deployment). User spend caps (Settings → Plan) can only lower the tier caps.

Plan limits (workspaces, competitors, prompts) are enforced in `WorkspaceService` on *add*. Hitting one shows a friendly upgrade message; existing data is never removed and restore is never blocked.

Agents do not run in the background on Streamlit. They run when you press **Run Due Agents Now**.

## Tiers (`argos/config.py`)
| | Starter (Tier 1) | Growth (Tier 2) | Autopilot Agents (Tier 3) |
|---|---|---|---|
| Workspaces / competitors / prompts | 1 / 3 / 25 | 5 / 10 / 60 | 25 / 15 / 100 |
| Monthly runs / requests / known spend | 30 / 300 / $2 | 150 / 3,000 / $20 | 600 / 15,000 / $100 |
| Score Drop Diff, Chunk Extractability | yes | yes | yes |
| Fact Drift, Crawl-to-Citation, Regional tags, Pre-Publish | - | yes | yes |
| Autopilot Agents (up to N per workspace) | - | - | yes (5) |

Pick with `ARGOS_TIER`; unknown or empty = `starter`. Override flags with `ARGOS_FEATURES_ENABLE/DISABLE` and limits with `ARGOS_MONTHLY_*`, `ARGOS_MAX_*`.
Tiers gate features and caps only; scoring formulas (`geo-v1`, `health-v1`, `det-2`) are unchanged. The limits for workspaces, competitors and
prompts are defined but are **not yet enforced** in `WorkspaceService` (Part 2), so existing behaviour is unchanged.

## Engines (all deterministic, no AI calls)
* **Fact Drift `drift-v1`**: your facts vs stored answers. Statuses: `stale_value`, `possible_conflict` (currency/percent/year only), `consistent`, `not_addressed`. Reports matched text, never "this is wrong".
* **Score Drop Diff `diff-v1`**: two runs of the same provider/model. Metric deltas with a 95%-interval verdict, lost/gained prompts, competitors appearing, source domains, run conditions. Drivers are co-occurring evidence, not proven causes.
* **Extractability `extract-v1`**: heading-led chunks scored for standalone clarity, plus structure, entity presence, schema (HTML only), answer blocks. An estimated readability proxy, not a citation prediction. Suggested FAQ blocks use only the page's own sentences and your facts.
* **Pre-Publish Simulator**: word-overlap match between your tracked prompts and the draft's best chunk, plus stale-value flags. Not a simulation of any AI engine.

## Spend cap guard and agents
* `spend_ledgers` is deployment-level (no workspace FK) so deleting or restoring a workspace never resets a cap. It is not part of workspace snapshots.
* Request, run and **known** USD caps are checked before each request. Unknown-cost requests count against the request cap only.
* Agents propose; people approve. Paid or content-changing actions stay `pending` until approved. A restored agent comes back **disabled**.
* Streamlit has no background scheduler. `AgentRunner.run_due()` must be triggered by the app or an external call; nothing runs while the app is closed.
* If the process dies mid-action the item stays in status `running` and must be reviewed manually.

## Schema v2
New tables: `ground_truth_facts`, `citation_events`, `agent_schedules`, `agent_approvals`, `spend_ledgers`. Older databases upgrade in place on start (tables are added; the version row becomes 2). An older ARGOS build will refuse a v2 database. Older v1 JSON/SQLite backups still restore.
