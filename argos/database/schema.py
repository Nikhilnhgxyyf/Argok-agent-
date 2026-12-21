"""SQLAlchemy Core schema. Only portable column types are used so the same schema runs on
SQLite today and PostgreSQL later (change ``ARGOS_DATABASE_URL``).

Timestamps are ISO-8601 UTC strings. JSON payloads are stored as text.
"""
from __future__ import annotations

import sqlalchemy as sa

# v2 (Tier 1-3 upgrade) added ground_truth_facts, citation_events, agent_schedules, agent_approvals, spend_ledgers.
# The change is purely additive (new tables), so v1 databases upgrade in place via ``create_all``.
SCHEMA_VERSION = 2

metadata = sa.MetaData()

schema_info = sa.Table(
    "schema_info", metadata,
    sa.Column("key", sa.String(64), primary_key=True),
    sa.Column("value", sa.String(255), nullable=False),
)

settings = sa.Table(
    "settings", metadata,
    sa.Column("key", sa.String(128), primary_key=True),
    sa.Column("value", sa.Text, nullable=False),
    sa.Column("updated_at", sa.String(32), nullable=False),
)

projects = sa.Table(
    "projects", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("name", sa.String(120), nullable=False, unique=True),
    sa.Column("created_at", sa.String(32), nullable=False),
)

# role = 'target' (your brand) or 'competitor'
brands = sa.Table(
    "brands", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("domain", sa.String(255), nullable=False, server_default=""),
    sa.Column("aliases", sa.Text, nullable=False, server_default="[]"),
    sa.Column("role", sa.String(16), nullable=False),
    sa.Column("case_sensitive", sa.Integer, nullable=False, server_default="0"),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.UniqueConstraint("project_id", "name", name="uq_brand_project_name"),
    sa.CheckConstraint("role in ('target','competitor')", name="ck_brand_role"),
)
sa.Index("ix_brands_project", brands.c.project_id)

# User-provided brand attributes / topics ("brand genome")
keywords = sa.Table(
    "keywords", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("term", sa.String(120), nullable=False),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.UniqueConstraint("project_id", "term", name="uq_keyword"),
)

prompts = sa.Table(
    "prompts", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("text", sa.String(600), nullable=False),
    sa.Column("category", sa.String(40), nullable=False, server_default="custom"),
    sa.Column("active", sa.Integer, nullable=False, server_default="1"),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.UniqueConstraint("project_id", "text", name="uq_prompt"),
)

