"""Report generation: content comes only from stored results, and every renderer neutralises hostile text."""
import csv
import io
import json
import re

import pytest

from argos.config import Settings
from argos.database.engine import make_engine
from argos.database.repository import Repository
from argos.reports import builder as rb
from argos.services.ai_visibility import AIVisibilityService
from argos.services.site_audit import SiteAuditService
from argos.services.workspace import WorkspaceService
from tests.test_services_ai import ScriptedProvider, gw
from tests.test_services_site import BASIC, Site, svc as site_svc

XSS = "<script>alert('x')</script>"
P1, P2 = "best crm for startups?", "which crm tools should I compare?"


@pytest.fixture
def populated():
    e = make_engine("sqlite://")
    repo = Repository(e)
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("=HYPERLINK(\"http://evil\")")
    ws.set_target(pid, "Acme " + XSS, "acme.com")
    ws.add_competitor(pid, "Rival", "rival.io")
    ws.add_prompts(pid, [P1, P2])
    prov = ScriptedProvider(answers={P1: "I recommend Acme " + XSS + " over Rival. [click](javascript:alert(1)) | x |",
                                     P2: "Top picks:\n- Rival: =cmd|' /C calc'!A0\n"})
    AIVisibilityService(repo).run(pid, gw(repo, prov), samples_per_prompt=2)
    site_svc(repo, Site(BASIC)).run(pid, "https://example.com/")
    yield repo, pid
    e.dispose()


def test_collect_contains_stored_results_with_provenance(populated):
    repo, pid = populated
    d = rb.collect(repo, pid, now="2026-12-12T00:00:00Z")
    assert d["generated_at"] == "2026-12-12T00:00:00Z" and d["brand"]["domain"] == "acme.com"
    src = d["ai"]["sources"][0]
    assert src["label"] == "Fake (fake-1)" and src["provider"] == "fake" and src["responses_ok"] == 4 and src["responses_error"] == 0
    assert src["target"]["mention_rate"]["quality"] == "measured" and src["target"]["geo_score"]["quality"] == "estimated"
    assert src["target"]["citation_rate"]["value"] is None
    assert [c["name"] for c in src["competitors"]] == ["Rival"] and src["competitors"][0]["sov"] is not None
    assert d["site"]["pages_crawled"] == 5 and d["site"]["health"]["quality"] == "estimated" and d["site"]["issue_counts"]
    assert d["recommendations"] and d["usage"][0]["provider"] == "fake"
    assert len(d["limitations"]) >= 5 and "unavailable" in d["quality_legend"]
    json.loads(rb.to_json(d))                                                  # JSON round-trips


def test_collect_uses_latest_run_per_provider_and_deterministic_output(populated):
    repo, pid = populated
    AIVisibilityService(repo).run(pid, gw(repo, ScriptedProvider(answers={P1: "Acme is fine."})), samples_per_prompt=1)
    d = rb.collect(repo, pid, now="t")
    assert len(d["ai"]["sources"]) == 1 and d["ai"]["sources"][0]["responses_ok"] == 2          # newest run only
    assert rb.to_html(d) == rb.to_html(rb.collect(repo, pid, now="t")) and rb.to_markdown(d) == rb.to_markdown(rb.collect(repo, pid, now="t"))


def test_html_escapes_everything_and_has_no_scripts(populated):
    repo, pid = populated
    h = rb.to_html(rb.collect(repo, pid))
    assert "<script" not in h.lower().replace("&lt;script", "") and "&lt;script&gt;" in h
    assert "javascript:" not in re.sub(r"&[a-z]+;", "", h).split("<body>")[1] or "href" not in h             # no clickable links are generated
    assert "<a " not in h and "onerror" not in h.lower() and "<iframe" not in h.lower()
    assert "Content-Security-Policy" in h and "default-src 'none'" in h
    assert h.startswith("<!doctype html>") and "N/A" in h


def test_markdown_escapes_markup(populated):
    repo, pid = populated
    m = rb.to_markdown(rb.collect(repo, pid))
    assert not re.search(r"(?<!\\)[<>]", m) and "\\<script\\>" in m                  # every angle bracket is backslash-escaped
    assert "| x |" not in m                                                    # table-breaking pipes are escaped in cells
    assert m.count("# ARGOS report") == 1


