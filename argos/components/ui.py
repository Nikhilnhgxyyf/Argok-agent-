"""HTML fragments for the cream-studio UI (styles live in theme.py).

SAFETY RULE: every dynamic value (workspace/brand names, model output, URLs, notes) passes through ``e()`` before it is
placed in markup. The static CSS/SVG in this package contains no user data. Nothing here ever returns model text raw.
"""
from __future__ import annotations

import html
import re
from typing import Any, Iterable, Mapping, Optional, Sequence

import streamlit as st

from . import icons

QUALITY_LABEL = {"measured": "Measured", "estimated": "Estimated", "user_provided": "User-provided", "unavailable": "Unavailable"}


def e(v: Any) -> str:
    s = html.escape("" if v is None else str(v), quote=True)
    # one line only: a blank line would end the surrounding HTML block and the rest would be rendered as Markdown
    return s.replace("\r", " ").replace("\n", " ")


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~$&-])")


def md(v: Any) -> str:
    """Escape text for st.markdown/st.caption/st.warning. Use for anything that came from a model, a crawled page or a user:
    otherwise ``![x](https://evil/?q=..)`` in an answer would make the viewer's browser request that URL."""
    return _MD_SPECIAL.sub(r"\\\1", "" if v is None else str(v))


def html_block(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def quality_pill(q: Optional[str]) -> str:
    q = q or "unavailable"
    q = q if q in QUALITY_LABEL else "unavailable"
    return f'<span class="pill q-{q}">{e(QUALITY_LABEL[q])}</span>'


def delta_pill(d: Optional[Mapping]) -> str:
    if not d or d.get("kind") in (None, "none"):
        return ""
    kind = d["kind"]
    arrow = {"up": "▲ ", "down": "▼ "}.get(kind, "")
    return f'<span class="pill {e(kind)}" title="{e(d.get("title", ""))}">{arrow}{e(d.get("text", ""))}</span>'


def sev_pill(sev: str) -> str:
    sev = sev if sev in ("error", "warning", "info") else "info"
    label = {"error": "High", "warning": "Medium", "info": "Low"}[sev]
    return f'<span class="pill sev-{sev}">{label}</span>'


AGENT_IDS = ("visibility", "competitor", "drift", "report")
# One agent hue per headline KPI (an icon-chip tint only; see theme.py).
KPI_ACCENT = {"geo_score": "visibility", "mention_rate": "competitor", "citation_rate": "drift", "website_health": "report"}


def page_head(title: str, *, workspace: str = "", sub: str = "", agent: str = "") -> None:
    """``agent`` (visibility / competitor / drift / report) adds that agent's coloured dot before the title."""
    crumb = f'<span class="crumb">Current View &nbsp;<b>{e(workspace)}</b></span>' if workspace else ""
    dot = f'<span class="agent-dot" data-agent="{agent}" aria-hidden="true"></span>' if agent in AGENT_IDS else ""
    html_block(f'<div class="page-head">{dot}<h1>{e(title)}</h1>{crumb}</div>' + (f'<div class="page-sub">{e(sub)}</div>' if sub else ""))


def card_title(title: str, sub: str = "") -> None:
    s = f'<div class="s">{e(sub)}</div>' if sub else ""
    html_block(f'<div class="card-title"><div><div class="t">{e(title)}</div>{s}</div><span class="more">{icons.svg("dots", 16)}</span></div>')


def empty(title: str, body: str) -> None:
    html_block(f'<div class="empty"><b>{e(title)}</b>{e(body)}</div>')


def kpi_card(*, key: str, icon: str, label: str, row: Optional[Mapping], delta: Optional[Mapping] = None, digits: int = 1, variant: str = "",
             accent: str = "") -> None:
    """Compact KPI tile. ``row`` is a stored score row (or None -> N/A)."""
    from ..models import Metric, Quality
    if row and row.get("value") is not None:
        m = Metric(row["metric_key"], label, row["value"], Quality(row["quality"]), row.get("unit", "rate"), row.get("n", 0))
        num = m.display(digits)
        q = row["quality"]
        sub = f'n={int(row.get("n") or 0)}'
        if row.get("ci_low") is not None and row.get("ci_high") is not None:
            ci = Metric(row["metric_key"], label, row["value"], Quality(q), row.get("unit", "rate"), row.get("n", 0), ci_low=row["ci_low"], ci_high=row["ci_high"]).display_ci(digits)
            sub += f" · 95% CI {ci}"
    else:
        num, q, sub = "N/A", "unavailable", "no measurement yet"
        if row and row.get("note"):
            sub = row["note"][:80]
    accent = accent or KPI_ACCENT.get(key, "")
    accent = accent if accent in AGENT_IDS else ""
    with st.container(key=f"kpi{'2' if variant == '2' else ''}_{key}"):
        html_block(f'<div class="kpi" data-accent="{accent}"><div class="ic">{icons.svg(icon, 16)}</div><div class="lbl">{e(label)}</div>'
                   f'<div class="val"><span class="num">{e(num)}</span>{delta_pill(delta)}</div>'
                   f'<div class="sub">{quality_pill(q)} &nbsp;{e(sub)}</div></div>')


def table(head: Sequence[str], rows: Iterable[Sequence[str]], *, raw_cols: Sequence[int] = ()) -> None:
    """Render a table inside a horizontally scrolling wrapper (a wide table scrolls in its card, it is never clipped). Cells are escaped unless their column index is in ``raw_cols`` (then the caller has already built
    trusted markup from escaped parts using this module's helpers)."""
    th = "".join(f"<th>{e(h)}</th>" for h in head)
    body = ""
    for r in rows:
        tds = "".join(f"<td>{c if i in raw_cols else e(c)}</td>" for i, c in enumerate(r))
        body += f"<tr>{tds}</tr>"
    html_block(f'<div class="dt-wrap"><table class="dt"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>')


def avatar(name: str) -> str:
    return f'<span class="avatar">{e((name or "?")[:1].upper())}</span>'


def na_or(text: str) -> str:
    return '<span class="na">N/A</span>' if text in ("", "N/A") else e(text)