# kind = 'ai' (AI visibility measurement) or 'site' (website audit)
runs = sa.Table(
    "runs", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("kind", sa.String(16), nullable=False),
    sa.Column("status", sa.String(16), nullable=False),
    sa.Column("started_at", sa.String(32), nullable=False),
    sa.Column("finished_at", sa.String(32)),
    sa.Column("provider", sa.String(40)),
    sa.Column("model", sa.String(120)),
    sa.Column("params_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("methodology_version", sa.String(40)),
    sa.Column("note", sa.Text, nullable=False, server_default=""),
)
sa.Index("ix_runs_project_kind", runs.c.project_id, runs.c.kind, runs.c.started_at)

responses = sa.Table(
    "responses", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("run_id", sa.Integer, sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
    sa.Column("prompt_id", sa.Integer, sa.ForeignKey("prompts.id", ondelete="SET NULL")),
    sa.Column("prompt_text", sa.Text, nullable=False),
    sa.Column("platform_label", sa.String(160), nullable=False),   # what was genuinely tested
    sa.Column("provider", sa.String(40), nullable=False),
    sa.Column("model", sa.String(120), nullable=False),
    sa.Column("source", sa.String(16), nullable=False),            # live | cache | manual
    sa.Column("sample_idx", sa.Integer, nullable=False, server_default="0"),
    sa.Column("temperature", sa.Float),
    sa.Column("status", sa.String(8), nullable=False),             # ok | error
    sa.Column("error", sa.Text, nullable=False, server_default=""),
    sa.Column("text", sa.Text, nullable=False, server_default=""),
    sa.Column("sources_json", sa.Text, nullable=False, server_default="[]"),
    sa.Column("citation_capable", sa.Integer, nullable=False, server_default="0"),
    sa.Column("tokens_in", sa.Integer),
    sa.Column("tokens_out", sa.Integer),
    sa.Column("cost_usd", sa.Float),
    sa.Column("latency_ms", sa.Integer),
    sa.Column("created_at", sa.String(32), nullable=False),
)
sa.Index("ix_responses_run", responses.c.run_id)

mentions = sa.Table(
    "mentions", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("response_id", sa.Integer, sa.ForeignKey("responses.id", ondelete="CASCADE"), nullable=False),
    sa.Column("brand_id", sa.Integer, sa.ForeignKey("brands.id", ondelete="CASCADE"), nullable=False),
    sa.Column("mentioned", sa.Integer, nullable=False),
    sa.Column("recommended", sa.Integer, nullable=False),
    sa.Column("cited", sa.Integer),                    # NULL = not measurable for this response
    sa.Column("url_in_text", sa.Integer, nullable=False, server_default="0"),
    sa.Column("first_pos", sa.Integer),
    sa.Column("rank", sa.Integer),                      # order of first mention among tracked entities
    sa.Column("evidence", sa.Text, nullable=False, server_default=""),
    sa.Column("sentiment", sa.Float),                   # mean VADER compound over evidence sentences
    sa.Column("sentiment_n", sa.Integer, nullable=False, server_default="0"),
    sa.Column("detector_version", sa.String(24), nullable=False),
    sa.UniqueConstraint("response_id", "brand_id", name="uq_mention"),
)
sa.Index("ix_mentions_response", mentions.c.response_id)

response_labels = sa.Table(
    "response_labels", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("response_id", sa.Integer, sa.ForeignKey("responses.id", ondelete="CASCADE"), nullable=False),
    sa.Column("brand_id", sa.Integer, sa.ForeignKey("brands.id", ondelete="CASCADE"), nullable=False),
    sa.Column("human_mentioned", sa.Integer, nullable=False),
    sa.Column("human_recommended", sa.Integer, nullable=False),
    sa.Column("reviewer", sa.String(80), nullable=False, server_default=""),
    sa.Column("reviewed_at", sa.String(32), nullable=False),
    sa.UniqueConstraint("response_id", "brand_id", name="uq_label"),
)

crawl_pages = sa.Table(
    "crawl_pages", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("run_id", sa.Integer, sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
    sa.Column("url", sa.Text, nullable=False),
    sa.Column("status_code", sa.Integer),
    sa.Column("depth", sa.Integer),
    sa.Column("title", sa.Text, nullable=False, server_default=""),
    sa.Column("meta_description", sa.Text, nullable=False, server_default=""),
    sa.Column("h1", sa.Text, nullable=False, server_default=""),
    sa.Column("word_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("content_hash", sa.String(64), nullable=False, server_default=""),
    sa.Column("indexable", sa.Integer, nullable=False, server_default="1"),
    sa.Column("canonical", sa.Text, nullable=False, server_default=""),
    sa.Column("schema_types", sa.Text, nullable=False, server_default="[]"),
    sa.Column("internal_links", sa.Integer, nullable=False, server_default="0"),
    sa.Column("external_links", sa.Integer, nullable=False, server_default="0"),
    sa.Column("response_ms", sa.Integer),
    sa.Column("issues_json", sa.Text, nullable=False, server_default="[]"),
    sa.Column("data_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("fetched_at", sa.String(32), nullable=False),
)
sa.Index("ix_crawl_pages_run", crawl_pages.c.run_id)

site_audits = sa.Table(
    "site_audits", metadata,
    sa.Column("run_id", sa.Integer, sa.ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("domain", sa.String(255), nullable=False),
    sa.Column("start_url", sa.Text, nullable=False),
    sa.Column("robots_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("sitemap_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("ai_access_json", sa.Text, nullable=False, server_default="[]"),
    sa.Column("health_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("stats_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("site_issues_json", sa.Text, nullable=False, server_default="[]"),
    sa.Column("pages_crawled", sa.Integer, nullable=False, server_default="0"),
    sa.Column("truncated", sa.Integer, nullable=False, server_default="0"),
)

scores = sa.Table(
    "scores", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("run_id", sa.Integer, sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
    sa.Column("metric_key", sa.String(40), nullable=False),
    sa.Column("scope", sa.String(160), nullable=False, server_default="target"),
    sa.Column("provider", sa.String(40)),
    sa.Column("model", sa.String(120)),
    sa.Column("value", sa.Float),
    sa.Column("quality", sa.String(16), nullable=False),
    sa.Column("unit", sa.String(8), nullable=False, server_default="rate"),
    sa.Column("n", sa.Integer, nullable=False, server_default="0"),
    sa.Column("successes", sa.Integer),
    sa.Column("failures", sa.Integer),
    sa.Column("ci_low", sa.Float),
    sa.Column("ci_high", sa.Float),
    sa.Column("ci_method", sa.String(40), nullable=False, server_default=""),
    sa.Column("components_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("methodology_version", sa.String(40)),
    sa.Column("measured_at", sa.String(32), nullable=False),
    sa.Column("note", sa.Text, nullable=False, server_default=""),
)
sa.Index("ix_scores_lookup", scores.c.project_id, scores.c.metric_key, scores.c.scope, scores.c.measured_at)

recommendations = sa.Table(
    "recommendations", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("run_id", sa.Integer, sa.ForeignKey("runs.id", ondelete="SET NULL")),
    sa.Column("rule_id", sa.String(60), nullable=False),
    sa.Column("dedupe_key", sa.String(255), nullable=False, server_default=""),
    sa.Column("severity", sa.String(10), nullable=False),
    sa.Column("area", sa.String(24), nullable=False),          # ai_visibility | website | competitor
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("detail", sa.Text, nullable=False),
    sa.Column("evidence_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("status", sa.String(10), nullable=False, server_default="open"),  # open | done | dismissed | stale
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.UniqueConstraint("project_id", "rule_id", "dedupe_key", name="uq_recommendation"),
)

ai_cache = sa.Table(
    "ai_cache", metadata,
    sa.Column("key", sa.String(64), primary_key=True),
    sa.Column("provider", sa.String(40), nullable=False),
    sa.Column("model", sa.String(120), nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("sources_json", sa.Text, nullable=False, server_default="[]"),
    sa.Column("tokens_in", sa.Integer),
    sa.Column("tokens_out", sa.Integer),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.Column("expires_at", sa.String(32), nullable=False),
)


# ---------------------------------------------------------------------------------------------- v2: Tier 1-3 tables
ground_truth_facts = sa.Table(
    "ground_truth_facts", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("key", sa.String(80), nullable=False),               # short slug, e.g. "pricing", "founded", "headquarters"
    sa.Column("claim", sa.Text, nullable=False),                   # the true statement, written by the user
    sa.Column("category", sa.String(24), nullable=False, server_default="general"),
    sa.Column("expected_json", sa.Text, nullable=False, server_default="[]"),   # values a correct answer should contain
    sa.Column("outdated_json", sa.Text, nullable=False, server_default="[]"),   # known-stale values to flag if seen
    sa.Column("source_url", sa.Text, nullable=False, server_default=""),
    sa.Column("quality", sa.String(16), nullable=False, server_default="user_provided"),
    sa.Column("region", sa.String(16), nullable=False, server_default=""),      # e.g. "IN", "US" ("" = everywhere)
    sa.Column("language", sa.String(16), nullable=False, server_default=""),    # e.g. "en", "hi"
    sa.Column("active", sa.Integer, nullable=False, server_default="1"),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.Column("updated_at", sa.String(32), nullable=False),
    sa.UniqueConstraint("project_id", "key", name="uq_fact_key"),
)
sa.Index("ix_facts_project", ground_truth_facts.c.project_id, ground_truth_facts.c.active)

citation_events = sa.Table(
    "citation_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("event_type", sa.String(16), nullable=False),        # bot_access | crawl | citation | referral
    sa.Column("actor", sa.String(80), nullable=False, server_default=""),   # bot token, provider or referrer
    sa.Column("url", sa.Text, nullable=False, server_default=""),
    sa.Column("status", sa.String(24), nullable=False, server_default=""),  # allowed | blocked | 200 | cited | ...
    sa.Column("quality", sa.String(16), nullable=False, server_default="measured"),
    sa.Column("region", sa.String(16), nullable=False, server_default=""),
    sa.Column("language", sa.String(16), nullable=False, server_default=""),
    sa.Column("occurred_at", sa.String(32), nullable=False),
    sa.Column("data_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("created_at", sa.String(32), nullable=False),
)
sa.Index("ix_citation_events", citation_events.c.project_id, citation_events.c.event_type, citation_events.c.occurred_at)

agent_schedules = sa.Table(
    "agent_schedules", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("role", sa.String(32), nullable=False),              # fact_watch | score_watch | prompt_refresh | ...
    sa.Column("interval_hours", sa.Integer, nullable=False, server_default="24"),
    sa.Column("enabled", sa.Integer, nullable=False, server_default="0"),
    sa.Column("approval_required", sa.Integer, nullable=False, server_default="1"),
    sa.Column("max_requests_per_run", sa.Integer, nullable=False, server_default="20"),
    sa.Column("params_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("last_run_at", sa.String(32)),
    sa.Column("next_run_at", sa.String(32)),
    sa.Column("last_status", sa.String(16), nullable=False, server_default=""),
    sa.Column("last_message", sa.Text, nullable=False, server_default=""),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.UniqueConstraint("project_id", "name", name="uq_agent_name"),
)

agent_approvals = sa.Table(
    "agent_approvals", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("schedule_id", sa.Integer, sa.ForeignKey("agent_schedules.id", ondelete="SET NULL")),
    sa.Column("action_type", sa.String(32), nullable=False),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("dedupe_key", sa.String(64), nullable=False, server_default=""),
    sa.Column("payload_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("est_requests", sa.Integer, nullable=False, server_default="0"),
    sa.Column("est_cost_usd", sa.Float),                           # NULL = unknown
    sa.Column("status", sa.String(12), nullable=False, server_default="pending"),  # pending|approved|rejected|executed|failed
    sa.Column("decided_by", sa.String(80), nullable=False, server_default=""),
    sa.Column("decided_at", sa.String(32)),
    sa.Column("result_json", sa.Text, nullable=False, server_default="{}"),
    sa.Column("created_at", sa.String(32), nullable=False),
)
sa.Index("ix_approvals_project", agent_approvals.c.project_id, agent_approvals.c.status)

# Deployment-level, deliberately NOT tied to a workspace by foreign key: deleting or restoring a workspace must never
# erase or invent spend, otherwise monthly caps could be reset by deleting a workspace. Not part of workspace snapshots.
spend_ledgers = sa.Table(
    "spend_ledgers", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("period", sa.String(7), nullable=False),             # "YYYY-MM" (UTC)
    sa.Column("project_id", sa.Integer),                           # informational only (no FK)
    sa.Column("agent_id", sa.Integer),                             # informational only (no FK)
    sa.Column("kind", sa.String(8), nullable=False, server_default="request"),   # request | run
    sa.Column("provider", sa.String(40), nullable=False, server_default=""),
    sa.Column("model", sa.String(120), nullable=False, server_default=""),
    sa.Column("requests", sa.Integer, nullable=False, server_default="0"),
    sa.Column("tokens_in", sa.Integer),
    sa.Column("tokens_out", sa.Integer),
    sa.Column("cost_usd", sa.Float),                               # NULL = unknown (never invented)
    sa.Column("note", sa.String(255), nullable=False, server_default=""),
    sa.Column("created_at", sa.String(32), nullable=False),
)
sa.Index("ix_spend_period", spend_ledgers.c.period, spend_ledgers.c.kind)