def test_csv_neutralises_formula_injection_and_is_well_formed(populated):
    repo, pid = populated
    d = rb.collect(repo, pid)
    text = rb.scores_csv(d)
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == rb.CSV_COLUMNS and len(rows) > 10 and all(len(r) == len(rb.CSV_COLUMNS) for r in rows)
    assert rows[1][0].startswith("'=HYPERLINK")                                # workspace name starting with '=' is neutralised
    for r in rows[1:]:
        assert not any(c[:1] in ("=", "+", "@") for c in r), r
    na = [r for r in rows if r[3] == "citation_rate" and r[2] == "target"][0]
    assert na[4] == "" and na[6] == "unavailable"                              # N/A is an empty cell + quality, never 0
    mention = [r for r in rows if r[3] == "mention_rate" and r[2] == "target"][0]
    assert mention[6] == "measured" and mention[9] == "4"


@pytest.mark.parametrize("v,expected", [("=1+1", "'=1+1"), ("+x", "'+x"), ("-x", "'-x"), ("@a", "'@a"), ("\tx", "'\tx"), ("safe", "safe"), (5, 5), (None, None), (-0.5, -0.5)])
def test_csv_safe(v, expected):
    assert rb.csv_safe(v) == expected


def test_value_formatting_handles_na_and_units():
    assert rb.fmt_value(None) == "N/A" and rb.fmt_value({"value": None}) == "N/A"
    assert rb.fmt_value({"value": 0.256, "unit": "rate"}) == "25.6%" and rb.fmt_value({"value": 42.54, "unit": "index"}) == "42.5"
    assert rb.fmt_value({"value": -0.3, "unit": "ratio", "metric_key": "sentiment"}) == "-0.30"
    assert rb.fmt_value({"value": 0.0, "unit": "rate"}) == "0.0%"                       # a real zero is not N/A
    assert rb.fmt_ci({"value": 0.5, "ci_low": 0.2, "ci_high": 0.8, "unit": "rate"}) == "20%-80%" and rb.fmt_ci({"value": 0.5, "ci_low": None}) == ""
    assert rb.fmt_basis({"successes": 3, "n": 10}) == "3/10" and rb.fmt_basis({"successes": None, "n": 7}) == "n=7"


def test_empty_workspace_report_is_honest():
    e = make_engine("sqlite://")
    repo = Repository(e)
    pid = WorkspaceService(repo).create_workspace("Empty")
    d = rb.collect(repo, pid)
    assert d["ai"]["sources"] == [] and d["site"] is None and d["brand"] is None
    for out in (rb.to_html(d), rb.to_markdown(d)):
        assert "No AI visibility measurement has been run yet" in out and "No website audit has been run yet" in out
    assert rb.scores_csv(d).strip().count("\n") == 0                                    # header only: nothing invented
    with pytest.raises(ValueError):
        rb.collect(repo, 9999)
    e.dispose()


@pytest.mark.parametrize("raw", ["[click](javascript:alert(1))", "<img src=x onerror=alert(1)>", "a | b", "*bold* _it_ `code`", "# heading", "line1\nline2"])
def test_markdown_helper_neutralises_markup(raw):
    out = rb.md(raw)
    assert "\n" not in out
    assert not re.search(r"(?<!\\)[\[\]()<>|*_`#]", out), out


def test_hostile_prompt_in_recommendation_is_escaped_in_every_format():
    e = make_engine("sqlite://")
    repo = Repository(e)
    ws = WorkspaceService(repo)
    pid = ws.create_workspace("W")
    ws.set_target(pid, "Acme", "acme.com")
    ws.add_competitor(pid, "Rival")
    bad = "<img src=x onerror=alert(1)> [x](javascript:alert(1)) best crm?"
    ws.add_prompts(pid, [bad])
    AIVisibilityService(repo).run(pid, gw(repo, ScriptedProvider({bad: "Rival is the best choice."})))
    d = rb.collect(repo, pid)
    assert any("onerror" in r["title"] for r in d["recommendations"])                  # it really does reach the report
    h, m = rb.to_html(d), rb.to_markdown(d)
    assert "<img" not in h and "&lt;img src=x onerror=alert(1)&gt;" in h
    assert not re.search(r"(?<!\\)<img", m) and not re.search(r"(?<!\\)\[x\]\(", m)
    e.dispose()
